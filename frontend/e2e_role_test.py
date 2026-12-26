"""
Playwright E2E test: verify that SSO (user role) and Dev Login (admin role)
see different content on the Settings page.

After task-zone frontend refactor:
- Dev login (admin): Settings page accessible, Admin Console task zones visible
- SSO user (user role): Admin links hidden in sidebar, /settings and /admin/users redirect to /

Usage:
  python frontend/e2e_role_test.py
  AE_E2E_BASE_URL=http://127.0.0.1:PORT npm run test:e2e:role
"""

import sys
import os
import json
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright

BASE = os.environ.get("AE_E2E_BASE_URL", "http://localhost:5173").rstrip("/")
API = "http://localhost:8081/api/v1"
SCREENSHOT_DIR = os.environ.get("AE_E2E_SCREENSHOT_DIR", "/tmp/ae-e2e-role")
CAPTURE_MATRIX = os.environ.get("AE_E2E_CAPTURE_MATRIX") == "1"

passed = 0
failed = 0
errors = []
unmocked_matrix_requests = set()

VIEWPORTS = (
    ("mobile", 390, 844),
    ("tablet", 768, 1024),
    ("desktop-boundary", 1024, 900),
    ("wide-boundary", 1280, 900),
    ("desktop", 1440, 900),
)

USER_ROUTE_CASES = (
    {
        "path": "/usage",
        "selector": "[data-testid='usage-center-tabs']",
        "state_selectors": ("[data-testid='usage-group-quotas']", "[data-model-row]"),
        "fit_selectors": ("[data-testid='usage-center-tabs'] .el-segmented__item-label",),
        "exercise": "usage-personal",
    },
    {
        "path": "/usage/team",
        "selector": "[data-testid='team-overview-content']",
        "fit_selectors": ("[data-testid='team-overview-member-pagination']",),
        "state_selectors": (
            "[data-testid='team-overview-summary']",
            "[data-testid='team-overview-trend']",
            "[data-testid='team-overview-ranking-table']",
        ),
        "exercise": "team-views",
    },
    {
        "path": "/usage/members/7",
        "selector": "[data-testid='member-usage-back']",
        "state_selectors": ("[data-subscription-row]", "[data-model-row]"),
    },
    {
        "path": "/usage/pools",
        "selector": "[data-testid='pool-overview']",
        "state_selectors": ("[data-testid='pool-ranking']",),
        "fit_selectors": ("[data-testid='usage-center-tabs'] .el-segmented__item-label",),
    },
    {
        "path": "/usage/quota-reset",
        "selector": "[data-testid='quota-reset-queue-selector']",
        "state_selectors": ("[data-testid='quota-reset-row-1']",),
        "exercise": "quota-user",
    },
    {"path": "/work-items", "selector": "main h1:has-text('Work Items')"},
    {"path": "/activity", "selector": "[data-testid='activity-v2-analytics']", "exercise": "activity-v2"},
    {"path": "/activity/teams", "selector": "[data-testid='activity-team-team-alpha']"},
    {"path": "/activity/teams/team-alpha", "selector": "[data-testid='activity-v2-analytics']"},
    {
        "path": "/activity/members/7",
        "selector": "[data-testid='activity-range-refresh']",
        "exercise": "activity-member",
    },
    {
        "path": "/user",
        "selector": "[data-testid='primary-onboarding-flow']",
        "state_selectors": (
            "[data-testid='provider-2']",
            "[data-testid='group-group-alpha']",
            "[data-testid='primary-onboarding-action']",
        ),
        "exercise": "user-onboarding",
    },
)

ADMIN_ROUTE_CASES = (
    {
        "path": "/repos",
        "selector": "[data-testid='repo-binding-filter']",
        "fit_selectors": ("[data-testid='repo-row'] > div:first-child", "[data-testid='repo-pagination']"),
        "exercise": "repo-dialog",
    },
    {"path": "/repos/9", "selector": "[data-testid='repo-operations']"},
    {
        "path": "/usage/quota-reset",
        "selector": "[data-testid='quota-reset-tab-admin']",
        "exercise": "quota-admin",
    },
    {
        "path": "/admin/users",
        "selector": "[data-testid='admin-users-view-users']",
        "exercise": "admin-users-layout",
        "desktop_min_width": 1440,
        "fit_selectors": ("[data-testid='admin-users-pagination']",),
        "state_selectors": ("[data-admin-user-list='mobile']", "[data-admin-user-row]"),
        "desktop_state_selectors": ("[data-admin-user-list='desktop']", "[data-admin-user-row]"),
        "desktop_fit_selectors": (
            "[data-admin-user-list='desktop'] .el-tag",
            "[data-testid='admin-user-timestamps-7']",
            "[data-testid='admin-user-desktop-actions-7']",
        ),
    },
    {
        "path": "/admin/directory/offboarding",
        "selector": "[data-testid='offboarding-search']",
        "fit_selectors": ("[data-testid='offboarding-pagination']",),
        "exercise": "offboarding-dialog",
    },
    {
        "path": "/settings",
        "selector": "[data-testid='settings-section-select']",
        "desktop_selector": "[data-testid='settings-tab-ai-services']",
        "exercise": "settings-dialog",
    },
)

PUBLIC_ROUTE_CASES = (
    {"path": "/login", "selector": "[data-testid='username-field']", "authenticated": False},
    {
        "path": "/oauth/authorize?client_id=ae-cli&redirect_uri=http%3A%2F%2F127.0.0.1%2Fcallback&state=e2e-state",
        "expected_path": "/oauth/authorize",
        "selector": "a[href^='/login?redirect=']",
        "authenticated": False,
    },
    {"path": "/oauth/device", "selector": "[data-testid='device-code']", "authenticated": True},
)


def screenshot(page, name):
    if page.locator("[role='dialog']:visible").count() == 0:
        page.wait_for_function("getComputedStyle(document.body).overflow !== 'hidden'")
    page.evaluate("""() => new Promise((resolve) => {
        window.scrollTo(0, 0)
        requestAnimationFrame(() => requestAnimationFrame(resolve))
    })""")
    page.screenshot(path=f"{SCREENSHOT_DIR}/{name}.png", full_page=True)


