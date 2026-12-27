package handler

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/middleware"
	"github.com/ai-efficiency/backend/internal/teamaccount"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
	"go.uber.org/zap/zaptest/observer"
)

func TestTeamAccountUsageReadCancellation(t *testing.T) {
	for _, tc := range []struct {
		name, role string
		disconnect bool
		err        error
		want       int
	}{
		{"member leaves", "user", true, context.Canceled, 499},
		{"admin leaves", "admin", true, fmt.Errorf("read usage: %w", context.Canceled), 499},
		{"dependency canceled", "user", false, context.Canceled, http.StatusBadGateway},
		{"deadline", "admin", true, context.DeadlineExceeded, http.StatusBadGateway},
		{"failure during disconnect", "user", true, errors.New("read failed"), http.StatusBadGateway},
		{"mixed failure", "admin", true, errors.Join(context.Canceled, errors.New("read failed")), http.StatusBadGateway},
	} {
		t.Run(tc.name, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			client := ent.NewClient()
			client.TeamAccount.Intercept(ent.InterceptFunc(func(ent.Querier) ent.Querier {
				return ent.QuerierFunc(func(context.Context, ent.Query) (ent.Value, error) {
					if tc.disconnect {
						cancel()
					}
					return nil, tc.err
				})
			}))
			h := NewTeamAccountHandler(teamaccount.New(client, nil, nil, "", nil))
			core, logs := observer.New(zap.InfoLevel)
			router := gin.New()
			router.Use(middleware.RequestTelemetry(zap.New(core), "test"), middleware.RequestTimeout(time.Minute))
			prefix := "/api/v1/" + tc.role + "/team-accounts/"
			router.GET(prefix+":id/usage", func(c *gin.Context) {
				c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: 1, Role: tc.role})
				h.Usage(c)
			})

			rec := httptest.NewRecorder()
			router.ServeHTTP(rec, httptest.NewRequestWithContext(ctx, http.MethodGet, prefix+"1/usage", nil))
			if rec.Code != tc.want {
				t.Fatalf("status = %d, want %d", rec.Code, tc.want)
			}
			entries := logs.FilterMessage("http_request").All()
			if len(entries) != 1 {
				t.Fatalf("request events = %d, want 1", len(entries))
			}
			fields := entries[0].ContextMap()
			if tc.want == 499 {
				if rec.Body.Len() != 0 || fields["response_bytes"] != int64(0) || fields["status_class"] != "4xx" || fields["error_class"] != "canceled" {
					t.Fatalf("expected an empty canceled read, got %v", fields)
				}
			} else if rec.Body.Len() == 0 || fields["status_class"] != "5xx" || fields["error_class"] != nil {
				t.Fatalf("expected a visible upstream error, got %v", fields)
			}
		})
	}
}
