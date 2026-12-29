package main

import (
	"context"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"slices"
	"strings"
	"sync"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"
)

const (
	issuer     = "https://auth.moukaeritai.work"
	mcpHost    = "searxng.moukaeritai.work"
	origin     = "https://" + mcpHost
	endpoint   = "/oauth/mcp"
	resource   = origin + endpoint
	metadata   = "/.well-known/oauth-protected-resource" + endpoint
	permission = "searxng:read"
	maxJWKS    = 64 << 10
	maxBearer  = 16 << 10
)

var (
	invalid      = errors.New("invalid_token")
	denied       = errors.New("access_denied")
	insufficient = errors.New("insufficient_scope")
	unavailable  = errors.New("temporarily_unavailable")
)

type keyCache struct {
	mu             sync.Mutex
	fetched, tried time.Time
	keys           map[string]*rsa.PublicKey
	fetch          func() (map[string]*rsa.PublicKey, error)
}

// The URL, dial target, trust roots and algorithm are independent of the token.
// Connect directly to local Caddy. TLS still authenticates the issuer hostname.
func localIssuer() *http.Client {
	dialer := &net.Dialer{Timeout: 2 * time.Second}
	return &http.Client{
		Transport: &http.Transport{
			DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
				return dialer.DialContext(ctx, "tcp4", "127.0.0.1:443")
			},
			DisableKeepAlives: true,
		},
		Timeout:       4 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

func fetchKeys(client *http.Client) (map[string]*rsa.PublicKey, error) {
	res, err := client.Get(issuer + "/.well-known/jwks.json")
	if err != nil {
		return nil, unavailable
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, unavailable
	}
	body, err := io.ReadAll(io.LimitReader(res.Body, maxJWKS+1))
	var set jose.JSONWebKeySet
	if err != nil || len(body) > maxJWKS || json.Unmarshal(body, &set) != nil {
		return nil, unavailable
	}
	keys := make(map[string]*rsa.PublicKey)
	for _, k := range set.Keys {
		if k.Use != "sig" || k.Algorithm != "RS256" {
			continue
		}
		key, ok := k.Key.(*rsa.PublicKey)
		if !ok || !k.Valid() || key.N.BitLen() < 2048 || k.KeyID == "" || keys[k.KeyID] != nil {
			return nil, unavailable
		}
		keys[k.KeyID] = key
	}
	if len(keys) == 0 {
		return nil, unavailable
	}
	return keys, nil
}

// Limit misses to one refresh per 15 s across all clients. Never accept stale
// keys after five minutes, even if the issuer is unavailable.
func (k *keyCache) lookup(id string) (*rsa.PublicKey, error) {
	k.mu.Lock()
	defer k.mu.Unlock()
	fresh := time.Since(k.fetched) < 5*time.Minute
	if key := k.keys[id]; fresh && key != nil {
		return key, nil
	}
	if time.Since(k.tried) >= 15*time.Second {
		k.tried = time.Now()
		keys, err := k.fetch()
		if err != nil {
			return nil, unavailable
		}
		k.keys = keys
		k.fetched = time.Now()
	} else if !fresh {
		return nil, unavailable
	}
	if key := k.keys[id]; key != nil {
		return key, nil
	}
	return nil, invalid
}

type verification struct {
	keys     *keyCache
	subjects map[string]bool
}

func (v verification) verify(token string) error {
	if token == "" || len(token) > maxBearer || strings.ContainsAny(token, " \t\r\n,") {
		return invalid
	}
	signed, err := jwt.ParseSigned(token, []jose.SignatureAlgorithm{jose.RS256})
	if err != nil || len(signed.Headers) != 1 {
		return invalid
	}
	h := signed.Headers[0]
	typ, _ := h.ExtraHeaders[jose.HeaderType].(string)
	if h.KeyID == "" || len(h.KeyID) > 256 || h.JSONWebKey != nil ||
		!(strings.EqualFold(typ, "at+jwt") || strings.EqualFold(typ, "application/at+jwt")) {
		return invalid
	}
	key, err := v.keys.lookup(h.KeyID)
	if err != nil {
		return err
	}
	var claims jwt.Claims
	var grant struct {
		Scope    string `json:"scope"`
		ClientID string `json:"client_id"`
	}
	if signed.Claims(key, &claims, &grant) != nil {
		return invalid
	}
	now := time.Now()
	want := jwt.Expected{Issuer: issuer, AnyAudience: jwt.Audience{resource}, Time: now}
	if claims.ValidateWithLeeway(want, 0) != nil || claims.Expiry == nil || !now.Before(claims.Expiry.Time()) ||
		claims.IssuedAt == nil || claims.Subject == "" || claims.ID == "" || grant.ClientID == "" {
		return invalid
	}
	if !v.subjects[claims.Subject] {
		return denied
	}
	if !slices.Contains(strings.Split(grant.Scope, " "), permission) {
		return insufficient
	}
	return nil
}