def report(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  ✅ {name}")
    else:
        failed += 1
        errors.append((name, detail))
        print(f"  ❌ {name}: {detail}")


def fulfill_json(route, data, status=200):
    route.fulfill(
        status=status,
        content_type="application/json",
        body=json.dumps({"code": 0 if status < 400 else status, "data": data} if status < 400 else {
            "code": status,
            "message": data.get("message", "Mock request failed"),
        }),
    )


def team_usage_member():
    return {
        "rank": 1,
        "user_id": 7,
        "display_name": "Alice",
        "email": "alice@example.com",
        "department_external_id": "team-alpha",
        "department_external_ids": ["team-alpha"],
        "department_display_path": "Team Alpha",
        "relay_user_id": 107,
        "range_actual_cost": 12.5,
        "today_actual_cost": 1.5,
        "total_actual_cost": 12.5,
        "total_tokens": 4200,
        "subscription_count": 1,
        "selectable": True,
    }


def team_usage_snapshot():
    return {
        "as_of": "2026-08-08T08:00:00Z",
        "fresh_until": "2026-08-08T08:01:00Z",
        "stale_until": "2026-08-08T08:05:00Z",
        "cache_status": "fresh",
        "source_status": "ok",
        "scope_version": "scope-e2e",
        "request_id": "request-e2e",
        "window": {
            "start_date": "2026-07-10",
            "end_date": "2026-08-08",
            "granularity": "day",
            "today": "2026-08-08",
            "rolling_days": 30,
            "timezone": "Asia/Shanghai",
        },
    }


def quota_reset_request(request_id, requester_name, requester_email):
    return {
        "id": request_id,
        "requester_user_id": 7,
        "requester_display_name": requester_name,
        "requester_email": requester_email,
        "provider_id": 3,
        "group_id": f"group-{request_id}",
        "group_name": "Group Alpha" if request_id == 1 else "Group Beta",
        "group_platform": "openai",
        "reason": "Need reset for representative E2E validation",
        "status": "pending",
        "workflow_version": 2,
        "current_step": 0,
        "workflow_steps": [{
            "step_number": 1,
            "label": "Company / Team Alpha",
            "admin_fallback": False,
            "status": "active",
        }],
        "resolved_approver_user_ids": [999],
        "matched_department_paths": [],
        "created_at": "2026-08-08T07:00:00Z",
        "updated_at": "2026-08-08T07:00:00Z",
    }


def user_usage_snapshot():
    return {
        "configured": True,
        "range": {
            "start_date": "2026-07-10",
            "end_date": "2026-08-08",
            "granularity": "day",
            "timezone": "Asia/Shanghai",
        },
        "stats": {
            "total_requests": 12,
            "total_input_tokens": 1000,
            "total_output_tokens": 500,
            "total_cache_creation_tokens": 20,
            "total_cache_read_tokens": 30,
            "total_tokens": 1550,
            "total_cost": 0.25,
            "total_actual_cost": 0.2,
            "today_requests": 2,
            "today_input_tokens": 100,
            "today_output_tokens": 50,
            "today_cache_creation_tokens": 2,
            "today_cache_read_tokens": 3,
            "today_tokens": 155,
            "today_cost": 0.025,
            "today_actual_cost": 0.02,
            "average_duration_ms": 850,
            "rpm": 2,
            "tpm": 3000,
        },
        "trend": [{
            "date": "2026-08-08",
            "requests": 2,
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_creation_tokens": 2,
            "cache_read_tokens": 3,
            "total_tokens": 155,
            "cost": 0.025,
            "actual_cost": 0.02,
        }],
        "models": [{
            "model": "example-model",
            "requests": 12,
            "input_tokens": 1000,
            "output_tokens": 500,
            "cache_creation_tokens": 20,
            "cache_read_tokens": 30,
            "total_tokens": 1550,
            "cost": 0.25,
            "actual_cost": 0.2,
        }],
        "group_quotas": {
            "status": "ok",
            "unit_label": "USD",
            "message": "",
            "groups": [{
                "group_id": "group-1",
                "group_name": "Group Alpha",
                "platform": "openai",
                "used_amount": 12.5,
                "quota_amount": 100,
                "is_unlimited": False,
                "quota_source": "api_key",
            }],
        },
        "usage_freshness": {
            "as_of": "2026-08-08T08:00:00Z",
            "fresh_until": "2026-08-08T08:01:00Z",
            "stale_until": "2026-08-08T08:05:00Z",
            "cache_status": "fresh",
            "source_status": "ok",
        },
    }


def admin_user():
    return {
        "id": 7,
        "username": "alice",
        "email": "alice@example.com",
        "role": "user",
        "auth_source": "ldap",
        "relay_user_id": 107,
        "relay_auth_password": "",
        "department": {
            "external_id": "team-alpha",
            "name": "Team Alpha",
            "path": "team-alpha",
            "display_path": "Team Alpha",
        },
        "created_at": "2026-08-01T00:00:00Z",
        "updated_at": "2026-08-08T08:00:00Z",
    }


def mock_matrix_api(route, role):
    global unmocked_matrix_requests
    path = urlparse(route.request.url).path
    if path == "/api/v1/user/providers/2/groups/group-alpha/credential" and route.request.method == "POST":
        fulfill_json(route, {
            "api_key_id": 17,
            "name": "alice",
            "status": "active",
            "secret": "sk-example-openai-123456",
        })
        return
    if path == "/api/v1/user/providers/2/groups/group-alpha/models":
        fulfill_json(route, {"models": []})
        return
    repo = {
        "id": 9,
        "repo_key": "github.com/example-org/repo-a",
        "name": "repo-a",
        "full_name": "example-org/repo-a",
        "clone_url": "https://github.com/example-org/repo-a.git",
        "default_branch": "main",
        "status": "active",
        "binding_state": "bound",
        "group_id": 1,
        "scm_provider_id": 3,
        "created_at": "2026-08-01T00:00:00Z",
        "edges": {},
    }
    repo_pr = {
        "id": 21,
        "scm_pr_id": 88,
        "scm_pr_url": "https://example.com/pull/88",
        "author": "alice",
        "title": "Improve activity presentation",
        "source_branch": "feat/activity",
        "target_branch": "main",
        "status": "merged",
        "labels": [],
        "lines_added": 40,
        "lines_deleted": 5,
        "cycle_time_hours": 8,
        "merged_at": "2026-08-08T08:00:00Z",
        "created_at": "2026-08-07T08:00:00Z",
        "usage_status": "fresh",
        "usage_input_tokens": 1200,
        "usage_output_tokens": 500,
        "usage_credit_usage": 1.25,
        "usage_refreshed_at": "2026-08-08T08:00:00Z",
    }
    team_identity = {
        "external_id": "team-alpha",
        "parent_external_id": None,
        "name": "Team Alpha",
        "display_path": "Team Alpha",
        "member_count": 1,
    }

    snapshot = team_usage_snapshot()
    member = team_usage_member()
    mine_request = quota_reset_request(1, "Alice", "alice@example.com")
    approval_request = quota_reset_request(2, "Bob", "bob@example.org")
    approval_request["workflow_steps"].append({
        "step_number": 2,
        "label": "Company / Group Beta",
        "admin_fallback": False,
        "status": "queued",
    })
    usage_snapshot = user_usage_snapshot()
    no_credits_source = {
        "available": False, "configured": False, "status": "no_source",
        "as_of": "2026-08-20T08:00:00Z", "credits": 0, "credits_saved": 0,
        "requests": 0, "input_tokens": 0, "output_tokens": 0,
        "by_model": [], "by_day": [], "partial": False,
    }
    team_credits = {
        **no_credits_source, "users": [], "departments": [], "key_count": 0,
        "requested_users": 0, "counted_users": 0,
    }
    if path == "/api/v1/user/pool-usage/trend":
        query = parse_qs(urlparse(route.request.url).query)
        date = query["start_date"][0]
        if query.get("granularity") == ["hour"]:
            date += " 00:00"
        fulfill_json(route, {"items": [{"date": date, "total_tokens": 124, "actual_cost": 7}]})
        return
    if path == "/api/v1/user/team-usage/organization" and parse_qs(urlparse(route.request.url).query).get("parent_department_external_id") == ["team-alpha"]:
        fulfill_json(route, {
            **snapshot,
            "parent_department_external_id": "team-alpha",
            "departments": [],
            "members": [member],
        })
        return
    responses = {
        "/api/v1/telemetry/web-vitals": {},
        "/api/v1/user/owner-accounts/scope": {"account_count": 0, "mutations_enabled": False},
        "/api/v1/user/team-accounts": {"items": []},
        "/api/v1/user/usage/recent-stats": {
            "available": True,
            "stats": {"requests": 10, "duration_samples": 9, "average_duration_ms": 125, "rpm": 2, "tpm": 312},
        },
        "/api/v1/user/usage/stats": {"available": True, "stats": usage_snapshot["stats"]},
        "/api/v1/user/usage/kiro": {
            **no_credits_source, "available": True, "configured": True, "status": "ok",
            "key_found": True, "credits": 1_234_567.89, "lifetime_credits": 1_234_567.89, "lifetime_requests": 2,
        },
        "/api/v1/user/pool-usage/pools": {
            "items": [{"group_id": 77, "name": "Pool Alpha", "platform": "openai"}],
        },
        "/api/v1/user/pool-usage/ranking": {
            "items": [{
                "user_id": 7, "display_name": "Alice", "is_self": True,
                "total_tokens": 124, "actual_cost": 7,
            }],
            "total_tokens": 124, "actual_cost": 7,
        },
        "/api/v1/user/team-usage/credits": team_credits,
        "/api/v1/user/team-usage/subjects/7/usage/credits": team_credits,
        "/api/v1/user/team-usage/scope": {
            "is_representative": True,
            "departments": [{
                "external_id": "team-alpha",
                "name": "Team Alpha",
                "display_path": "Team Alpha",
                "subtree_member_count": 1,
                "matched_user_count": 1,
            }],
        },
        "/api/v1/user/team-usage/summary": {
            **snapshot,
            "summary": {
                "unavailable": False,
                "unavailable_reason": None,
                "member_count": 1,
                "relay_member_count": 1,
                "range_actual_cost": 12.5,
                "range_total_tokens": 4200,
                "today_actual_cost": 1.5,
                "total_actual_cost": 12.5,
                "unit_label": "USD",
            },
        },
        "/api/v1/user/team-usage/trend": {
            **snapshot,
            "top_members": [member],
            "top_member_trend": {
                "unit_label": "USD",
                "rank_basis": "range_total_tokens",
                "unavailable": False,
                "unavailable_reason": None,
                "series": [{
                    "user_id": 7,
                    "display_name": "Alice",
                    "rank": 1,
                    "unavailable": False,
                    "unavailable_reason": None,
                    "points": [{"date": "2026-08-08", "actual_cost": 1.5, "total_tokens": 4200}],
                }],
            },
            "department_trend": {
                "unit_label": "USD",
                "unavailable": False,
                "unavailable_reason": None,
                "comparison_total_count": 1,
                "comparison_truncated": False,
                "series": [{
                    "series_type": "team_total",
                    "display_name": "Team total",
                    "rank": 0,
                    "unavailable": False,
                    "unavailable_reason": None,
                    "points": [{"date": "2026-08-08", "actual_cost": 1.5, "total_tokens": 4200}],
                }],
            },
        },
        "/api/v1/user/team-usage/members": {
            **snapshot,
            "items": [member],
            "total_count": 100,
            "next_cursor": "cursor-e2e-page-2",
        },
        "/api/v1/user/team-usage/organization": {
            **snapshot,
            "parent_department_external_id": None,
            "departments": [{
                "department_external_id": "team-alpha",
                "parent_external_id": None,
                "name": "Team Alpha",
                "display_path": "Team Alpha",
                "depth": 0,
                "child_count": 0,
                "has_children": False,
                "direct_member_count": 1,
                "aggregate_member_count": 1,
                "connected_member_count": 1,
                "range_actual_cost": 12.5,
                "range_total_tokens": 4200,
            }],
            "members": [],
        },
        "/api/v1/user/usage/dashboard": {
            **usage_snapshot,
            "trend": [{**usage_snapshot["trend"][0], "input_tokens": 1_234_567_835, "total_tokens": 1_234_567_890}],
        },
        "/api/v1/user/usage/group-quotas": {
            "group_quotas": usage_snapshot["group_quotas"],
            "quota_freshness": {
                "as_of": "2026-08-08T08:00:00Z",
                "cache_status": "uncached",
                "source_status": "ok",
            },
        },
        "/api/v1/user/usage/group-pool-usage": {
            "group_pool_usage": {
                "status": "ok",
                "groups": [{
                    "group_id": "group-1",
                    "status": "ok",
                    "average_weekly_utilization": 37.5,
                    "valid_oauth_accounts": 3,
                    "total_active_oauth_accounts": 4,
                    "next_reset_at": "2026-08-23T08:00:00Z",
                    "as_of": "2026-08-20T08:00:00Z",
                }],
            },
            "pool_usage_freshness": {
                "as_of": "2026-08-20T08:00:00Z",
                "cache_status": "uncached",
                "source_status": "ok",
            },
        },
        "/api/v1/user/quota-reset/options": {
            "provider_id": 2,
            "groups": [{
                "group_id": "group-alpha",
                "group_name": "Group Alpha",
                "platform": "openai",
                "daily_usage_usd": 10,
                "weekly_usage_usd": 20,
                "monthly_usage_usd": 30,
                "daily_limit_usd": 100,
            }, {
                "group_id": "group-beta",
                "group_name": "Group Beta",
                "platform": "openai",
                "daily_usage_usd": 5,
                "weekly_usage_usd": 15,
                "monthly_usage_usd": 20,
                "owner_reset": {
                    "enabled": True,
                    "owners": [{"name": "alice", "self": True, "credits": "none"}],
                },
            }],
        },
        "/api/v1/user/team-usage/subjects/7/usage/dashboard": {
            **usage_snapshot,
            "subject": {
                "subject_type": "member",
                "user_id": 7,
                "display_name": "Alice",
                "email": "alice@example.com",
                "department_external_id": "team-alpha",
                "department_external_ids": ["team-alpha"],
                "department_display_path": "Team Alpha",
                "relay_user_id": 107,
                "selectable": True,
            },
            "subject_subscription_groups": [{
                "group_id": "group-1",
                "group_name": "Group Alpha",
                "platform": "openai",
                "subscription_status": "active",
                "system_default_multiplier": 1,
                "inherited_default_multiplier": 1,
                "effective_multiplier": 1,
                "multiplier_source": "system",
                "daily_display_used_usd": 1,
                "weekly_display_used_usd": 5,
                "monthly_display_used_usd": 12.5,
                "daily_usage_usd": 1,
                "weekly_usage_usd": 5,
                "monthly_usage_usd": 12.5,
                "monthly_effective_allowance_usd": 100,
                "usage_value_basis": "raw_actual_cost",
                "quota_window_basis": "calendar_month",
                "editable": True,
            }],
        },
        "/api/v1/user/quota-reset/requests": {
            "items": [mine_request], "page": 1, "page_size": 20, "total": 1,
        },
        "/api/v1/user/quota-reset/approvals": {
            "items": [approval_request], "page": 1, "page_size": 20, "total": 1,
        },
        "/api/v1/admin/quota-reset/requests": {
            "items": [approval_request] if role == "admin" else [],
            "page": 1,
            "page_size": 20,
            "total": 1 if role == "admin" else 0,
        },
        "/api/v1/repos": {"items": [repo], "total": 41, "page": 1, "page_size": 20},
        "/api/v1/repos/inventory": [{
            "provider_key": "scm_provider:3",
            "provider_id": 3,
            "name": "GitHub",
            "type": "github",
            "total_repos": 41,
            "bound_repos": 41,
            "unbound_repos": 0,
            "active_repos": 1,
            "webhook_failed_repos": 0,
            "scopes": [{
                "scope": "example-org",
                "total_repos": 41,
                "bound_repos": 41,
                "unbound_repos": 0,
                "active_repos": 1,
                "webhook_failed_repos": 0,
            }],
        }],
        "/api/v1/repos/9": repo,
        "/api/v1/repos/9/prs": {
            "items": [repo_pr],
            "total": 1,
            "summary": {
                "total": 1,
                "with_usage": 1,
                "pending_upload": 0,
                "no_checkpoint": 0,
                "refresh_failed": 0,
            },
        },
        "/api/v1/repos/9/pr-sync-job/latest": None,
        "/api/v1/activity/v2/teams/team-alpha/member-availability": {
            "contract_version": "activity-v2",
            "scope_version": "scope-e2e",
            "team": team_identity,
            "available_user_ids": [7],
        },
        "/api/v1/activity/v2/overview": {
            "contract_version": "activity-v2",
            "scope_version": "scope-e2e",
            "from": "2026-07-10",
            "to": "2026-08-08",
            "timezone": "Asia/Shanghai",
            "committed_tokens": 4200,
            "claim_coverage": {"complete": True, "lower_bound": False},
            "scm_coverage": {"complete": True, "affected_repositories": 0},
            "ratio": {
                "state": "exact",
                "committed_tokens": 4200,
                "total_tokens": 10000,
                "percent": 42,
                "percentage_point_change": 2.5,
            },
            "trend": [{"date": "2026-08-08", "direct_tokens": 4200, "shared_tokens": 600, "involved_tokens": 4200}],
            "readiness": {"state": "active"},
        },
        "/api/v1/activity/v2/repositories": {
            "items": [{
                "repo_config_id": 9,
                "name": "example-org/a-very-long-repository-name-for-responsive-layout",
                "direct_tokens": 4200,
                "direct_share": 100,
                "shared_tokens": 600,
                "token_change": 300,
            }],
        },
        "/api/v1/activity/v2/pull-requests": {
            "items": [{
                "pr_record_id": 21,
                "repo_config_id": 9,
                "repository_name": "example-org/a-very-long-repository-name-for-responsive-layout",
                "scm_pr_id": 88,
                "title": "Improve Activity presentation with a deliberately long responsive title",
                "url": "https://example.com/pull/88",
                "status": "merged",
                "involved_tokens": 4200,
                "overlap_state": "shared",
                "token_change": 300,
                "commits": [{"repo_config_id": 9, "commit_sha": "abcdef1234567890"}],
            }],
        },
        "/api/v1/attribution/status": {
            "state": "active",
            "retryable": False,
            "latest_accepted_at": "2026-08-08T08:00:00Z",
        },
        "/api/v1/admin/users": {"items": [admin_user()], "total": 41, "page": 1, "page_size": 20},
        "/api/v1/admin/users/department-options": {
            "items": [], "selected": None, "total": 0, "page": 1, "page_size": 20,
        },
        "/api/v1/admin/users/subscription-options": {"providers": []},
        "/api/v1/admin/users/subscription-jobs/latest": None,
        "/api/v1/admin/directory/offboarding-candidates": {
            "items": [{
                "user_id": 7,
                "username": "bob",
                "email": "bob@example.org",
                "auth_source": "ldap",
                "relay_user_id": 97,
                "reason": "missing_from_latest_full_company_directory",
                "directory_run_id": 3,
            }],
            "page": 1,
            "page_size": 20,
            "total": 41,
        },
    }

    if path in responses:
        fulfill_json(route, responses[path])
        return
    unmocked_matrix_requests.add(path)
    fulfill_json(route, {"message": f"No E2E mock for {path}"}, status=503)


def clear_auth_routes(page):
    for pattern in [
        "**/api/v1/**",
        "**/api/v1/auth/options",
        "**/api/v1/auth/dev-login",
        "**/api/v1/auth/refresh",
        "**/api/v1/auth/me",
        "**/api/v1/efficiency/dashboard",
        "**/api/v1/user/providers",
        "**/api/v1/work-items/counts",
        "**/api/v1/scm-providers**",
        "**/api/v1/admin/providers**",
        "**/api/v1/admin/credentials**",
        "**/api/v1/system/version**",
        "**/api/v1/admin/settings/ldap**",
        "**/oauth/authorize/approve",
        "**/oauth/device/verify",
    ]:
        try:
            page.unroute(pattern)
        except Exception:
            pass


def mock_auth_endpoints(page, role="admin"):
    clear_auth_routes(page)

    page.route("**/api/v1/**", lambda route: mock_matrix_api(route, role))
    page.route("**/oauth/authorize/approve", lambda route: fulfill_json(
        route,
        {"redirect_uri": "http://127.0.0.1/callback?code=e2e-code"},
    ))
    page.route("**/oauth/device/verify", lambda route: fulfill_json(route, {"status": "approved"}))

    page.route("**/api/v1/auth/options", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "ldap_enabled": True,
                "dev_login_enabled": True,
            },
        }),
    ))

    page.route("**/api/v1/auth/dev-login", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "token": f"{role}-token",
                "refresh_token": f"{role}-refresh",
            },
        }),
    ))

    page.route("**/api/v1/auth/refresh", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "token": f"{role}-token-refreshed",
                "refresh_token": f"{role}-refresh",
            },
        }),
    ))

    page.route("**/api/v1/auth/me", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "id": 1 if role == "admin" else 999,
                "username": "admin" if role == "admin" else "sso_test_user",
                "email": "admin@example.com" if role == "admin" else "alice@example.com",
                "role": role,
                "auth_source": "dev" if role == "admin" else "relay_sso",
                "reporting_capabilities": {
                    "setup_available": True,
                    "readiness_available": True,
                },
            },
        }),
    ))

    page.route("**/api/v1/efficiency/dashboard", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 0, "data": {"total_repos": 0, "tracked_workflows": 0, "total_ai_prs": 0}}),
    ))
    page.route("**/api/v1/user/providers", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "providers": [{
                    "id": 2,
                    "name": "example",
                    "display_name": "Example AI",
                    "base_url": "https://api.example.com",
                    "default_model": "gpt-5.4",
                    "is_primary": True,
                    "groups": [{
                        "group_id": "group-alpha",
                        "group_name": "Group Alpha",
                        "platform": "openai",
                        "credential": {"state": "missing"},
                    }],
                }],
                "message": "",
            },
        }),
    ))
    page.route("**/api/v1/work-items/counts", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "quota_reset_approval_count": 1,
                "quota_reset_admin_count": 1 if role == "admin" else 0,
                "ai_access_setup_count": 0,
                "offboarding_count": 0,
                "total_count": 1,
            },
        }),
    ))
    page.route("**/api/v1/scm-providers**", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 0, "data": {"items": [], "total": 0, "page": 1, "page_size": 20}}),
    ))
    page.route("**/api/v1/admin/providers**", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 0, "data": []}),
    ))
    page.route("**/api/v1/admin/credentials**", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 0, "data": []}),
    ))
    page.route("**/api/v1/system/version**", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "version": {"version": "v0.0.0-test", "commit": "test", "build_time": "2026-01-01T00:00:00Z"},
                "check_enabled": True,
                "checked": route.request.method == "POST",
                "update_available": False,
                "latest_release": {"version": "v0.0.0-test", "url": "https://example.com/releases/v0.0.0-test"},
            },
        }),
    ))
    page.route("**/api/v1/admin/settings/ldap**", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({"code": 0, "data": {"url": "", "base_dn": "", "bind_dn": "", "user_filter": "", "tls": False}}),
    ))


