package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

// DirectoryOffboardingWhitelist records an explicit administrator decision that
// an absent-from-directory user must not be treated as an offboarding
// candidate. A whitelist entry only filters candidate selection; it never
// grants or revokes Relay access.
type DirectoryOffboardingWhitelist struct {
	ent.Schema
}

func (DirectoryOffboardingWhitelist) Fields() []ent.Field {
	return []ent.Field{
		field.Int("user_id"),
		field.Int("relay_user_id"),
		field.String("reason").
			NotEmpty(),
		field.Int("added_by_user_id"),
		field.Time("created_at").Default(timeNow),
		field.Time("updated_at").Default(timeNow).UpdateDefault(timeNow),
	}
}

func (DirectoryOffboardingWhitelist) Indexes() []ent.Index {
	return []ent.Index{
		index.Fields("user_id").Unique(),
		index.Fields("relay_user_id"),
	}
}
