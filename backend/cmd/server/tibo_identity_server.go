package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"database/sql"
	"encoding/pem"
	"errors"
	"fmt"
	"math"
	"net"
	"net/http"
	"net/netip"
	"os"
	"strconv"
	"time"

	entsql "entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/ai-efficiency/backend/internal/config"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/owneraccount"
	"github.com/ai-efficiency/backend/internal/tiboidentity"
)

func newTiboIdentityServer(cfg *config.Config, client *ent.Client, replay *authstate.RedisStore, owners *owneraccount.Service) (*http.Server, error) {
	tibo := cfg.TiboIdentity
	if !tibo.Enabled {
		return nil, nil
	}

	address, err := netip.ParseAddrPort(tibo.ListenAddress)
	if err != nil || address.Port() == 0 || address.Addr().Zone() != "" ||
		!(address.Addr().IsLoopback() || address.Addr().IsPrivate()) {
		return nil, errors.New("tibo_identity.listen_address must be a loopback or private IP with an explicit port")
	}
	_, metricsPort, _ := net.SplitHostPort(cfg.Metrics.ListenAddress)
	metricsPortNumber, _ := strconv.Atoi(metricsPort)
	if int(address.Port()) == cfg.Server.Port || int(address.Port()) == metricsPortNumber {
		return nil, errors.New("tibo_identity.listen_address must use a port distinct from public HTTP and metrics")
	}
	trustUntil, err := time.Parse(time.RFC3339, tibo.JWKSValidUntil)
	if err != nil {
		return nil, errors.New("tibo_identity.jwks_valid_until must be an RFC3339 timestamp")
	}
	if tibo.SnapshotMaxAgeSeconds <= 0 || int64(tibo.SnapshotMaxAgeSeconds) > math.MaxInt64/int64(time.Second) {
		return nil, errors.New("tibo_identity.snapshot_max_age_seconds is invalid")
	}
	if client == nil {
		return nil, errors.New("Tibo identity directory reader unavailable")
	}
	var usageLocation *time.Location
	if tibo.UsageTimezone != "" {
		usageLocation, err = time.LoadLocation(tibo.UsageTimezone)
		if err != nil || tibo.UsageTimezone == "Local" {
			return nil, errors.New("tibo_identity.usage_timezone must be an explicit IANA timezone")
		}
	}
	mux := http.NewServeMux()
	var probe *tiboidentity.ProbeReader
	var probeAccountIDs func(context.Context, int, string) ([]int64, error)
	if tibo.ProbeOrigin != "" || tibo.ProbeBearerFile != "" || tibo.ProbeRelayBaseURL != "" {
		if owners == nil || tibo.ProbeRelayBaseURL == "" {
			return nil, errors.New("Probe owner scope is not configured")
		}
		probe, err = tiboidentity.NewProbeReader(tibo.ProbeOrigin, tibo.ProbeBearerFile)
		if err != nil {
			return nil, err
		}
		probeAccountIDs = func(ctx context.Context, actor int, email string) ([]int64, error) {
			return owners.ProbeAccountIDs(ctx, actor, email, tibo.ProbeRelayBaseURL)
		}
	}
	if err := tiboidentity.Register(mux, tiboidentity.Config{
		Enabled:         true,
		Tenant:          tibo.Tenant,
		BotID:           tibo.BotID,
		Issuer:          tibo.Issuer,
		BearerFile:      tibo.BearerFile,
		JWKSFile:        tibo.JWKSFile,
		KeyTrustUntil:   trustUntil,
		DirectorySource: tibo.DirectorySourceID,
		SnapshotMaxAge:  time.Duration(tibo.SnapshotMaxAgeSeconds) * time.Second,
		UsageLocation:   usageLocation,
		Probe:           probe,
		ProbeAccountIDs: probeAccountIDs,
	}, directoryfacts.New(client), replay); err != nil {
		return nil, err
	}
	certificate, err := tls.LoadX509KeyPair(tibo.TLSCertFile, tibo.TLSKeyFile)
	if err != nil {
		return nil, errors.New("Tibo identity TLS certificate and key unavailable")
	}
	leaf, err := x509.ParseCertificate(certificate.Certificate[0])
	now := time.Now()
	if err != nil || now.Before(leaf.NotBefore) || !now.Before(leaf.NotAfter) {
		return nil, errors.New("Tibo identity TLS certificate is outside its validity period")
	}

	server := newHTTPServer(address.String(), mux, cfg.Server)
	server.TLSConfig = &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{certificate}}
	if err := pinTiboIdentityClient(server.TLSConfig, tibo.ClientCertFile); err != nil {
		return nil, err
	}
	server.ReadTimeout = time.Duration(cfg.Server.RequestTimeoutSeconds) * time.Second
	server.WriteTimeout = server.ReadTimeout
	return server, nil
}

// Preserve the running Tibo verifier's client-certificate boundary.
func pinTiboIdentityClient(cfg *tls.Config, file string) error {
	invalid := errors.New("Tibo identity client certificate unavailable or invalid")
	data, err := os.ReadFile(file)
	if err != nil || len(data) > 16384 || !bytes.HasPrefix(data, []byte("-----BEGIN CERTIFICATE-----")) {
		return invalid
	}
	block, rest := pem.Decode(data)
	if block == nil || block.Type != "CERTIFICATE" || len(bytes.TrimSpace(rest)) != 0 {
		return invalid
	}
	client, err := x509.ParseCertificate(block.Bytes)
	if err != nil || client.IsCA || len(client.ExtKeyUsage) != 1 ||
		client.ExtKeyUsage[0] != x509.ExtKeyUsageClientAuth ||
		bytes.Equal(client.Raw, cfg.Certificates[0].Certificate[0]) {
		return invalid
	}
	roots := x509.NewCertPool()
	roots.AddCert(client)
	if _, err := client.Verify(x509.VerifyOptions{
		Roots: roots, KeyUsages: []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth},
	}); err != nil {
		return invalid
	}
	cfg.ClientAuth = tls.RequireAndVerifyClientCert
	cfg.ClientCAs = roots
	cfg.SessionTicketsDisabled = true
	cfg.VerifyConnection = func(state tls.ConnectionState) error {
		if len(state.VerifiedChains) == 0 || len(state.PeerCertificates) == 0 ||
			!client.Equal(state.PeerCertificates[0]) {
			return invalid
		}
		return nil
	}
	return nil
}

// Use the existing application identity with a separate bounded pool so an
// admitted private lookup cannot take an ordinary API database slot.
func newTiboIdentityClient(cfg *config.Config) (*ent.Client, error) {
	if !cfg.TiboIdentity.Enabled {
		return nil, nil
	}
	db, err := sql.Open("postgres", cfg.DB.DSN)
	if err != nil {
		return nil, fmt.Errorf("open private lookup pool: %w", err)
	}
	db.SetMaxOpenConns(tiboidentity.LookupConcurrency)
	db.SetMaxIdleConns(tiboidentity.LookupConcurrency)
	db.SetConnMaxLifetime(time.Duration(cfg.DB.ConnMaxLifetime) * time.Second)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	var encoding string
	if err := db.QueryRowContext(ctx, "SHOW server_encoding").Scan(&encoding); err != nil {
		db.Close()
		return nil, fmt.Errorf("read private lookup database encoding: %w", err)
	}
	if encoding != "UTF8" {
		db.Close()
		return nil, errors.New("private identity lookup requires UTF8")
	}
	return ent.NewClient(ent.Driver(entsql.OpenDB("postgres", db))), nil
}
