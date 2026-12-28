package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
)

func TestRelayPlanningMaintenance(t *testing.T) {
	for _, tc := range []struct {
		name, groups string
		allowed      bool
	}{
		{"withdrawn same ID", "[102,101]", false},
		{"no snapshot same ID", "[102,101]", false},
		{"same ID renamed", "[102,101]", true},
		{"correct withdrawn", "[101,102]", true},
		{"empty", "[]", false},
		{"remove", "[101]", false},
		{"replace", "[101,104]", false},
		{"duplicate", "[101,101,102]", false},
		{"reorder", "[102,101]", true},
		{"vacant", "[104]", true},
		{"remove vacant", "[101,102]", true},
		{"restore targets", "[101,102]", true},
		{"restore empty", "[101,102]", true},
		{"same group", "[101,102]", true},
		{"new assignment", "[101,102]", false},
		{"shared", "[101,102]", false},
		{"cross-platform", "[101,102]", true},
		{"missing", "[101,102]", false},
		{"unknown", "[101,102]", false},
		{"adopt-shared", "", false},
		{"adopt-missing", "", false},
		{"adopt", "", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newRelayPlanningRenewalExecutionFixture(t)
			p, ctx := f.provider, f.ctx
			source, run := createRelayPlanningHandlerDirectory(t, ctx, f.client, "dept-renewal")
			original := f.client.DirectoryDepartment.Query().OnlyX(ctx)
			f.client.DirectoryDepartment.Create().SetSourceID(source.ID).SetExternalID("dept-next").SetName("Next").SetPath("synthetic/next").SetLastSeenRunID(run.ID).SaveX(ctx)
			p.groups = append(p.groups, relay.Group{ID: 10, Platform: "openai"}, relay.Group{ID: 20, Platform: "openai"})
			a := fmt.Sprint(f.alice.ID)
			assignments := map[string]int64{a: 101, fmt.Sprint(f.bob.ID): 102}
			p.subscriptions[42] = []relay.UserSubscription{{ID: 3, UserID: 42, GroupID: 102, Status: "active"}}
			if tc.name == "vacant" {
				assignments = map[string]int64{}
				delete(p.subscriptions, 41)
				delete(p.subscriptions, 42)
				delete(p.subscriptions, 44)
			}
			row := f.mapping.Update().SetSourceGroupID(20).SetGroupIds([]int64{101, 102}).SetMemberAssignments(assignments).SaveX(ctx)
			switch tc.name {
			case "restore targets":
				row = row.Update().SetGroupIds([]int64{101}).SaveX(ctx)
			case "restore empty":
				row = row.Update().SetGroupIds([]int64{}).SaveX(ctx)
			case "remove vacant", "new assignment":
				row = row.Update().SetGroupIds([]int64{101, 102, 104}).SaveX(ctx)
			}
			s := relayplanning.NewService(f.client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
			h := NewRelayPlanningHandler(s)
			router := gin.New()
			g := router.Group("/admin/relay-planning/mappings", func(c *gin.Context) { c.Set(auth.ContextKeyUser, &auth.UserContext{UserID: f.dana.ID, Role: "admin"}) }, auth.RequireAdmin())
			g.PUT("/:id/rebind", h.Rebind)
			g.POST("/:id/accounts/adopt", h.AdoptCurrentAccounts)
			if _, err := s.ListMappings(ctx, row.ProviderID); err != nil {
				t.Fatal(err)
			}
			switch tc.name {
			case "withdrawn same ID", "correct withdrawn":
				f.client.DirectoryDepartment.DeleteOne(original).ExecX(ctx)
			case "no snapshot same ID":
				source.Update().ClearLastSuccessfulRunID().SaveX(ctx)
			case "same ID renamed":
				original.Update().SetName("Renamed").SaveX(ctx)
			case "shared", "adopt-shared", "cross-platform":
				platform := "openai"
				if tc.name == "cross-platform" {
					platform = "anthropic"
					p.groups[4].Platform = platform
				}
				f.client.RelayGroupMapping.Create().SetProviderID(row.ProviderID).SetDepartmentExternalID("dept-other").SetDepartmentName("Other").SetPlatform(platform).SetTemplateGroupID(10).SetGroupIds([]int64{999}).SetMemberAssignments(map[string]int64{a: 999}).SaveX(ctx)
			case "missing", "adopt-missing":
				delete(p.subscriptions, 42)
			case "same group":
				f.client.RelayGroupMapping.Create().SetProviderID(row.ProviderID).SetDepartmentExternalID("dept-other").SetDepartmentName("Other").SetPlatform("openai").SetTemplateGroupID(10).SetGroupIds([]int64{101}).SaveX(ctx)
			case "new assignment":
				assignments[fmt.Sprint(f.dana.ID)] = 104
				p.subscriptions[44][0].Status = "active"
				row.Update().SetMemberAssignments(assignments).SaveX(ctx)
			case "unknown":
				p.relationshipError = fmt.Errorf("unavailable")
			}
			dept := "dept-next"
			if strings.Contains(tc.name, "same ID") {
				dept = "dept-renewal"
			}
			submit := func(status string) int {
				path := fmt.Sprintf("/admin/relay-planning/mappings/%d", row.ID)
				method, url, body := http.MethodPut, path+"/rebind", fmt.Sprintf(`{"department_id":%q,"source_group_id":20,"template_group_id":10,"group_ids":%s,"status":%q}`, dept, tc.groups, status)
				if tc.groups == "" {
					method, url, body = http.MethodPost, path+"/accounts/adopt", "{}"
				}
				rec := httptest.NewRecorder()
				router.ServeHTTP(rec, httptest.NewRequest(method, url, strings.NewReader(body)))
				return rec.Code
			}
			row = f.client.RelayGroupMapping.GetX(ctx, row.ID)
			code := submit("active")
			after := f.client.RelayGroupMapping.GetX(ctx, row.ID)
			t.Logf("HTTP %d groups=%v assignments=%v adopted=%t department=%s events=%v", code, after.GroupIds, after.MemberAssignments, after.AccountManagementInitialized, after.DepartmentExternalID, p.events)
			beforeJSON, _ := json.Marshal(row)
			afterJSON, _ := json.Marshal(after)
			if tc.allowed {
				if code != 200 || !reflect.DeepEqual(after.MemberAssignments, row.MemberAssignments) {
					t.Fatal("valid maintenance failed")
				}
				if tc.groups != "" {
					b, _ := json.Marshal(after.GroupIds)
					if string(b) != tc.groups || after.DepartmentExternalID != dept || tc.name == "same ID renamed" && after.DepartmentName != "Renamed" {
						t.Fatal("incorrect persisted rebind")
					}
				} else if !after.AccountManagementInitialized {
					t.Fatal("account adoption missing")
				}
				if tc.name == "reorder" {
					for _, status := range []string{"inactive", "active"} {
						if submit(status) != 200 || f.client.RelayGroupMapping.GetX(ctx, row.ID).Status != status {
							t.Fatal("failed status round trip")
						}
					}
				}
			} else if code != 422 || !bytes.Equal(beforeJSON, afterJSON) {
				t.Error("unsafe maintenance must reject and preserve the complete row")
			}
			if len(p.events)+p.accountUpdates+len(p.renewalWrites)+f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
				t.Fatal("unexpected write")
			}
		})
	}
}
