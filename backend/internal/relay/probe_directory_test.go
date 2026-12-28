package relay

import "testing"

func TestOwnerAccountDirectoryMatchesProbe(t *testing.T) {
	const probe = "https://relay.example.test/api/v1"
	tests := []struct {
		name     string
		provider string
		source   string
		want     bool
	}{
		{"same directory", "https://relay.example.test", probe, true},
		{"inference path and standard port", "https://RELAY.example.test:443/v1/", probe + "/", true},
		{"same host but different account path", "https://relay.example.test/other", probe, false},
		{"different source host", "https://relay.example.test", "https://other.example.test/api/v1", false},
		{"different source port", "https://relay.example.test:9999", probe, false},
		{"plain HTTP", "http://relay.example.test", "http://relay.example.test/api/v1", false},
		{"embedded credentials", "https://alice@relay.example.test", probe, false},
		{"probe query string", "https://relay.example.test", probe + "?source=other", false},
		{"encoded path", "https://relay.example.test", "https://relay.example.test/api/%76%31", false},
	}
	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			if got := OwnerAccountDirectoryMatchesProbe(test.provider, test.source); got != test.want {
				t.Fatalf("matched = %v, want %v", got, test.want)
			}
		})
	}
}
