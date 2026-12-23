package relayplanning

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/ai-efficiency/backend/internal/relay"
)

var ErrRepresentativeAccountWriterUnavailable = errors.New("Relay direct account writes are unavailable for this group")

func (s *Service) WithRepresentativeAccountWriters(writers *relay.ScopedAccountWriters) *Service {
	s.representativeAccountWriters = writers
	return s
}

func (s *Service) representativeAccountWriter(req RepresentativeAccountPoolRequest, facts *representativePoolFacts) *relay.ScopedAccountWriter {
	writer := s.representativeAccountWriters.ForGroup(req.ProviderID, facts.mappings.providerOrigins[req.ProviderID], facts.row.Platform, req.GroupID)
	if writer == nil {
		return nil
	}
	for _, id := range writer.GroupIDs() {
		mapping := facts.mappings.mappings[representativeGroupKey{req.ProviderID, id}]
		if mapping == nil || !sameAccountPlatform(mapping.Platform, facts.row.Platform) || !sameAccountPlatform(facts.groups[id], facts.row.Platform) {
			return nil
		}
	}
	return writer
}

func (s *Service) CreateRepresentativeAPIKeyAccount(ctx context.Context, req RepresentativeAccountPoolRequest, name, apiKey string) (int64, error) {
	name = strings.TrimSpace(name)
	apiKey = strings.TrimSpace(apiKey)
	if name == "" || utf8.RuneCountInString(name) > 100 || apiKey == "" || len(apiKey) > 4096 || strings.ContainsAny(apiKey, "\r\n\t ") {
		return 0, ErrRepresentativeAccountSelection
	}

	facts, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return 0, err
	}
	writer := s.representativeAccountWriter(req, facts)
	if writer == nil || !writer.CanCreate() {
		return 0, ErrRepresentativeAccountWriterUnavailable
	}
	id, err := writer.CreateAPIKeyAccount(ctx, req.GroupID, name, apiKey)
	if err != nil {
		return 0, err
	}
	verified, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return 0, relay.ErrUpstreamOutcomeUnknown
	}
	account := verified.visible[id]
	if s.representativeAccountWriter(req, verified) != writer || account.Type != "apikey" ||
		len(account.GroupRelationships) != 1 || !belongsToAccountGroup(account, req.GroupID) {
		return 0, relay.ErrUpstreamOutcomeUnknown
	}
	return id, nil
}
