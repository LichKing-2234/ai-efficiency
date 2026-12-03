package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/edge"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

// User holds the schema definition for the User entity.
type User struct {
	ent.Schema
}

// Fields of the User.
func (User) Fields() []ent.Field {
	return []ent.Field{
		field.String("username").
			Unique().
			NotEmpty(),
		field.String("email").
			Unique().
			NotEmpty(),
		field.Enum("auth_source").
			Values("sub2api_sso", "relay_sso", "ldap", "oidc"),
		field.String("oidc_issuer").
			Optional().
			Nillable(),
		field.String("oidc_subject").
			Optional().
			Nillable(),
		field.Int("relay_user_id").
			Optional().
			Nillable(),
		field.String("relay_auth_password").
			Optional().
			Nillable().
			Sensitive(),
		field.String("ldap_dn").
			Optional().
			Nillable(),
		field.Enum("role").
			Values("admin", "user").
			Default("user"),
		// login_policy 约束账号可用的登录入口。
		// default: 沿用既有行为（LDAP 优先，SSO 兜底）。
		// sso_only: 只允许 Relay SSO 登录；LDAP 凭据在认证前即被拒绝。
		field.Enum("login_policy").
			Values("default", "sso_only").
			Default("default"),
		field.Time("token_valid_after").
			Optional().
			Nillable(),
		field.Time("relay_disabled_at").
			Optional().
			Nillable(),
		// directory_absent_since is the first time the user was observed missing
		// from the current full-company directory snapshot. It is cleared on
		// restore and by a return to the directory so the absence clock restarts.
		field.Time("directory_absent_since").
			Optional().
			Nillable(),
		field.Time("created_at").
			Immutable().
			Default(timeNow),
		field.Time("updated_at").
			Default(timeNow).
			UpdateDefault(timeNow),
	}
}

// Edges of the User.
func (User) Edges() []ent.Edge {
	return []ent.Edge{
		edge.To("commit_checkpoints", CommitCheckpoint.Type),
		edge.To("commit_rewrites", CommitRewrite.Type),
		edge.To("tool_usage_events", ToolUsageEvent.Type),
		edge.To("reporting_installations", ReportingInstallation.Type),
	}
}

// Indexes of the User.
func (User) Indexes() []ent.Index {
	return []ent.Index{
		index.Fields("relay_user_id"),
		index.Fields("oidc_issuer", "oidc_subject").Unique(),
	}
}
