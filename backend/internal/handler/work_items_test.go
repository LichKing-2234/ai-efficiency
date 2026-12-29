package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	entuser "github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/ai-efficiency/backend/internal/workitems"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
)

type fakeWorkItemsCounter struct {
	userID int
	admin  bool
}

func (f *fakeWorkItemsCounter) Counts(_ context.Context, userID int, admin bool) (*workitems.CountsResponse, error) {
	f.userID = userID
	f.admin = admin
	return &workitems.CountsResponse{
		QuotaResetApprovalCount: 2,
		QuotaResetAdminCount:    5,
		OffboardingCount:        3,
		TotalCount:              8,
	}, nil
}

func (f *fakeWorkItemsCounter) BadgeCounts(_ context.Context, userID int, admin bool) (*workitems.CountsResponse, error) {
	f.userID, f.admin = userID, admin
	return &workitems.CountsResponse{AIAccessPending: true}, nil
}
func TestWorkItemsCountsPassesActorAndAdminFlag(t *testing.T) {
	client := testdb.Open(t)
	authSvc := auth.NewService(client, "test-jwt-secret-32-bytes-long!!!", 7200, 604800, zap.NewNop())
	admin := client.User.Create().
		SetUsername("admin").
		SetEmail("admin@example.com").
		SetAuthSource("ldap").
		SetRole(entuser.RoleAdmin).
		SaveX(context.Background())
	pair, err := authSvc.GenerateTokenPairForUser(&auth.UserInfo{ID: admin.ID, Username: admin.Username, Role: string(admin.Role)})
	if err != nil {
		t.Fatalf("generate token: %v", err)
	}

	counter := &fakeWorkItemsCounter{}
	router := gin.New()
	group := router.Group("/api/v1")
	group.Use(auth.RequireAuth(authSvc))
	RegisterWorkItemsRoutes(group, NewWorkItemsHandler(counter))

	req := httptest.NewRequest(http.MethodGet, "/api/v1/work-items/counts", nil)
	req.Header.Set("Authorization", "Bearer "+pair.AccessToken)
	rec := httptest.NewRecorder()
	router.ServeHTTP(rec, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("status = %d body = %s", rec.Code, rec.Body.String())
	}
	if counter.userID != admin.ID || !counter.admin {
		t.Fatalf("counter actor = %d admin=%v, want %d true", counter.userID, counter.admin, admin.ID)
	}
	if !strings.Contains(rec.Body.String(), `"total_count":8`) {
		t.Fatalf("body = %s, want total_count 8", rec.Body.String())
	}
	for param, status := range map[string]int{"true": 200, "invalid": 400} {
		req := httptest.NewRequest(http.MethodGet, "/api/v1/work-items/counts?defer_ai_access="+param, nil)
		req.Header.Set("Authorization", "Bearer "+pair.AccessToken)
		rec := httptest.NewRecorder()
		counter.userID = 0
		router.ServeHTTP(rec, req)
		if rec.Code != status || (status == 200 && (counter.userID != admin.ID || !counter.admin || !strings.Contains(rec.Body.String(), `"ai_access_pending":true`))) {
			t.Fatalf("deferred mode %s: status=%d", param, rec.Code)
		}
	}
}

type failingWorkItemsCounter struct {
	err error
}

func (f failingWorkItemsCounter) Counts(context.Context, int, bool) (*workitems.CountsResponse, error) {
	return nil, f.err
}

func (f failingWorkItemsCounter) BadgeCounts(context.Context, int, bool) (*workitems.CountsResponse, error) {
	return nil, f.err
}
func TestWorkItemsCountsReadCancellation(t *testing.T) {
	for _, tc := range []struct {
		name     string
		canceled bool
		err      error
		status   int
	}{
		{"caller left", true, context.Canceled, 499},
		{"wrapped caller cancellation", true, fmt.Errorf("read revision: %w", context.Canceled), 499},
		{"upstream only", false, context.Canceled, 500},
		{"timeout", false, context.DeadlineExceeded, 500},
		{"error during disconnect", true, errors.New("counter failed"), 500},
		{"mixed failure", true, errors.Join(context.Canceled, errors.New("counter failed")), 500},
	} {
		t.Run(tc.name, func(t *testing.T) {
			core, logs := observer.New(zap.InfoLevel)
			router := gin.New()
			router.Use(middleware.RequestTelemetry(zap.New(core), "test"), middleware.RequestTimeout(time.Minute))
			api := router.Group("/api/v1", func(c *gin.Context) {
				c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 1, Role: "user"})
			})
			RegisterWorkItemsRoutes(api, NewWorkItemsHandler(failingWorkItemsCounter{tc.err}))
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			if tc.canceled {
				cancel()
			}
			req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/api/v1/work-items/counts", nil)
			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, req)
			if rec.Code != tc.status {
				t.Fatalf("counts returned %d with %d bytes, want %d", rec.Code, rec.Body.Len(), tc.status)
			}
			entries := logs.FilterMessage("http_request").All()
			if len(entries) != 1 {
				t.Fatalf("request events = %d, want 1", len(entries))
			}
			fields := entries[0].ContextMap()
			if tc.status == 499 {
				if rec.Body.Len() != 0 || fields["response_bytes"] != int64(0) || fields["status_class"] != "4xx" || fields["error_class"] != "canceled" {
					t.Fatalf("expected an empty, explicitly canceled read, got %v", fields)
				}
			} else if fields["status_class"] != "5xx" || fields["error_class"] != nil || rec.Body.Len() == 0 {
				t.Fatalf("real failure lost its server error: %v", fields)
			}
		})
	}
}