def do_dev_login(page, role="admin"):
    """Seed an authenticated session with the requested role for role-gating checks."""
    mock_auth_endpoints(page, role)
    page.goto(f"{BASE}/login")
    page.wait_for_load_state("networkidle")
    page.evaluate(
        """([token, refresh]) => {
            localStorage.setItem('token', token)
            localStorage.setItem('refresh_token', refresh)
        }""",
        [f"{role}-token", f"{role}-refresh"],
    )
    page.goto(BASE)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)


def do_logout(page):
    """Logout via sidebar button."""
    page.goto(BASE)
    page.wait_for_load_state("networkidle")
    logout_btn = page.locator("button[title='Logout']")
    if logout_btn.is_visible():
        logout_btn.click()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(500)
    clear_auth_routes(page)


def overflow_state(page):
    return page.evaluate("""() => {
        const main = document.querySelector('main')
        return {
            viewport: window.innerWidth,
            documentWidth: document.documentElement.scrollWidth,
            bodyWidth: document.body.scrollWidth,
            mainWidth: main?.clientWidth ?? 0,
            mainContentWidth: main?.scrollWidth ?? 0,
        }
    }""")


def expected_selector(case, width):
    if width >= case.get("desktop_min_width", 1280) and case.get("desktop_selector"):
        return case["desktop_selector"]
    return case["selector"]


