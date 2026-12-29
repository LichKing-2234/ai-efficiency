package teamaccount

import (
	"context"
	"errors"
	"reflect"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestManagerReadsBatchUsersAndKeepRolesInUserOrder(t *testing.T) {
	db := testdb.Open(t)
	managerID, ownerID := seedUsers(t, db)
	svc, account := seedTransferAccount(db, ownerID)
	for _, id := range []int{999, managerID} {
		db.TeamAccountManager.Create().SetTeamAccountID(account.ID).SetUserID(id).SetRole("manager").SaveX(t.Context())
	}
	var userReads int
	var failBatch, failMembership bool
	var cancelRead context.CancelFunc
	db.Intercept(ent.InterceptFunc(func(next ent.Querier) ent.Querier {
		return ent.QuerierFunc(func(ctx context.Context, query ent.Query) (ent.Value, error) {
			switch query.(type) {
			case *ent.TeamAccountManagerQuery:
				if failMembership {
					return nil, errors.New("membership unavailable")
				}
			case *ent.UserQuery:
				userReads++
				if cancelRead != nil {
					cancelRead()
					return nil, ctx.Err()
				}
				if failBatch && userReads == 1 {
					return nil, errors.New("user read unavailable")
				}
			}
			return next.Query(ctx, query)
		})
	}))
	if _, err := svc.Get(t.Context(), 77, false, account.ID); err == nil || userReads != 0 {
		t.Fatalf("nonmember read: err = %v, user queries = %d", err, userReads)
	}
	empty, err := svc.listManagers(t.Context(), account.ID+1)
	if err != nil || empty == nil || len(empty) != 0 || userReads != 0 {
		t.Fatalf("empty list = %#v, err = %v, user queries = %d", empty, err, userReads)
	}
	want := []Manager{
		{UserID: managerID, Username: "owner", Email: "owner@example.com", Role: "manager"},
		{UserID: ownerID, Username: "other", Email: "other@example.com", Role: "owner"},
	}
	got, err := svc.listManagers(t.Context(), account.ID)
	if err != nil || !reflect.DeepEqual(got, want) || userReads != 1 {
		t.Fatalf("managers = %#v, err = %v, user queries = %d", got, err, userReads)
	}
	userReads, failBatch = 0, true
	got, err = svc.listManagers(t.Context(), account.ID)
	if err != nil || !reflect.DeepEqual(got, want) {
		t.Fatalf("after failed batch, managers = %#v, err = %v", got, err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	userReads, cancelRead = 0, cancel
	if _, err := svc.listManagers(ctx, account.ID); err != nil || userReads != 1 {
		t.Fatalf("canceled batch: err = %v, user queries = %d", err, userReads)
	}
	cancelRead = nil
	userReads, failMembership = 0, true
	if _, err := svc.listManagers(t.Context(), account.ID); err == nil || userReads != 0 {
		t.Fatalf("failed membership: err = %v, user queries = %d", err, userReads)
	}
}
