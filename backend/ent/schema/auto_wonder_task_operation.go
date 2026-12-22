package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/edge"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

type AutoWonderTaskOperation struct {
	ent.Schema
}

func (AutoWonderTaskOperation) Fields() []ent.Field {
	return []ent.Field{
		field.Int("grant_id").Positive().Immutable(),
		field.String("operation_key").MaxLen(36).NotEmpty().Immutable(),
		field.String("relay_operation_id").MaxLen(36).NotEmpty().Unique().Immutable(),
		field.String("request_sha256").MaxLen(64).NotEmpty().Sensitive().Immutable(),
		field.Int64("reserved_micros").Positive().Immutable(),
		field.Time("admitted_at").Immutable(),
		field.String("first_relay_request_id").MaxLen(36).Optional().Nillable(),
	}
}

func (AutoWonderTaskOperation) Edges() []ent.Edge {
	return []ent.Edge{
		edge.From("grant", AutoWonderTaskGrant.Type).Ref("operations").Field("grant_id").Unique().Required().Immutable(),
	}
}

func (AutoWonderTaskOperation) Indexes() []ent.Index {
	return []ent.Index{
		index.Fields("grant_id", "operation_key").Unique(),
	}
}
