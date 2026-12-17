package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/edge"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

type AutoWonderTaskGrant struct {
	ent.Schema
}

func (AutoWonderTaskGrant) Fields() []ent.Field {
	return []ent.Field{
		field.String("public_id").MaxLen(36).NotEmpty().Unique().Immutable(),
		field.String("integration_id").MaxLen(80).NotEmpty().Immutable(),
		field.String("root_dispatch").MaxLen(19).NotEmpty().Immutable(),
		field.Int("user_id").Positive().Immutable(),
		field.String("oidc_issuer").MaxLen(512).NotEmpty().Immutable(),
		field.String("oidc_subject").MaxLen(255).NotEmpty().Sensitive().Immutable(),
		field.Time("token_valid_after").Optional().Nillable().Immutable(),
		field.Time("user_updated_at").Immutable(),
		field.Int("provider_id").Positive().Immutable(),
		field.Int64("provider_version").Positive().Immutable(),
		field.String("provider_origin").MaxLen(255).NotEmpty().Immutable(),
		field.Int64("relay_user_id").Positive().Immutable(),
		field.Int64("group_id").Positive().Immutable(),
		field.Int64("key_id").Positive().Immutable(),
		field.Enum("billing_bucket").Values("wallet", "subscription").Immutable(),
		field.Int64("subscription_id").NonNegative().Immutable(),
		field.String("platform").MaxLen(80).NotEmpty().Immutable(),
		field.String("protocol").MaxLen(80).NotEmpty().Immutable(),
		field.String("model").MaxLen(255).NotEmpty().Immutable(),
		field.Int64("budget_micros").Positive().Immutable(),
		field.Int64("operation_maximum_micros").Positive().Immutable(),
		field.Int64("reserved_micros").NonNegative().Default(0),
		field.Time("expires_at").Immutable(),
		field.Time("revoked_at").Optional().Nillable(),
		field.Time("approved_at").Immutable(),
	}
}

func (AutoWonderTaskGrant) Edges() []ent.Edge {
	return []ent.Edge{
		edge.To("operations", AutoWonderTaskOperation.Type),
	}
}

func (AutoWonderTaskGrant) Indexes() []ent.Index {
	return []ent.Index{
		index.Fields("integration_id", "root_dispatch").Unique(),
	}
}
