package relay

import (
	"context"
	"fmt"
	"net/http"
	"strings"
	"time"
)

// PoolIdentityReader omits GetUser's optional provider-wide group discovery.
// Pool membership comes from subscriptions, not the user's allowed groups.
type PoolIdentityReader interface {
	GetPoolIdentity(context.Context, int64) (*User, error)
}

func (s *sub2apiRelay) GetPoolIdentity(ctx context.Context, id int64) (*User, error) {
	if id <= 0 {
		return nil, fmt.Errorf("relay: invalid pool user")
	}
	var identity struct {
		ID     int64  `json:"id"`
		Email  string `json:"email"`
		Status string `json:"status"`
	}
	if err := s.getAdminEnvelopeJSON(ctx, fmt.Sprintf("/api/v1/admin/users/%d", id), nil, &identity); err != nil {
		return nil, err
	}
	return &User{ID: identity.ID, Email: identity.Email, Status: identity.Status}, nil
}

// PoolSubscriber is a current subscription on a single group. A scoped
// administrator may receive the user ID without the nested user; in that case
// callers must independently verify identity and status before showing usage.
type PoolSubscriber struct {
	UserID int64  `json:"-"`
	Email  string `json:"-"`
}

type PoolSubscriberReader interface {
	ListPoolSubscribers(context.Context, int64) ([]PoolSubscriber, error)
}

type poolSubscriptionRow struct {
	ID        int64     `json:"id"`
	UserID    int64     `json:"user_id"`
	GroupID   int64     `json:"group_id"`
	StartsAt  time.Time `json:"starts_at"`
	ExpiresAt time.Time `json:"expires_at"`
	Status    string    `json:"status"`
	User      *struct {
		ID     int64  `json:"id"`
		Email  string `json:"email"`
		Status string `json:"status"`
	} `json:"user"`
}

const poolSubscriptionPageSize = 200

// ListPoolSubscribers reads only the requested group, including all pages.
// Reject malformed or changing pages rather than publishing a partial roster.
func (s *sub2apiRelay) ListPoolSubscribers(ctx context.Context, groupID int64) ([]PoolSubscriber, error) {
	if groupID <= 0 {
		return nil, fmt.Errorf("relay: invalid pool group")
	}
	var result []PoolSubscriber
	seen := make(map[int64]bool)
	var total, size int
	for page := 1; ; page++ {
		path := fmt.Sprintf("/api/v1/admin/groups/%d/subscriptions?page=%d&page_size=%d", groupID, page, poolSubscriptionPageSize)
		resp, err := s.doAdminRequest(ctx, http.MethodGet, path, nil)
		if err != nil {
			return nil, fmt.Errorf("relay: pool subscriptions page %d: %w", page, err)
		}
		body, err := readBodyStrictlyBelow(resp.Body, providerDirectoryResponseLimit)
		resp.Body.Close()
		if err != nil {
			return nil, fmt.Errorf("relay: read pool subscriptions page %d: %w", page, err)
		}
		var envelope struct {
			envelopeStatus
			Data struct {
				Items    []poolSubscriptionRow `json:"items"`
				Page     int                   `json:"page"`
				Pages    *int                  `json:"pages"`
				PageSize int                   `json:"page_size"`
				Total    *int                  `json:"total"`
			} `json:"data"`
		}
		if resp.StatusCode != http.StatusOK || decodeSingleJSON(body, &envelope) != nil || !envelope.ok() {
			return nil, fmt.Errorf("relay: invalid pool subscriptions response, page %d (HTTP %d)", page, resp.StatusCode)
		}
		data := envelope.Data
		if page == 1 && data.Total != nil {
			total, size = *data.Total, data.PageSize
		}
		if data.Total == nil || *data.Total != total || total < 0 || total > providerDirectoryUserLimit || data.Page != page ||
			size <= 0 || size > poolSubscriptionPageSize || data.PageSize != size || data.Pages == nil ||
			data.Items == nil || len(data.Items) != min(size, total-len(seen)) ||
			(*data.Pages != (total+size-1)/size && !(total == 0 && *data.Pages == 1)) {
			return nil, fmt.Errorf("relay: inconsistent pool subscriptions pagination on page %d", page)
		}
		// Relay may report zero or one page when the last subscriber leaves.
		// Both are complete empty rosters and must revoke the caller's access.
		if total == 0 {
			return nil, nil
		}
		now := time.Now()
		for _, item := range data.Items {
			if item.ID <= 0 || seen[item.ID] || item.GroupID != groupID || item.UserID <= 0 || (item.User != nil && item.User.ID != item.UserID) {
				return nil, fmt.Errorf("relay: inconsistent pool subscription identity on page %d", page)
			}
			seen[item.ID] = true
			if !strings.EqualFold(strings.TrimSpace(item.Status), "active") || !item.ExpiresAt.After(now) || item.StartsAt.After(now) {
				continue
			}
			subscriber := PoolSubscriber{UserID: item.UserID}
			if item.User != nil {
				if !strings.EqualFold(strings.TrimSpace(item.User.Status), "active") {
					continue
				}
				subscriber.Email = strings.TrimSpace(item.User.Email)
			}
			result = append(result, subscriber)
		}
		if page == *data.Pages {
			return result, nil
		}
	}
}
