package teamaccount

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
	"unicode/utf8"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
	"go.uber.org/zap"
)

func TestRelayDisplayNamePreservesLoginAndLeaf(t *testing.T) {
	got := relayDisplayName(strings.Repeat("上级部门 / ", 12)+"工具组", "team-123-2")
	if !utf8.ValidString(got) || len(got) > 100 || !strings.HasSuffix(got, "工具组 (team-123-2)") {
		t.Fatalf("long display name = %q", got)
	}
}

func TestSyncRelayNameUpdatesOnlyManagedLabel(t *testing.T) {
	client := testdb.Open(t)
	ctx := context.Background()
	owner, manager := seedUsers(t, client)
	seedTeamDirectory(t, client)
	account := client.TeamAccount.Create().SetDepartmentExternalID("456").SetName("Team Alpha").
		SetRelayUsername("team-456").SetRelayEmail("team-456@invalid.account").
		SetRelayProviderID(1).SetRelayUserID(77).SetOwnerUserID(owner).SaveX(ctx)
	client.TeamAccountManager.Create().SetTeamAccountID(account.ID).SetRole("owner").SetUserID(owner).SaveX(ctx)
	client.TeamAccountManager.Create().SetTeamAccountID(account.ID).SetRole("manager").SetUserID(manager).SaveX(ctx)

	const desired = "平台研发组 / 工具组 (team-456)"
	user := relay.User{ID: 77, Role: "user", Email: account.RelayEmail, Username: account.RelayUsername, Notes: teamProvisioningNote, AllowedGroups: []relay.Group{{ID: 1, Platform: "test"}}}
	var reads, writes int
	apply := true
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/v1/admin/users/77" {
			t.Errorf("unexpected relay path: %s", r.URL.Path)
			http.NotFound(w, r)
			return
		}
		switch r.Method {
		case http.MethodGet:
			reads++
		case http.MethodPut:
			writes++
			var request map[string]any
			if err := json.NewDecoder(r.Body).Decode(&request); err != nil || len(request) != 1 || request["username"] != desired {
				t.Error("expected only the department display name in the update")
				http.Error(w, "unexpected update", http.StatusBadRequest)
				return
			}
			if apply {
				user.Username = desired
				// The server committed, but the response did not reach the caller.
				// Read-back should settle this without repeating the write.
				http.Error(w, "upstream response lost", http.StatusBadGateway)
				return
			}
		default:
			t.Errorf("unexpected method %s", r.Method)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": user})
	}))
	defer upstream.Close()
	provider := relay.NewSub2apiProvider(upstream.Client(), upstream.URL, "", "", zap.NewNop())
	service := New(client, fakeResolver{provider}, nil, "", nil)

	var denied *PermissionError
	if _, err := service.SyncRelayName(ctx, manager, false, account.ID); !errors.As(err, &denied) || reads != 0 {
		t.Fatalf("plain manager sync = %v, reads = %d", err, reads)
	}
	initial := user
	for _, change := range []func(){
		func() { user.Username = "Manual label" },
		func() { user.Email = "other@example.com" },
		func() { user.Notes = "" },
		func() { user.Role = "admin" },
		func() { user.ID++ },
	} {
		user = initial
		change()
		var conflict *ConflictError
		if _, err := service.SyncRelayName(ctx, owner, false, account.ID); !errors.As(err, &conflict) || writes != 0 {
			t.Fatalf("changed Relay record should be preserved: %v, writes = %d", err, writes)
		}
	}
	user = initial
	apply = false
	if _, err := service.SyncRelayName(ctx, owner, false, account.ID); err == nil || writes != 1 {
		t.Fatalf("missing read-back must not be reported as success: %v, writes = %d", err, writes)
	}
	apply = true
	result, err := service.SyncRelayName(ctx, owner, false, account.ID)
	if err != nil || result.DisplayName != desired || !result.Updated || writes != 2 {
		t.Fatalf("sync result = %+v, %v, writes = %d", result, err, writes)
	}
	result, err = service.SyncRelayName(ctx, manager, true, account.ID)
	if err != nil || result.Updated || writes != 2 {
		t.Fatalf("repeat as administrator = %+v, %v, writes = %d", result, err, writes)
	}
	if event := client.TeamAccountEvent.Query().OnlyX(ctx); event.Action != "relay_name_synced" || *event.ActorUserID != owner {
		t.Fatal("expected one owner sync event")
	}
	if saved := client.TeamAccount.GetX(ctx, account.ID); saved.RelayEmail != account.RelayEmail || saved.RelayUsername != account.RelayUsername {
		t.Fatal("sync must leave the login identity intact")
	}
}

func seedTeamDirectory(t *testing.T, client *ent.Client) {
	t.Helper()
	ctx := context.Background()
	source := client.DirectorySource.Create().SetName("Example Directory").SetDsl("{}").SaveX(ctx)
	run := client.DirectorySyncRun.Create().SetSourceID(source.ID).SetMode("apply").
		SetStatus("completed").SetPhase("completed").SetCompletedAt(time.Now()).SaveX(ctx)
	client.DirectorySource.UpdateOne(source).SetLastSuccessfulRunID(run.ID).ExecX(ctx)
	sourceID, runID := source.ID, run.ID
	client.DirectoryDepartment.Create().SetSourceID(sourceID).SetLastSeenRunID(runID).
		SetExternalID("123").SetName("平台研发组").SaveX(ctx)
	client.DirectoryDepartment.Create().SetSourceID(sourceID).SetLastSeenRunID(runID).
		SetExternalID("456").SetName("工具组").SetEffectiveParentExternalID("123").SaveX(ctx)
}

func TestCreateUsesDepartmentNameWithoutChangingLogin(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	ownerID, _ := seedUsers(t, client)
	seedTeamDirectory(t, client)
	seedProvider(t, client)
	provider := newFakeProvider()
	service := New(client, fakeResolver{provider}, fakeScope{departments: []string{"456"}}, strings.Repeat("ab", 32), nil)
	account, err := service.CreateForRepresentative(ctx, RepresentativeCreateInput{ActorUserID: ownerID, DepartmentExternalID: "456"})
	if err != nil {
		t.Fatal(err)
	}
	req := provider.created[0]
	if req.Username != "平台研发组 / 工具组 (team-456)" || req.Email != "team-456@invalid.account" || account.RelayUsername != "team-456" {
		t.Error("expected a department label in Relay and the original login alias and email")
	}
}
