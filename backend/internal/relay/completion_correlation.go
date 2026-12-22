package relay

import (
	"errors"
	"net/http"
	"strings"

	"github.com/google/uuid"
)

type completionResponseError struct {
	cause           error
	clientRequestID string
}

func (e *completionResponseError) Error() string { return e.cause.Error() }
func (e *completionResponseError) Unwrap() error { return e.cause }

// CompletionClientRequestID returns the Relay correlation header, if present.
// The identifier does not establish whether the request was billed.
func CompletionClientRequestID(result *ChatCompletionResponse, err error) string {
	var responseError *completionResponseError
	if errors.As(err, &responseError) {
		return responseError.clientRequestID
	}
	if result != nil {
		return result.clientRequestID
	}
	return ""
}

// Retain correlation after Relay responds, including when HTTP status or body
// validation fails. A response to a redirected request is a different operation.
func captureCompletionClientRequestID(sent *http.Request, received *http.Response, result **ChatCompletionResponse, err *error) {
	if received == nil || (received.StatusCode >= 300 && received.StatusCode < 400) ||
		received.Request == nil || received.Request.Method != sent.Method ||
		received.Request.URL.String() != sent.URL.String() {
		return
	}
	values := received.Header.Values("X-Client-Request-ID")
	if len(values) != 1 {
		return
	}
	value := values[0]
	id, parseErr := uuid.Parse(value)
	if parseErr != nil || id.String() != value || id.Version() != 4 || id.Variant() != uuid.RFC4122 ||
		value == strings.TrimPrefix(sent.Header.Get("Authorization"), "Bearer ") {
		return
	}
	if *err != nil {
		*err = &completionResponseError{cause: *err, clientRequestID: value}
	} else if *result != nil {
		(*result).clientRequestID = value
	}
}