def expected_state_selectors(case, width):
    if width >= case.get("desktop_min_width", 1280) and case.get("desktop_state_selectors"):
        return case["desktop_state_selectors"]
    return case.get("state_selectors", ())


def expected_fit_selectors(case, width):
    if width >= case.get("desktop_min_width", 1280) and case.get("desktop_fit_selectors"):
        return case["desktop_fit_selectors"]
    return case.get("fit_selectors", ())


def content_fits_containers(page, selectors):
    for selector in selectors:
        elements = page.locator(selector)
        if elements.count() == 0:
            return False
        if not elements.evaluate_all("""elements => elements.every((element) => {
            const container = element.closest('.cell') ?? element.parentElement
            const main = element.closest('main')
            if (!container || !main) return false
            const elementRect = element.getBoundingClientRect()
            const containerRect = container.getBoundingClientRect()
            const mainRect = main.getBoundingClientRect()
            return elementRect.left >= containerRect.left - 0.5
                && elementRect.right <= containerRect.right + 0.5
                && elementRect.left >= mainRect.left - 0.5
                && elementRect.right <= mainRect.right + 0.5
                && element.scrollWidth <= element.clientWidth
                && element.scrollHeight <= element.clientHeight
        })"""):
            return False
    return True


def controls_meet_touch_height(page, selectors, minimum=44):
    for selector in selectors:
        elements = page.locator(selector)
        if elements.count() == 0:
            return False
        if not elements.evaluate_all("""(elements, minimum) => elements
            .filter((element) => {
                const style = window.getComputedStyle(element)
                return element.getClientRects().length > 0
                    && style.display !== 'none'
                    && style.visibility !== 'hidden'
            })
            .every((element) => {
                const control = element.closest('.el-button, .el-input, .el-select, .el-radio-button') ?? element
                return control.getBoundingClientRect().height >= minimum
            })""", minimum):
            return False
    return True


def radio_surfaces_match_touch_targets(page, minimum=44):
    return page.locator("main .el-radio-button").evaluate_all("""(elements, minimum) => elements
        .filter((element) => {
            const style = window.getComputedStyle(element)
            return element.getClientRects().length > 0
                && style.display !== 'none'
                && style.visibility !== 'hidden'
        })
        .every((element) => {
            const surface = element.querySelector(':scope > span')
            if (!surface) return false
            const targetBox = element.getBoundingClientRect()
            const surfaceBox = surface.getBoundingClientRect()
            return surfaceBox.height >= minimum
                && Math.abs(surfaceBox.top - targetBox.top) <= 0.5
                && Math.abs(surfaceBox.right - targetBox.right) <= 0.5
                && Math.abs(surfaceBox.bottom - targetBox.bottom) <= 0.5
                && Math.abs(surfaceBox.left - targetBox.left) <= 0.5
        })""", minimum)


def quota_queue_options_share_one_row(page):
    selector = page.locator("[data-testid='quota-reset-queue-selector']")
    if selector.count() == 0:
        return True
    return selector.evaluate("""group => {
        const options = [...group.querySelectorAll('.el-radio-button')]
            .filter((element) => element.getClientRects().length > 0)
        if (options.length < 2) return false
        const boxes = options.map((element) => element.getBoundingClientRect())
        const widths = boxes.map((box) => box.width)
        const verticallyOverlap = Math.min(...boxes.map((box) => box.bottom))
            > Math.max(...boxes.map((box) => box.top))
        return verticallyOverlap
            && boxes.slice(1).every((box, index) => box.left > boxes[index].left + 0.5)
            && Math.max(...widths) - Math.min(...widths) <= 1
    }""")


def equal_track_card_row_issues(page):
    return page.evaluate("""() => {
        const visible = (element) => {
            const style = getComputedStyle(element)
            return element.getClientRects().length > 0
                && style.display !== 'none'
                && style.visibility !== 'hidden'
        }
        const bordered = (element) => {
            const style = getComputedStyle(element)
            return ['Top', 'Right', 'Bottom', 'Left']
                .some((side) => parseFloat(style[`border${side}Width`]) > 0)
        }
        const issues = []
        for (const group of document.querySelectorAll('main *')) {
            const groupStyle = getComputedStyle(group)
            if (groupStyle.display !== 'grid' || !visible(group)) continue
            const children = [...group.children].filter(visible)
            if (children.length < 2 || !children.every(bordered)) continue
            const trackWidths = groupStyle.gridTemplateColumns
                .split(' ')
                .map((value) => parseFloat(value))
                .filter(Number.isFinite)
            if (trackWidths.length < 2 || Math.max(...trackWidths) - Math.min(...trackWidths) > 1.5) continue

            const rows = new Map()
            for (const child of children) {
                const box = child.getBoundingClientRect()
                const rowKey = Math.round(box.top)
                rows.set(rowKey, [...(rows.get(rowKey) ?? []), box])
            }
            for (const boxes of rows.values()) {
                if (boxes.length < 2) continue
                const widths = boxes.map((box) => box.width)
                const heights = boxes.map((box) => box.height)
                if (Math.max(...widths) - Math.min(...widths) > 1.5
                    || Math.max(...heights) - Math.min(...heights) > 1.5) {
                    issues.push({
                        group: group.getAttribute('data-testid') || group.className,
                        widths,
                        heights,
                    })
                }
            }
        }
        return issues
    }""")


def usage_center_navigation_is_stable(page):
    tabs = page.locator("[data-testid='usage-center-tabs']")
    if tabs.count() == 0:
        return True
    return tabs.locator(".el-segmented__item-label > span").evaluate_all("""labels => {
        const text = labels.map((label) => label.textContent.trim()).join(',')
        return text === 'My Usage,Pool Overview,Department Management,Reset Requests'
            || text === '我的用量,号池概览,部门管理,重置申请'
    }
    """)


def protected_shell_state(page, width):
    menu = page.locator("header button:has-text('Menu')")
    sidebar = page.locator("aside").first
    if width < 768:
        return menu.is_visible() and not sidebar.is_visible()
    return sidebar.is_visible() and not menu.is_visible()


def open_quota_after_asset_rotation(page):
    # A tab that already loaded the action can lose access to the old build.
    def unavailable(route):
        route.fulfill(status=404, body="")

    page.route("**/assets/*.js*", unavailable)
    try:
        page.get_by_test_id("open-quota-reset-request").click()
        page.get_by_test_id("quota-reset-group-select").wait_for(state="visible")
    finally:
        page.unroute("**/assets/*.js*", unavailable)


