package tiboidentity

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"time"
)

// The AE workload uses this credential only to read Probe histories after it
// has checked the callback and resolved the actor's current account ownership.
const maxProbeAccounts = 16
const maxProbeReply = 56 * 1024

var probeBearer = regexp.MustCompile(`^[A-Za-z0-9_-]{32,128}$`)

type ProbeReader struct {
	endpoint   string
	bearerFile string
	client     *http.Client
}

func NewProbeReader(baseURL, bearerFile string) (*ProbeReader, error) {
	u, err := url.Parse(baseURL)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil ||
		(u.Path != "" && u.Path != "/gpt-iq-probe") || u.RawPath != "" ||
		u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || !filepath.IsAbs(bearerFile) {
		return nil, errors.New("invalid Probe reader settings")
	}
	u.Path += "/api/internal/tibo/owner-history"
	return &ProbeReader{
		endpoint: u.String(), bearerFile: bearerFile,
		client: &http.Client{
			Timeout: 2 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error {
				return http.ErrUseLastResponse
			},
		},
	}, nil
}

func (p *ProbeReader) Read(ctx context.Context, ids []int64) (json.RawMessage, error) {
	if len(ids) == 0 {
		return json.RawMessage(`{"accounts":[]}`), nil
	}
	if len(ids) > maxProbeAccounts {
		return nil, errors.New("too many owner accounts for one Probe read")
	}
	wanted := make(map[int64]bool, len(ids))
	for _, id := range ids {
		if id <= 0 || wanted[id] {
			return nil, errors.New("invalid owner account selection")
		}
		wanted[id] = true
	}
	file, err := os.Open(p.bearerFile)
	if err != nil {
		return nil, errors.New("Probe read credential unavailable")
	}
	credential, err := io.ReadAll(io.LimitReader(file, 131))
	file.Close()
	if err != nil || len(credential) > 130 {
		return nil, errors.New("Probe read credential unavailable")
	}
	credential = bytes.TrimRight(credential, "\r\n")
	if !probeBearer.Match(credential) {
		return nil, errors.New("Probe read credential unavailable")
	}
	body, err := json.Marshal(map[string][]int64{"account_ids": ids})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, p.endpoint, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+string(credential))
	req.Header.Set("Content-Type", "application/json")
	res, err := p.client.Do(req)
	if err != nil {
		return nil, errors.New("Probe read unavailable")
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, errors.New("Probe read unavailable")
	}
	raw, err := io.ReadAll(io.LimitReader(res.Body, maxProbeReply+1))
	if err != nil || len(raw) > maxProbeReply {
		return nil, errors.New("invalid Probe read response")
	}
	var reply struct {
		Accounts []struct {
			ID   int64 `json:"account_id"`
			Rows []struct {
				ID int64 `json:"account_id"`
			} `json:"rows"`
		} `json:"accounts"`
	}
	if err := json.Unmarshal(raw, &reply); err != nil || len(reply.Accounts) != len(wanted) {
		return nil, errors.New("invalid Probe read response")
	}
	for _, account := range reply.Accounts {
		if !wanted[account.ID] || account.Rows == nil || len(account.Rows) > 8 {
			return nil, errors.New("unexpected Probe account")
		}
		delete(wanted, account.ID)
		for _, row := range account.Rows {
			if row.ID != account.ID {
				return nil, errors.New("unexpected Probe history owner")
			}
		}
	}
	return json.RawMessage(raw), nil
}
