package personalusage

import (
	"context"
	"sync"
	"sync/atomic"
	"time"
)

const (
	statsRequestWait = 6 * time.Second
	statsHandoffTTL  = 20 * time.Second
	maxStatsOrigins  = 8
)

// A slow all-time read can span several HTTP requests. The job, not the
// browser, owns the bounded cache refresh once a pending response is sent.
// Polls resolve the current binding again before looking up this key.
type statsRefreshes struct {
	mu        sync.Mutex
	jobs      map[poolCacheDimensions]*statsJob
	wait      time.Duration
	slots     chan struct{}
	preparing atomic.Bool
}

type statsJob struct {
	done         chan struct{}
	previewReady chan struct{}
	previous     *PreviousAverage
	cancel       context.CancelFunc
	waiters      int
	pending      bool
	response     *StatsResponse
	err          error
}

type statsLoader func(context.Context, func(PreviousAverage)) (*StatsResponse, error)

// A page preparation counts as a waiter until completion. It never joins
// an existing foreground job, which might itself be waiting for its lease.
func (g *statsRefreshes) start(ctx context.Context, key poolCacheDimensions, preparing bool, refreshAfter time.Time, load statsLoader) *statsJob {
	g.mu.Lock()
	defer g.mu.Unlock()
	job := g.jobs[key]
	// A switch away during a pending read can leave a completed handoff.
	// Once the page displays that generation, a manual refresh must not
	// consume it again. An active job is still shared.
	if !refreshAfter.IsZero() && job != nil && job.response != nil &&
		job.response.AsOf != nil && job.response.AsOf.Equal(refreshAfter) {
		delete(g.jobs, key)
		job = nil
	}
	if preparing && job != nil {
		return nil
	}
	if job == nil {
		if g.jobs == nil {
			g.jobs = make(map[poolCacheDimensions]*statsJob)
		}
		// Leave room for the cache's bounded flight to deliver a stale result.
		background, cancel := context.WithTimeout(context.WithoutCancel(ctx), usageStatsRefreshTimeout+RefreshTimeoutMargin)
		job = &statsJob{done: make(chan struct{}), previewReady: make(chan struct{}), cancel: cancel}
		g.jobs[key] = job
		go func() {
			response, err := load(background, func(value PreviousAverage) {
				g.mu.Lock()
				defer g.mu.Unlock()
				if job.previous == nil && g.jobs[key] == job {
					job.previous = &value
					close(job.previewReady)
				}
			})
			cancel()
			g.mu.Lock()
			defer g.mu.Unlock()
			job.response, job.err = response, err
			close(job.done)
			if g.jobs[key] != job {
				return
			}
			if !job.pending {
				delete(g.jobs, key)
				return
			}
			// Hand failures and cache-write misses to the next poll too.
			// Never persist them as successful cache entries.
			time.AfterFunc(statsHandoffTTL, func() {
				g.mu.Lock()
				defer g.mu.Unlock()
				if g.jobs[key] == job {
					delete(g.jobs, key)
				}
			})
		}()
	}
	job.waiters++
	return job
}

func (g *statsRefreshes) read(ctx context.Context, key poolCacheDimensions, request Request, load statsLoader) (*StatsResponse, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	job := g.start(ctx, key, false, request.RefreshAfter, load)

	// Only the initial browser request opts into an early reply. Follow-up
	// checks still wait for completion so a preview cannot exhaust the poll budget.
	var previewReady <-chan struct{}
	if request.PreferPrevious {
		previewReady = job.previewReady
	}
	timer := time.NewTimer(g.wait)
	defer timer.Stop()
	select {
	case <-job.done:
	case <-previewReady:
	case <-timer.C:
	case <-ctx.Done():
	}
	g.mu.Lock()
	defer g.mu.Unlock()
	job.waiters--
	if err := ctx.Err(); err != nil {
		if job.waiters == 0 && !job.pending && g.jobs[key] == job {
			delete(g.jobs, key)
			job.cancel()
		}
		return nil, err
	}
	select {
	case <-job.done:
		if g.jobs[key] == job {
			delete(g.jobs, key)
		}
		return job.response, job.err
	default:
		job.pending = true
		return &StatsResponse{Pending: true, Previous: job.previous}, nil
	}
}