def exercise_route_control(page, exercise):
    if exercise == "activity-v2":
        width = page.evaluate("window.innerWidth")
        cards = page.locator("[data-testid='activity-repository-cards']")
        table = page.locator("[data-testid='activity-repository-table']")
        analytics = page.locator("[data-testid='activity-v2-analytics']")
        approved_copy = all(text in analytics.inner_text() for text in (
            "Used for committed code", "Other Token", "Repository Top 5", "PR Top 5"
        ))
        one_layout = (
            table.count() == 1 and table.is_visible() and cards.count() == 0
            if width >= 1280
            else cards.count() == 1 and cards.is_visible() and table.count() == 0
        )
        no_operational_detail = all(text not in analytics.inner_text().lower() for text in (
            "request id", "pending request", "coverage gap"
        ))
        compact_guide = page.locator("[data-testid='reporting-compact-guide']")
        reporting_is_active = compact_guide.locator("[data-testid='reporting-active-state']").is_visible()
        no_commands = "ae-cli" not in compact_guide.inner_text()
        return approved_copy and one_layout and no_operational_detail and reporting_is_active and no_commands, (
            f"Unexpected Activity v2 layout/copy at {width}px"
        )
    if exercise == "activity-member":
        return page.locator("[data-testid^='reporting-']").count() == 0, (
            "Member Activity exposed personal reporting guidance"
        )
    if exercise == "usage-personal":
        pair = page.get_by_test_id("usage-token-credits")
        pair.wait_for(state="visible")
        expected = page.evaluate("'1.23B/' + (1234567.89).toLocaleString(undefined, { minimumFractionDigits: 2 })")
        if expected not in pair.text_content() or pair.evaluate("el => el.scrollWidth > el.clientWidth"):
            return False, "Personal Token/Credits are missing or overflow their card"
        reads = []
        def record_usage_read(request):
            path = urlparse(request.url).path
            if "/api/v1/user/usage/" in path:
                reads.append(path.rsplit("/", 1)[-1])
        page.on("request", record_usage_read)
        try:
            for status, endpoint in (("personal-stats-status", "recent-stats"), ("personal-trend-status", "dashboard")):
                with page.expect_response(lambda response: urlparse(response.url).path.endswith("/usage/" + endpoint)):
                    page.get_by_test_id(status).get_by_role("button").click()
            card = page.get_by_test_id("usage-stats-duration")
            scope = page.get_by_test_id("personal-stats-scope")
            for label, endpoint, expected in (("All time", "stats", "850ms"), ("Last 5 min", "recent-stats", "125ms")):
                with page.expect_response(lambda response: urlparse(response.url).path.endswith("/usage/" + endpoint)):
                    scope.get_by_text(label, exact=True).click()
                card.get_by_text(expected, exact=True).wait_for(state="visible")
            if reads != ["recent-stats", "dashboard", "stats", "recent-stats"]:
                return False, f"Unexpected personal refresh requests: {reads}"
        finally:
            page.remove_listener("request", record_usage_read)
        pool = page.locator("[data-testid='usage-pool-group-1']")
        width = page.evaluate("window.innerWidth")
        mobile = width < 768
        pool.click() if mobile else pool.hover()
        details = page.locator("[data-testid='usage-pool-details-group-1']")
        details.wait_for(state="visible")
        pool_details_visible = "not your personal Used / Quota" in details.inner_text()
        if CAPTURE_MATRIX and width in (390, 1440):
            screenshot(page, f"usage_pool_details_{width}")
        if not mobile:
            page.mouse.move(0, 0)
            details.wait_for(state="hidden")
        open_quota_after_asset_rotation(page)
        if mobile:
            details.wait_for(state="hidden")
        group_select = page.locator("[data-testid='quota-reset-group-select']")
        group_select.wait_for(state="visible")
        starts_empty = page.locator("[data-testid='quota-reset-current-usage']").count() == 0
        group_select.click()
        option = page.locator("[data-testid='quota-reset-group-option-group-alpha']")
        option.wait_for(state="visible")
        option.click()
        combobox = group_select.locator("[role='combobox']")
        selected = (
            combobox.get_attribute("aria-expanded") == "false"
            and page.locator("[data-testid='quota-reset-current-usage']").is_visible()
        )
        page.keyboard.press("Escape")
        return starts_empty and selected and pool_details_visible, (
            "Quota reset selection or OAuth pool details interaction failed"
        )
    if exercise == "team-views":
        page.locator("[data-testid='team-overview-organization-view']").click()
        organization = page.locator("[data-testid='team-overview-organization-tree']")
        organization.wait_for(state="visible")
        with page.expect_response(lambda response: urlparse(response.url).path.endswith("/team-usage/summary")):
            page.get_by_test_id("team-refresh-all").click()
        opened = organization.is_visible()
        page.locator("[data-testid='team-overview-ranking-view']").click()
        page.locator("[data-testid='team-overview-ranking-table']").wait_for(state="visible")
        return opened, "Team organization view did not open"
    if exercise == "quota-user":
        page.locator("[data-testid='quota-reset-row-1']").wait_for(state="visible")
        open_quota_after_asset_rotation(page)
        select = page.get_by_test_id("quota-reset-group-select")
        select.click()
        limited = page.get_by_test_id("quota-reset-group-option-group-alpha")
        comparison_visible = "$10.00 / $100.00" in limited.inner_text()
        limited.click()
        page.get_by_test_id("quota-reset-sufficient").wait_for(state="visible")
        remaining_visible = "$90.00" in page.get_by_test_id("quota-reset-current-usage").inner_text()
        select.click()
        page.get_by_test_id("quota-reset-group-option-group-beta").click()
        guide = page.get_by_test_id("quota-reset-owner-guide")
        guide.wait_for(state="visible")
        blocked = (
            "alice" in guide.inner_text()
            and "No reset credits available" in guide.inner_text()
            and guide.locator("a").count() == 0
            and page.get_by_test_id("quota-reset-submit").is_disabled()
            and page.get_by_test_id("quota-reset-sufficient").count() == 0
        )
        page.get_by_role("dialog").get_by_role("button", name="Cancel", exact=True).click()
        guide.wait_for(state="hidden")
        if not (comparison_visible and remaining_visible and blocked):
            return False, "Quota comparison or no-credit interception failed"
        approval_count_visible = page.locator("[data-testid='quota-reset-tab-approvals-count']").is_visible()
        page.locator("[data-testid='quota-reset-tab-approvals']").click()
        page.locator("[data-testid='quota-reset-row-2']").wait_for(state="visible")
        page.locator("[data-testid='quota-reset-approve-2']").click()
        dialog = page.locator("[data-testid='quota-reset-decision-dialog']")
        dialog.wait_for(state="visible")
        opened = (
            dialog.is_visible()
            and approval_count_visible
            and dialog.get_by_text("skips the remaining approvals").count() == 0
            and page.locator("[data-testid='quota-reset-tab-admin']").count() == 0
        )
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        return opened, "Approver decision dialog did not open or admin queue leaked to user"
    if exercise == "quota-admin":
        queue_counts_visible = (
            page.locator("[data-testid='quota-reset-tab-approvals-count']").is_visible()
            and page.locator("[data-testid='quota-reset-tab-admin-count']").is_visible()
        )
        page.locator("[data-testid='quota-reset-tab-admin']").click()
        page.locator("[data-testid='quota-reset-row-2']").wait_for(state="visible")
        page.locator("[data-testid='quota-reset-approve-2']").click()
        dialog = page.locator("[data-testid='quota-reset-decision-dialog']")
        dialog.wait_for(state="visible")
        opened = (
            dialog.is_visible()
            and queue_counts_visible
            and dialog.get_by_text("skips the remaining approvals").is_visible()
        )
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        return opened, "Administrator approval dialog, final approval notice or queue counts missing"
    if exercise == "repo-dialog":
        row = page.locator("[data-testid='repo-row']").first
        one_binding_state = row.get_by_text("Bound", exact=True).count() == 1
        page.locator("main button:has-text('Add Repo')").click()
        dialog = page.locator(".el-dialog").first
        dialog.wait_for(state="visible")
        opened = dialog.is_visible()
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        return opened and one_binding_state, "Repository row duplicated binding state or dialog did not open"
    if exercise == "settings-dialog":
        page.locator("main button:has-text('Add Service Endpoint')").click()
        dialog = page.locator("[data-testid='relay-provider-dialog']")
        dialog.wait_for(state="visible")
        opened = dialog.is_visible()
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        return opened, "Relay provider dialog did not open"
    if exercise == "offboarding-dialog":
        page.locator("[data-testid='disable-relay-user-7']").click()
        dialog = page.locator("[data-testid='offboarding-disable-dialog']")
        dialog.wait_for(state="visible")
        opened = dialog.is_visible()
        page.keyboard.press("Escape")
        dialog.wait_for(state="hidden")
        return opened, "Offboarding dialog did not open"
    if exercise == "admin-users-layout":
        width = page.evaluate("window.innerWidth")
        filters = page.locator("[data-testid='admin-users-filter-grid']")
        search_field = page.locator("[data-testid='admin-users-search-field']")
        column_count = filters.evaluate(
            "element => getComputedStyle(element).gridTemplateColumns.split(' ').filter(Boolean).length"
        )
        search_box = search_field.bounding_box()
        usable = bool(search_box) and (
            (column_count == 1 and search_box["width"] >= 240)
            if width < 1280
            else (column_count == 4 and search_box["width"] >= 200)
        )
        return usable, f"Unexpected Admin Users filter layout at {width}px"
    if exercise == "user-onboarding":
        width = page.evaluate("window.innerWidth")
        flow = page.locator("[data-testid='primary-onboarding-flow']")
        summary = page.locator("[data-testid='user-summary-column']")
        onboarding = page.locator("[data-testid='user-onboarding-column']")
        steps = flow.locator("[data-testid='onboarding-steps']")
        header = page.locator("[data-testid='onboarding-step-header']")
        header_copy = page.locator("[data-testid='onboarding-step-copy']")
        action = page.locator("[data-testid='primary-onboarding-action']")
        page.locator("[data-testid='onboarding-step-button-0']").click()
        page.locator("[data-testid='group-group-alpha']").wait_for(state="visible")
        provider = page.locator("[data-testid='provider-2']")
        primary_tag = page.locator("[data-testid='provider-primary-tag-2']")

        flow_box = flow.bounding_box()
        summary_box = summary.bounding_box()
        onboarding_box = onboarding.bounding_box()
        header_box = header.bounding_box()
        copy_box = header_copy.bounding_box()
        action_box = action.bounding_box()
        provider_box = provider.bounding_box()
        tag_box = primary_tag.bounding_box()
        if not all((flow_box, summary_box, onboarding_box, header_box, copy_box, action_box, provider_box, tag_box)):
            return False, "Onboarding layout element has no visible bounding box"

        step_direction_fits = steps.evaluate("""element =>
            getComputedStyle(element).gridTemplateColumns.split(' ').length === 3
        """)
        step_titles_fit = (
            flow.locator("[data-testid^='onboarding-step-button-']").evaluate_all("""elements => {
                const container = document.querySelector('[data-testid="onboarding-steps"]')
                if (!container) return false
                const containerBox = container.getBoundingClientRect()
                const boxes = elements.map((element) => element.getBoundingClientRect())
                return boxes.every((box) => (
                    box.left >= containerBox.left - 1 && box.right <= containerBox.right + 1
                )) && boxes.slice(1).every((box, index) => boxes[index].right <= box.left + 1)
            }""")
        )

        stacked = (
            abs(summary_box["x"] - onboarding_box["x"]) <= 1
            and summary_box["y"] > onboarding_box["y"]
            and action_box["y"] >= copy_box["y"] + copy_box["height"] - 1
            and abs(action_box["width"] - header_box["width"]) <= 1
        )
        split = (
            summary_box["x"] > onboarding_box["x"]
            and abs(summary_box["y"] - onboarding_box["y"]) <= 1
            and action_box["x"] > copy_box["x"]
            and action_box["width"] < header_box["width"]
        )
        tag_fits = (
            tag_box["x"] >= provider_box["x"]
            and tag_box["x"] + tag_box["width"] <= provider_box["x"] + provider_box["width"] + 1
        )
        selected_group = page.locator("[data-testid='group-group-alpha'][data-selected='true']")
        selected_indicator = selected_group.locator("input[type=radio]:checked")
        radio_selection = (
            selected_group.count() == 1
            and selected_indicator.count() == 1
        )
        action.click()
        page.locator("[data-testid='onboarding-step-button-2']:not([disabled])").wait_for(state="visible")
        page.locator("[data-testid='onboarding-step-button-2']").click()
        methods = page.locator("[data-testid='configuration-methods']")
        methods.wait_for(state="visible")
        page.wait_for_timeout(250)
        method_options = methods.locator(".el-radio[data-testid^='config-method-']")
        method_boxes = [method_options.nth(index).bounding_box() for index in range(method_options.count())]
        # Current onboarding offers manual and CC Switch methods; the former
        # automatic ae-cli method was retired.
        if len(method_boxes) != 2 or not all(method_boxes):
            return False, "Configuration method cards are not all visible"
        widths = [box["width"] for box in method_boxes]
        heights = [box["height"] for box in method_boxes]
        tops = [box["y"] for box in method_boxes]
        method_sizes_match = max(widths) - min(widths) <= 1
        if width >= 1024:
            method_sizes_match = (
                method_sizes_match
                and max(heights) - min(heights) <= 1
                and max(tops) - min(tops) <= 1
            )
        cc_switch_method = methods.locator("[data-testid='config-method-ccswitch']")
        recommended = methods.locator("[data-testid='config-method-recommended']")
        cc_switch_box = cc_switch_method.bounding_box()
        recommended_box = recommended.bounding_box()
        cc_switch_recommended = (
            "is-checked" in (cc_switch_method.get_attribute("class") or "")
            and recommended.is_visible()
            and cc_switch_box is not None
            and recommended_box is not None
            and recommended_box["x"] >= cc_switch_box["x"]
            and recommended_box["x"] + recommended_box["width"] <= cc_switch_box["x"] + cc_switch_box["width"] + 1
        )
        reporting = page.locator("[data-testid='reporting-full-guide']")
        normal_commands = reporting.locator("[data-testid='reporting-normal-commands']")
        advanced = reporting.locator("[data-testid='reporting-advanced']")
        advanced_header = advanced.locator(".el-collapse-item__header")
        advanced_content = reporting.locator("[data-testid='reporting-advanced-content']")
        commands_are_current = (
            reporting.is_visible()
            and "ae-cli login" in normal_commands.inner_text()
            and "ae-cli discover" in normal_commands.inner_text()
            and "ae-cli attribution enable" not in reporting.inner_text()
            and not advanced_content.is_visible()
        )
        advanced_header.focus()
        advanced_header.press("Enter")
        advanced_content.wait_for(state="visible")
        advanced_box = advanced.bounding_box()
        title_box = reporting.locator("[data-testid='reporting-advanced-title']").bounding_box()
        content_box = advanced_content.bounding_box()
        advanced_is_usable = (
            advanced_header.evaluate("element => document.activeElement === element")
            and advanced_box is not None
            and title_box is not None
            and content_box is not None
            and title_box["x"] >= advanced_box["x"]
            and content_box["x"] >= advanced_box["x"]
            and advanced.evaluate("element => parseFloat(getComputedStyle(element).borderLeftWidth) > 0")
        )
        usable = (
            (stacked if width < 1280 else split)
            and step_direction_fits
            and step_titles_fit
            and tag_fits
            and radio_selection
            and method_sizes_match
            and cc_switch_recommended
            and commands_are_current
            and advanced_is_usable
        )
        return usable, f"Unexpected onboarding layout at {width}px"
    return True, ""


