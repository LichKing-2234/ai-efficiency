package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/dialect/entsql"
	"entgo.io/ent/schema/edge"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

type AgoraConnectorGrant struct {
	ent.Schema
}

func (AgoraConnectorGrant) Fields() []ent.Field {
	return []ent.Field{
		field.Int("user_id").Positive().Unique().Immutable(),
		field.String("subject").NotEmpty().Unique().Immutable(),
		field.String("employee_email").NotEmpty(),
		field.String("token_digest").Optional().Nillable().Unique().Sensitive(),
		field.Time("expires_at"),
		field.Time("revoked_at").Optional().Nillable(),
	}
}

func (AgoraConnectorGrant) Edges() []ent.Edge {
	return []ent.Edge{
		edge.To("user", User.Type).Field("user_id").Unique().Required().Immutable().
			Annotations(entsql.OnDelete(entsql.Cascade)),
	}
}

func (AgoraConnectorGrant) Indexes() []ent.Index {
	return []ent.Index{index.Fields("user_id").Unique()}
}
