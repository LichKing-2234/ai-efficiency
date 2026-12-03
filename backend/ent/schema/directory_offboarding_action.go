package schema

import (
	"entgo.io/ent"
	"entgo.io/ent/schema/field"
	"entgo.io/ent/schema/index"
)

type DirectoryOffboardingAction struct {
	ent.Schema
}

func (DirectoryOffboardingAction) Fields() []ent.Field {
	return []ent.Field{
		field.Int("source_id"),
		field.Int("user_id"),
		field.Int("relay_user_id"),
		field.Int("directory_run_id"),
		field.Enum("action").
			Values("disable_relay_user"),
		field.Enum("status").
			Values("running", "succeeded", "failed", "partial_failed", "superseded").
			Default("running"),
		// trigger records how the disable was initiated: a manual administrator
		// action or the automatic directory-absence sweep. Restore keeps the row
		// and only changes status, so the trigger stays auditable.
		field.Enum("trigger").
			Values("manual", "automatic").
			Default("manual"),
		field.String("reason"),
		field.String("error_message").Optional().Nillable(),
		// upstream_restored_at records a confirmed upstream re-enable so a retried
		// restore never enables the Relay user twice.
		field.Time("upstream_restored_at").Optional().Nillable(),
		field.Time("restored_at").Optional().Nillable(),
		field.Int("restored_by_user_id").Optional().Nillable(),
		field.String("restore_error_message").Optional().Nillable(),
		field.Int("performed_by_user_id"),
		field.Time("created_at").Default(timeNow),
		field.Time("updated_at").Default(timeNow).UpdateDefault(timeNow),
	}
}

func (DirectoryOffboardingAction) Indexes() []ent.Index {
	return []ent.Index{
		index.Fields("source_id", "user_id", "action").Unique(),
		index.Fields("source_id", "status"),
		index.Fields("action", "status", "user_id"),
		index.Fields("user_id"),
	}
}