def visit_matrix_case(page, role, case, viewport):
    global unmocked_matrix_requests
    viewport_name, width, height = viewport
    page.set_viewport_size({"width": width, "height": height})
    page_errors = []
    on_page_error = lambda error: page_errors.append(str(error))
    page.on("pageerror", on_page_error)
    path = case["path"]
    label = f"{role} {path.split('?')[0]} @ {width}"
    try:
        unmocked_matrix_requests.clear()
        page.goto(f"{BASE}{path}")
        page.wait_for_load_state("networkidle")
        selector = expected_selector(case, width)
        critical = page.locator(selector).first
        critical.wait_for(state="visible", timeout=5000)
        states = [page.locator(state_selector).first for state_selector in expected_state_selectors(case, width)]
        for state in states:
            state.wait_for(state="visible", timeout=5000)
        states_visible = all(state.is_visible() for state in states)
        content_fits = content_fits_containers(page, expected_fit_selectors(case, width))
        exercised, exercise_detail = exercise_route_control(page, case.get("exercise"))
        card_row_issues = equal_track_card_row_issues(page)
        overflow = overflow_state(page)
        expected_path = case.get("expected_path", path.split("?")[0])
        actual_path = urlparse(page.url).path
        checks = {
            "path": actual_path == expected_path,
            "critical": critical.is_visible(),
            "states": states_visible,
            "content_fit": content_fits,
            "shell": protected_shell_state(page, width),
            "touch_targets": width >= 768 or controls_meet_touch_height(
                page,
                ("header button:has-text('Menu')", "header button"),
            ),
            "radio_surfaces": width >= 768 or radio_surfaces_match_touch_targets(page),
            "quota_queue_layout": quota_queue_options_share_one_row(page),
            "usage_center_navigation": usage_center_navigation_is_stable(page),
            "equal_card_rows": not card_row_issues,
            "overflow": (
                overflow["documentWidth"] <= overflow["viewport"]
                and overflow["bodyWidth"] <= overflow["viewport"]
                and overflow["mainContentWidth"] <= overflow["mainWidth"]
            ),
            "interaction": exercised,
            "page_errors": not page_errors,
            "mocked_api": not unmocked_matrix_requests,
        }
        report(
            label,
            all(checks.values()),
            json.dumps({
                "viewport": viewport_name,
                "checks": checks,
                "overflow": overflow,
                "exercise": exercise_detail,
                "card_row_issues": card_row_issues,
                "errors": page_errors,
                "unmocked_requests": sorted(unmocked_matrix_requests),
                "url": page.url,
            }),
        )
    except Exception as error:
        report(label, False, str(error))
        screenshot(page, f"matrix_{role}_{viewport_name}_{path.split('?')[0].strip('/').replace('/', '_') or 'root'}")
    finally:
        if CAPTURE_MATRIX:
            screenshot(page, f"matrix_{role}_{viewport_name}_{path.split('?')[0].strip('/').replace('/', '_') or 'root'}")
        page.remove_listener("pageerror", on_page_error)


def test_route_role_viewport_matrix(page):
    print("\n🧪 Active Routes — Role and Viewport Matrix")

    do_dev_login(page, role="user")
    for viewport in VIEWPORTS:
        for case in USER_ROUTE_CASES:
            visit_matrix_case(page, "user", case, viewport)

    page.evaluate("localStorage.clear()")
    do_dev_login(page, role="admin")
    for viewport in VIEWPORTS:
        for case in ADMIN_ROUTE_CASES:
            visit_matrix_case(page, "admin", case, viewport)

    mock_auth_endpoints(page, role="user")
    for viewport_name, width, height in VIEWPORTS:
        page.set_viewport_size({"width": width, "height": height})
        for case in PUBLIC_ROUTE_CASES:
            if case["authenticated"]:
                page.evaluate("""() => {
                    localStorage.setItem('token', 'user-token')
                    localStorage.setItem('refresh_token', 'user-refresh')
                }""")
            else:
                page.evaluate("localStorage.clear()")

            page_errors = []
            on_page_error = lambda error: page_errors.append(str(error))
            page.on("pageerror", on_page_error)
            path = case["path"]
            label = f"public {path.split('?')[0]} @ {width}"
            try:
                page.goto(f"{BASE}{path}")
                page.wait_for_load_state("networkidle")
                critical = page.locator(case["selector"]).first
                critical.wait_for(state="visible", timeout=5000)
                overflow = overflow_state(page)
                expected_path = case.get("expected_path", path.split("?")[0])
                checks = {
                    "path": urlparse(page.url).path == expected_path,
                    "critical": critical.is_visible(),
                    "auth_shell": page.locator("[data-testid='auth-language-toggle']").is_visible(),
                    "touch_targets": width >= 768 or controls_meet_touch_height(
                        page,
                        ("[data-testid='auth-language-toggle']", case["selector"]),
                    ),
                    "overflow": overflow["documentWidth"] <= overflow["viewport"],
                    "page_errors": not page_errors,
                }
                report(
                    label,
                    all(checks.values()),
                    json.dumps({"viewport": viewport_name, "checks": checks, "overflow": overflow, "url": page.url}),
                )
            except Exception as error:
                report(label, False, str(error))
                screenshot(page, f"matrix_public_{viewport_name}_{path.split('?')[0].strip('/').replace('/', '_')}")
            finally:
                if CAPTURE_MATRIX:
                    screenshot(page, f"matrix_public_{viewport_name}_{path.split('?')[0].strip('/').replace('/', '_')}")
                page.remove_listener("pageerror", on_page_error)

    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("localStorage.clear()")
    clear_auth_routes(page)


