package handler

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
)

func TestAutoWonderInferenceDeadlineIsScopedToEnabledExecutionRoute(t *testing.T) {
	const inferencePath = "/api/v1/autowonder/inference"
	const reviewPath = "/api/v1/autowonder/task-reviews/preview"
	for _, tc := range []struct {
		name, method, path string
		enabled            bool
		want               time.Duration
	}{
		{"execution", http.MethodPost, inferencePath, true, 85 * time.Second},
		{"review", http.MethodPost, reviewPath, true, 35 * time.Second},
		{"disabled", http.MethodPost, inferencePath, false, 35 * time.Second},
		{"wrong method", http.MethodGet, inferencePath, true, 35 * time.Second},
	} {
		t.Run(tc.name, func(t *testing.T) {
			router := gin.New()
			router.Use(requestTimeoutMiddleware(35*time.Second, tc.enabled))
			router.Handle(tc.method, tc.path, func(c *gin.Context) {
				deadline, ok := c.Request.Context().Deadline()
				remaining := time.Until(deadline)
				if !ok || remaining > tc.want || remaining < tc.want-time.Second {
					t.Errorf("deadline budget = %s, want %s", remaining, tc.want)
				}
				c.Status(http.StatusNoContent)
			})
			router.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(tc.method, tc.path, nil))
		})
	}
}
