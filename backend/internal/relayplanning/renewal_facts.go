package relayplanning

import (
	"context"
	"slices"
	"strconv"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/relay"
)

// Renewal may share a recent read from the tree. The ordinary map TTL is
// longer, so check the remaining lifetime before loading a candidate value.
// A replacement between PTTL and GET can only make that value newer. Missing
// timing information always means a live read.
const renewalPreviewFreshness = 15 * time.Second

func (c *Cache) recentFactTime(ctx context.Context, key string, ttl time.Duration, now time.Time) (time.Time, bool) {
	remaining, err := c.store.LeaseTTL(ctx, key)
	age := ttl - remaining
	if err != nil || remaining <= 0 || age < 0 || age > renewalPreviewFreshness {
		return time.Time{}, false
	}
	return now.Add(-age), true
}

// InspectionReadError reports the failed collection without exposing the
// upstream payload. Handlers must not extrapolate this to write outcomes.
type InspectionReadError struct {
	collection string
	cause      error
}

func (e *InspectionReadError) Error() string {
	return "读取 Relay " + e.collection + "失败，请稍后重新检查。"
}
func (e *InspectionReadError) Unwrap() error { return e.cause }

type subscriptionFacts struct {
	groups     []relay.Group
	snapshot   *providerRelationshipSnapshot
	observedAt time.Time
}

func (s *Service) readSubscriptionFacts(ctx context.Context, id int, provider relay.Provider, lister relay.PlatformGroupLister, forceLive bool) (subscriptionFacts, error) {
	load := func(ctx context.Context) (subscriptionFacts, error) {
		var groups []relay.Group
		var snapshot *providerRelationshipSnapshot
		var groupsErr, relationshipsErr error
		groupTime, relationshipTime := s.currentTime(), s.currentTime()
		var reads sync.WaitGroup
		reads.Add(2)
		go func() {
			defer reads.Done()
			if !forceLive && s.cache != nil {
				if at, ok := s.cache.recentFactTime(ctx, s.cache.groupsKey(id), providerGroupsCacheTTL, groupTime); ok {
					if found, ok := s.cache.readGroups(ctx, id); ok && found != nil {
						groups, groupTime = found, at
						return
					}
				}
			}
			groups, groupsErr = lister.ListPlatformGroups(ctx)
			groupTime = s.currentTime()
		}()
		go func() {
			defer reads.Done()
			if !forceLive && s.cache != nil {
				if at, ok := s.cache.recentFactTime(ctx, s.cache.relationshipsKey(id), providerRelationshipsCacheTTL, relationshipTime); ok {
					if found, ok := s.cache.readRelationships(ctx, id); ok && found != nil {
						snapshot, relationshipTime = newProviderRelationshipSnapshot(found), at
						return
					}
				}
			}
			snapshot, relationshipsErr = loadProviderRelationshipSnapshot(ctx, provider)
			relationshipTime = s.currentTime()
		}()
		reads.Wait()
		if groupsErr != nil {
			return subscriptionFacts{}, &InspectionReadError{collection: "分组", cause: groupsErr}
		}
		if relationshipsErr != nil {
			return subscriptionFacts{}, &InspectionReadError{collection: "成员订阅", cause: relationshipsErr}
		}
		if groupTime.Before(relationshipTime) {
			relationshipTime = groupTime
		}
		return subscriptionFacts{groups: groups, snapshot: snapshot, observedAt: relationshipTime}, nil
	}
	// Neither confirmation nor post-write reconciliation may join any
	// pre-existing request, even a live read which happens to be in flight.
	if forceLive {
		return load(ctx)
	}
	return s.renewalFlights.Do(ctx, strconv.Itoa(id), providerFactsReadTimeout, load)
}

// The bulk directory may contain only active subscriptions. Read personal
// records only for verified members with an absent target. Never mutate the
// shared snapshot, or discard extra active groups already seen there.
func renewalDetails(ctx context.Context, provider relay.Provider, mapping *ent.RelayGroupMapping, ids []int, locals map[int]*ent.User, snapshot *providerRelationshipSnapshot, blocked map[int]string) map[int][]relay.UserSubscription {
	type lookup struct {
		local          int
		remote, target int64
		subscriptions  []relay.UserSubscription
		failed         bool
	}
	var missing []lookup
	for _, id := range ids {
		if blocked[id] != "" {
			continue
		}
		uid := int64(*locals[id].RelayUserID)
		target := mapping.MemberAssignments[strconv.Itoa(id)]
		rows := snapshot.byUserID[uid].Subscriptions
		if !slices.ContainsFunc(rows, func(sub relay.UserSubscription) bool {
			return renewalGroupID(sub) == target
		}) {
			missing = append(missing, lookup{local: id, remote: uid, target: target})
		}
	}
	if len(missing) == 0 {
		return nil
	}
	lister, ok := provider.(relay.UserSubscriptionLister)
	var wg sync.WaitGroup
	jobs := make(chan *lookup)
	for range min(4, len(missing)) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for job := range jobs {
				if !ok || ctx.Err() != nil {
					job.failed = true
					continue
				}
				rows, err := lister.ListUserSubscriptions(ctx, job.remote)
				if err != nil {
					job.failed = true
					continue
				}
				for _, sub := range rows {
					gid := renewalGroupID(sub)
					if gid <= 0 || sub.UserID != job.remote || (sub.Group != nil && sub.Group.ID > 0 && sub.Group.ID != gid) {
						job.failed = true
						break
					}
					// Keep only the absent target and any newly observed
					// in-scope conflicts. Never import unrelated history.
					if gid != job.target {
						if !slices.Contains(mapping.GroupIds, gid) {
							continue
						}
						alreadyKnown := slices.ContainsFunc(snapshot.byUserID[job.remote].Subscriptions, func(old relay.UserSubscription) bool {
							return old.ID == sub.ID && renewalGroupID(old) == gid && old.Status == sub.Status
						})
						if alreadyKnown {
							continue
						}
					}
					job.subscriptions = append(job.subscriptions, sub)
				}
			}
		}()
	}
	for i := range missing {
		jobs <- &missing[i]
	}
	close(jobs)
	wg.Wait()
	extra := make(map[int][]relay.UserSubscription, len(missing))
	for _, job := range missing {
		if job.failed {
			blocked[job.local] = "无法核实个人订阅，请稍后重新检查。"
			continue
		}
		extra[job.local] = job.subscriptions
	}
	return extra
}

func renewalGroupID(sub relay.UserSubscription) int64 {
	if sub.GroupID <= 0 && sub.Group != nil {
		return sub.Group.ID
	}
	return sub.GroupID
}