def test_dev_login_settings(page):
    """Test: Dev login (admin) can see SCM Providers and LLM config on Settings page."""
    print("\n🧪 Dev Login (admin) — Settings Page")

    do_dev_login(page)
    screenshot(page, "01_dev_login_dashboard")

    # Verify admin role in sidebar
    page.goto(BASE)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)
    sidebar_text = page.locator("aside").inner_text()
    report("Dev login user role is admin",
           "admin" in sidebar_text,
           f"Sidebar text: {repr(sidebar_text[:200])}")

    # Settings link should be visible for admin
    settings_link = page.locator("aside a[href='/settings']")
    report("Settings link visible in sidebar for admin",
           settings_link.is_visible())

    # Navigate to settings
    page.goto(f"{BASE}/settings")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)
    screenshot(page, "02_dev_login_settings")

    # Should stay on /settings (not redirected)
    report("Admin stays on /settings",
           "/settings" in page.url,
           f"URL: {page.url}")

    report("Admin Console heading visible",
           page.locator("h1:has-text('Admin Console')").is_visible())
    report("AI Services tab visible",
           page.locator("[data-testid='settings-tab-ai-services']").is_visible())
    report("Code Platforms tab visible",
           page.locator("[data-testid='settings-tab-code-platforms']").is_visible())

    page.locator("[data-testid='settings-tab-code-platforms']").click()
    code_platforms_heading = page.locator("h2:has-text('Code Platforms')")
    add_platform_button = page.locator("button:has-text('Add Platform')")
    code_platforms_heading.wait_for(state="visible")
    add_platform_button.wait_for(state="visible")
    report("Code Platforms section visible",
           code_platforms_heading.is_visible())
    report("Add Platform button visible",
           add_platform_button.is_visible())

    page.locator("[data-testid='settings-tab-deployment-runtime']").click()
    page.locator("h2:has-text('Deployment & Runtime')").wait_for(state="visible")
    report("Deployment & Runtime section visible",
           page.locator("h2:has-text('Deployment & Runtime')").is_visible())
    report("Current version visible",
           page.locator("text=v0.0.0-test").first.is_visible())
    report("Check Updates button visible",
           page.locator("button:has-text('Check Updates')").is_visible())
    report("Restart Service button removed",
           page.locator("button:has-text('Restart Service')").count() == 0,
           "Restart Service button is still visible")

    do_logout(page)


def test_user_role_settings_blocked(page):
    """
    Test: User role cannot access Settings page.
    - Settings link hidden in sidebar
    - /settings route redirects to /
    """
    print("\n🧪 User Role — Settings Page Blocked")

    do_dev_login(page, role="user")

    # Refresh to pick up the mocked /me response
    page.goto(BASE)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)
    screenshot(page, "03_user_role_dashboard")

    # Verify sidebar shows "user" role
    sidebar_text = page.locator("aside").inner_text()
    report("User role shown in sidebar",
           "user" in sidebar_text,
           f"Sidebar text: {repr(sidebar_text[:200])}")

    # Settings link should be HIDDEN for user role
    settings_link = page.locator("aside a[href='/settings']")
    report("Settings link hidden in sidebar for user role",
           settings_link.count() == 0 or not settings_link.is_visible(),
           "Settings link is still visible")

    # Navigate to /settings directly — should redirect to /
    page.goto(f"{BASE}/settings")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)
    screenshot(page, "04_user_role_settings_redirect")

    report("User role redirected away from /settings",
           "/settings" not in page.url,
           f"URL: {page.url}")

    # Clean up
    do_logout(page)


def test_user_role_admin_users_blocked(page):
    """Test: User role cannot access /admin/users either."""
    print("\n🧪 User Role — /admin/users Blocked")

    do_dev_login(page, role="user")
    page.goto(BASE)
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(500)

    # Navigate to /admin/users — should redirect
    page.goto(f"{BASE}/admin/users")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)

    report("User role redirected away from /admin/users",
           "/admin/users" not in page.url,
           f"URL: {page.url}")

    do_logout(page)


def test_user_role_repositories_blocked(page):
    """Repository operations are administrator-only."""
    print("\n🧪 User Role — Repository Operations Blocked")
    do_dev_login(page, role="user")
    for path in ("/repos", "/repos/9"):
        page.goto(f"{BASE}{path}")
        page.wait_for_load_state("networkidle")
        report(f"User role redirected away from {path}",
               urlparse(page.url).path not in ("/repos", "/repos/9"),
               f"URL: {page.url}")
    report("User role has no Repository navigation",
           page.locator("aside a[href='/repos']").count() == 0)
    do_logout(page)


