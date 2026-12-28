package handler

import (
	"context"
	"fmt"
	"net/http"
	"testing"
)

func TestRepoBindingReadbackAfterExplicitSave(t *testing.T) {
	env := setupTestEnv(t)
	first := createHandlerSCMProvider(t, env, "Source A", "github", "https://a.example.com")
	second := createHandlerSCMProvider(t, env, "Source B", "github", "https://b.example.com")
	createHandlerRepo(t, env, first, "alpha", "org/alpha", "https://a.example.com/org/alpha.git")
	ctx := context.Background()
	id := env.client.RepoConfig.Query().OnlyIDX(ctx)
	path := fmt.Sprintf("/api/v1/repos/%d", id)
	response := doRequest(env, http.MethodPut, path, map[string]any{"scm_provider_id": second})
	if response.Code != http.StatusOK {
		t.Fatalf("save status = %d", response.Code)
	}
	if got := env.client.RepoConfig.GetX(ctx, id).QueryScmProvider().OnlyIDX(ctx); got != second {
		t.Fatalf("stored provider = %d, want %d", got, second)
	}
	for provider, want := range map[int]int{first: 0, second: 1} {
		list := doRequest(env, http.MethodGet, fmt.Sprintf("/api/v1/repos?scope=org&scm_provider_id=%d", provider), nil)
		if list.Code != http.StatusOK {
			t.Fatalf("list status = %d", list.Code)
		}
		data := parseResponse(t, list)["data"].(map[string]any)
		if total := int(data["total"].(float64)); total != want {
			t.Fatalf("provider %d has %d rows, want %d", provider, total, want)
		}
	}
}

func TestRepoDirectCreatePreservesOnlyExplicitUnmatchedBinding(t *testing.T) {
	for _, explicit := range []bool{false, true} {
		t.Run(fmt.Sprintf("explicit=%t", explicit), func(t *testing.T) {
			env := setupTestEnv(t)
			source := createHandlerSCMProvider(t, env, "Source B", "github", "https://b.example.com")
			selected := 0
			if explicit {
				selected = source
			}
			response := doRequest(env, http.MethodPost, "/api/v1/repos/direct", map[string]any{
				"scm_provider_id": selected,
				"name":            "second", "full_name": "org/second",
				"clone_url": "https://c.example.com/org/second.git", "default_branch": "main",
			})
			if response.Code != http.StatusCreated {
				t.Fatalf("create status = %d", response.Code)
			}
			ctx := context.Background()
			stored := env.client.RepoConfig.Query().OnlyX(ctx)
			if stored.FullName != "org/second" {
				t.Fatalf("stored repository = %q", stored.FullName)
			}
			bound := stored.QueryScmProvider().IDsX(ctx)
			if explicit {
				if len(bound) != 1 || bound[0] != source {
					t.Fatalf("stored providers = %v, want explicit source %d", bound, source)
				}
			} else if len(bound) != 0 {
				t.Fatalf("unmatched URL retained providers %v", bound)
			}
		})
	}
}
