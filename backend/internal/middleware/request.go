package middleware

import (
	"context"
	"errors"
	"net/http"
	"time"

	"github.com/ai-efficiency/backend/internal/telemetry"
	"github.com/gin-gonic/gin"
	"github.com/google/uuid"
	"go.uber.org/zap"
)

// 499 records an abandoned request even though the caller may already be gone.
const statusClientClosedRequest = 499

// AbortCanceledRead must run before RequestTimeout's deferred cleanup cancels
// every request context. A dependency can also cancel while the caller is live.
func AbortCanceledRead(c *gin.Context, err error) bool {
	if c.Request.Method != http.MethodGet || c.Request.Context().Err() != context.Canceled {
		return false
	}
	// Only follow single-cause wrappers. A joined error can contain a real failure.
	for cause := err; cause != nil; cause = errors.Unwrap(cause) {
		if cause == context.Canceled {
			c.AbortWithStatus(statusClientClosedRequest)
			return true
		}
	}
	return false
}

func RequestTelemetry(logger *zap.Logger, release string, observers ...telemetry.RequestObserver) gin.HandlerFunc {
	if logger == nil {
		logger = zap.NewNop()
	}

	return func(c *gin.Context) {
		startedAt := time.Now()
		method := telemetry.HTTPMethod(c.Request.Method)
		for _, observer := range observers {
			if observer != nil {
				observer.Start(method)
			}
		}
		requestID := selectRequestID(c.GetHeader(telemetry.HeaderRequestID))
		c.Request = c.Request.Clone(telemetry.WithRequestID(c.Request.Context(), requestID))
		c.Writer.Header().Set(telemetry.HeaderRequestID, requestID)

		c.Next()

		route := c.FullPath()
		if route == "" {
			route = "unmatched"
		}
		responseBytes := c.Writer.Size()
		if responseBytes < 0 {
			responseBytes = 0
		}
		duration := time.Since(startedAt)
		statusClass := telemetry.HTTPStatusClass(c.Writer.Status())
		for _, observer := range observers {
			if observer != nil {
				observer.Finish(route, method, statusClass, duration, responseBytes)
			}
		}
		fields := []zap.Field{
			zap.String("event", "http_request"),
			zap.String("route", route),
			zap.String("method", method),
			zap.String("status_class", statusClass),
			zap.Int64("duration_ms", duration.Milliseconds()),
			zap.Int("response_bytes", responseBytes),
			zap.String("release", release),
			zap.String("request_id", requestID),
		}
		if c.Writer.Status() == statusClientClosedRequest {
			fields = append(fields, zap.String("error_class", "canceled"))
		}
		logger.Info("http_request", fields...)
	}
}

func selectRequestID(incoming string) string {
	if validRequestID(incoming) {
		return incoming
	}
	return uuid.NewString()
}

func validRequestID(id string) bool {
	if len(id) < 1 || len(id) > 128 {
		return false
	}
	for index := 0; index < len(id); index++ {
		char := id[index]
		if (char >= 'A' && char <= 'Z') ||
			(char >= 'a' && char <= 'z') ||
			(char >= '0' && char <= '9') ||
			char == '.' || char == '_' || char == '-' {
			continue
		}
		return false
	}
	return true
}