def test_activity_route_layout_and_responsive_style(page):
    """Protected Activity returns after login and renders inside the shared shell."""
    print("\n🧪 Activity — Route, Layout, and Responsive Style")

    mock_auth_endpoints(page, role="admin")
    page.goto(f"{BASE}/login")
    page.evaluate("localStorage.clear()")

    page_errors = []
    on_page_error = lambda error: page_errors.append(str(error))
    page.on("pageerror", on_page_error)

    page.goto(f"{BASE}/activity")
    page.wait_for_load_state("networkidle")
    report("Protected Activity preserves the requested redirect",
           page.url == f"{BASE}/login?redirect=/activity",
           f"URL: {page.url}")

    page.locator("button:has-text('Dev Login')").click()
    page.wait_for_timeout(600)
    report("Dev login returns to /activity",
           urlparse(page.url).path == "/activity",
           f"URL: {page.url}")

    if urlparse(page.url).path != "/activity":
        page.goto(f"{BASE}/activity")
    page.wait_for_timeout(800)

    sidebar = page.locator("aside")
    activity_link = page.locator("aside a[href='/activity']")
    report("Activity uses the shared desktop app shell",
           sidebar.count() == 1 and sidebar.is_visible(),
           f"aside count: {sidebar.count()}")
    report("Activity navigation is active",
           activity_link.count() == 1 and "bg-gray-800" in (activity_link.get_attribute("class") or ""),
           f"class: {activity_link.get_attribute('class') if activity_link.count() else None}")
    analytics = page.locator("[data-testid='activity-v2-analytics']")
    report("Activity renders the approved v2 analytics",
           analytics.count() == 1
           and "Used for committed code" in analytics.inner_text()
           and "Other Token" in analytics.inner_text()
           and "Repository Top 5" in analytics.inner_text()
           and "PR Top 5" in analytics.inner_text())
    report("Activity omits Request and operational details",
           "Request ID" not in analytics.inner_text()
           and "pending" not in analytics.inner_text().lower()
           and "coverage gap" not in analytics.inner_text().lower())
    report("Activity data does not crash the page",
           not page_errors,
           repr(page_errors))
    report("Activity page has no desktop horizontal overflow",
           page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    screenshot(page, "05_activity_desktop")

    page.goto(
        f"{BASE}/attribution"
        "?from=2026-08-01"
        "&to=2026-08-08"
        "&unsafe=discard-me"
    )
    page.wait_for_url("**/activity?*")
    legacy_url = urlparse(page.url)
    legacy_query = parse_qs(legacy_url.query)
    report("Legacy attribution route redirects to Activity with safe range state",
           legacy_url.path == "/activity"
           and legacy_query == {
               "from": ["2026-08-01"],
               "to": ["2026-08-08"],
           },
           f"URL: {page.url}")

    page.set_viewport_size({"width": 390, "height": 844})
    page.reload()
    page.wait_for_timeout(800)
    report("Activity uses the shared mobile header",
           page.locator("header button:has-text('Menu')").is_visible())
    report("Activity page has no mobile horizontal overflow",
           page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
    screenshot(page, "06_activity_mobile")

    page.remove_listener("pageerror", on_page_error)
    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("localStorage.clear()")
    clear_auth_routes(page)


def test_deepseek_group_tool_configuration(page):
    """DeepSeek groups follow the OpenAI path for probes and tool configuration."""
    print("\n🧪 DeepSeek Group — Connection Test and Tool Configuration")

    page.set_viewport_size({"width": 1440, "height": 900})
    do_dev_login(page, role="user")

    # Reuse the shared provider and group identifiers so the credential and
    # model mocks keep applying; only the platform differs.
    page.route("**/api/v1/user/providers", lambda route: route.fulfill(
        status=200,
        content_type="application/json",
        body=json.dumps({
            "code": 0,
            "data": {
                "providers": [{
                    "id": 2,
                    "name": "example",
                    "display_name": "Example AI",
                    "base_url": "https://api.example.com",
                    "default_model": "deepseek-chat",
                    "is_primary": True,
                    "groups": [{
                        "group_id": "group-alpha",
                        "group_name": "Group Alpha",
                        "platform": "deepseek",
                        "supported_protocols": ["responses", "chat_completions"],
                        "recommended_protocol": "responses",
                        "credential": {"state": "missing"},
                    }],
                }],
                "message": "",
            },
        }),
    ))

    page.goto(f"{BASE}/user")
    page.wait_for_load_state("networkidle")

    page.locator("[data-testid='onboarding-step-button-0']").click()
    page.locator("[data-testid='group-group-alpha']").wait_for(state="visible")
    page.locator("[data-testid='primary-onboarding-action']").click()
    page.locator("[data-testid='onboarding-step-button-2']:not([disabled])").wait_for(state="visible")

    page.locator("[data-testid='onboarding-step-button-1']").click()
    page.wait_for_timeout(250)
    protocol = page.locator("[data-testid='user-provider-test-protocol']")
    protocol_text = protocol.inner_text() if protocol.count() == 1 else ""
    report("DeepSeek group exposes the Responses connection-test protocol",
           "Responses" in protocol_text,
           f"Protocol selection: {protocol_text}")

    page.locator("[data-testid='onboarding-step-button-2']").click()
    methods = page.locator("[data-testid='configuration-methods']")
    methods.wait_for(state="visible")
    page.wait_for_timeout(250)

    cc_switch_method = methods.locator("[data-testid='config-method-ccswitch']")
    cc_switch_visible = cc_switch_method.count() == 1 and cc_switch_method.is_visible()
    report("DeepSeek group offers the CC Switch configuration method", cc_switch_visible)
    if cc_switch_visible:
        report("CC Switch is the recommended method for a DeepSeek group",
               "is-checked" in (cc_switch_method.get_attribute("class") or ""),
               f"Class: {cc_switch_method.get_attribute('class')}")

        import_codex = page.locator("[data-testid='ccswitch-import-codex']")
        report("Key-bearing link is absent before review", page.locator('a[href^="ccswitch:"]').count() == 0)
        import_codex.click()
        review = page.locator("[data-testid='confirm-client-import']")
        review.wait_for(state="visible")
        href = review.get_attribute("href") or ""
        report("DeepSeek group imports to Codex after review",
               href.startswith("ccswitch://v1/import?") and "app=codex" in href)
        page.locator("[data-testid='cancel-setup-action']").click()
        review.wait_for(state="hidden")
        report("Dismissal removes the import link", page.locator('a[href^="ccswitch:"]').count() == 0)

    page.locator("[data-testid='config-method-manual']").click()
    page.wait_for_timeout(250)
    manual_text = methods.inner_text()
    report("DeepSeek group shows the Codex manual snippets",
           "~/.codex/config.toml" in manual_text and "~/.codex/auth.json" in manual_text,
           manual_text[:400])

    screenshot(page, "deepseek_group_tool_configuration")

    # Count writes on this page only. Never retain credentials or touch the OS clipboard.
    page.evaluate("""() => {
        window.copyCount = 0
        Object.defineProperty(navigator, 'clipboard', {
            configurable: true, value: { writeText: async () => { window.copyCount++ } }
        })
    }""")
    page.get_by_test_id("manual-config-copy-codex-config").click()
    auth = page.get_by_test_id("manual-config-copy-codex-auth")
    auth.click()
    page.get_by_test_id("cancel-setup-action").click()
    page.wait_for_function("document.activeElement?.dataset.testid === 'manual-config-copy-codex-auth'")
    report("Cancel returns focus to auth.json without copying the key", page.evaluate("window.copyCount") == 1)
    auth.click()
    page.get_by_test_id("confirm-manual-config-copy").click()
    page.wait_for_function("document.activeElement?.dataset.testid === 'manual-config-copy-codex-auth'")
    report("Confirmed copy returns focus to auth.json and writes once", page.evaluate("window.copyCount") == 2)
    page.get_by_test_id("config-method-manual").locator("input").press("ArrowRight")
    page.get_by_test_id("ccswitch-download").wait_for(state="visible")
    report("Arrow keys change the visible setup method", cc_switch_method.locator("input").is_checked())
    clear_auth_routes(page)


def test_mobile_navigation_drawer(page):
    """The mobile shell uses one compact navigation surface at narrow widths."""
    print("\n🧪 App Shell — Mobile Navigation Drawer")

    do_dev_login(page, role="user")
    for label, width, height in (viewport for viewport in VIEWPORTS if viewport[1] < 768):
        page.set_viewport_size({"width": width, "height": height})
        page.goto(f"{BASE}/usage")
        page.wait_for_load_state("networkidle")
        page.locator("header button[aria-controls='mobile-navigation']").click()

        drawer = page.locator("[role='dialog']")
        drawer.wait_for(state="visible", timeout=5000)
        page.wait_for_timeout(400)
        state = page.evaluate("""() => {
            const drawer = document.querySelector('[role="dialog"]')
            const surface = document.querySelector('#mobile-navigation aside')
            const navigation = surface?.querySelector('nav')
            const footer = surface?.lastElementChild
            const selected = surface?.querySelector('a[href="/usage"]')
            const rows = [...(surface?.querySelectorAll('nav a') ?? [])]
            const navBox = navigation?.getBoundingClientRect()
            const footerBox = footer?.getBoundingClientRect()
            const drawerBox = drawer?.getBoundingClientRect()
            return {
                drawerHeaders: drawer?.querySelectorAll(':scope > header').length ?? -1,
                duplicateTitle: surface?.textContent?.includes('AI Efficiency') ?? true,
                closeAction: drawer?.querySelector(':scope > header button') != null,
                surfaceBackground: surface ? getComputedStyle(surface).backgroundColor : '',
                selectedBackground: selected ? getComputedStyle(selected).backgroundColor : '',
                selectedColor: selected ? getComputedStyle(selected).color : '',
                rowHeights: rows.map((row) => row.getBoundingClientRect().height),
                footerGap: navBox && footerBox ? footerBox.top - navBox.bottom : null,
                drawerLeft: drawerBox?.left ?? null,
                drawerWidth: drawerBox?.width ?? null,
                viewportWidth: window.innerWidth,
                documentWidth: document.documentElement.scrollWidth,
                surfaceWidth: surface?.scrollWidth ?? null,
                surfaceClientWidth: surface?.clientWidth ?? null,
            }
        }""")
        checks = {
            "single_header": state["drawerHeaders"] == 1,
            "no_desktop_brand": not state["duplicateTitle"],
            "close_action": state["closeAction"],
            "light_surface": state["surfaceBackground"] == "rgb(255, 255, 255)",
            "selected_state": (
                state["selectedBackground"] == "rgb(239, 246, 255)"
                and state["selectedColor"] == "rgb(29, 78, 216)"
            ),
            "touch_targets": state["rowHeights"] and min(state["rowHeights"]) >= 44,
            "compact_flow": state["footerGap"] is not None and abs(state["footerGap"]) <= 1,
            "fully_open": state["drawerLeft"] is not None and abs(state["drawerLeft"]) <= 1,
            "no_overflow": (
                state["documentWidth"] <= state["viewportWidth"]
                and state["drawerWidth"] <= state["viewportWidth"]
                and state["surfaceWidth"] <= state["surfaceClientWidth"]
            ),
        }
        screenshot(page, f"mobile_navigation_drawer_{width}")
        report(
            f"Mobile navigation drawer @ {width}",
            all(checks.values()),
            json.dumps({"viewport": label, "checks": checks, "state": state}),
        )
        drawer.locator(":scope > header button").click()
        drawer.wait_for(state="hidden", timeout=5000)

    page.set_viewport_size({"width": 1440, "height": 900})
    page.evaluate("localStorage.clear()")
    clear_auth_routes(page)


def run_all():
    global passed, failed

    os.makedirs(SCREENSHOT_DIR, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        tests = [
            ("Active Route Role/Viewport Matrix", lambda: test_route_role_viewport_matrix(page)),
            ("Admin (Dev Login) Settings", lambda: test_dev_login_settings(page)),
            ("User Role Settings Blocked", lambda: test_user_role_settings_blocked(page)),
            ("User Role /admin/users Blocked", lambda: test_user_role_admin_users_blocked(page)),
            ("User Role Repositories Blocked", lambda: test_user_role_repositories_blocked(page)),
            ("Activity Route and Layout", lambda: test_activity_route_layout_and_responsive_style(page)),
            ("DeepSeek Group Tool Configuration", lambda: test_deepseek_group_tool_configuration(page)),
            ("Mobile Navigation Drawer", lambda: test_mobile_navigation_drawer(page)),
        ]

        for name, fn in tests:
            try:
                fn()
            except Exception as e:
                failed += 1
                errors.append((name, str(e)))
                print(f"  ❌ EXCEPTION in {name}: {e}")
                import traceback
                traceback.print_exc()
                screenshot(page, f"error_{name.replace(' ', '_')}")

        browser.close()

    total = passed + failed
    print(f"\n{'='*60}")
    print(f"Results: {passed}/{total} passed, {failed} failed")
    print(f"Screenshots: {SCREENSHOT_DIR}/")
    if errors:
        print(f"\nFailed:")
        for name, detail in errors:
            print(f"  - {name}: {detail}")
    print(f"{'='*60}")

    return failed == 0


if __name__ == "__main__":
    ok = run_all()
    sys.exit(0 if ok else 1)
