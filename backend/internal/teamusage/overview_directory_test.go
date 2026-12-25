package teamusage

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type blockingOverviewDirectory struct {
	first   chan struct{}
	release chan struct{}
	reads   atomic.Int32
}

func (p *blockingOverviewDirectory) ListUsers(ctx context.Context) ([]relay.User, error) {
	if p.reads.Add(1) == 1 {
		close(p.first)
	}
	select {
	case <-p.release:
		return nil, errors.New("directory unavailable")
	case <-ctx.Done():
		return nil, ctx.Err()
	}
}

func TestOverviewDirectoryWaiterMayCancelDuringColdLoad(t *testing.T) {
	cache := &overviewDirectoryCache{}
	provider := &blockingOverviewDirectory{first: make(chan struct{}), release: make(chan struct{})}
	done := make(chan error, 1)
	go func() { _, err := cache.load(t.Context(), "test", provider); done <- err }()
	<-provider.first
	defer func() {
		close(provider.release)
		if err := <-done; err == nil {
			t.Error("expected failed upstream read")
		}
	}()
	waiter := make(chan error, 1)
	ctx, cancel := context.WithTimeout(t.Context(), 30*time.Millisecond)
	defer cancel()
	go func() { _, err := cache.load(ctx, "test", provider); waiter <- err }()
	select {
	case err := <-waiter:
		if !errors.Is(err, context.DeadlineExceeded) || provider.reads.Load() != 1 {
			t.Fatalf("waiting caller: %v, reads: %d", err, provider.reads.Load())
		}
	case <-time.After(500 * time.Millisecond):
		t.Fatal("canceled waiter is blocked by another request's directory read")
	}
}
