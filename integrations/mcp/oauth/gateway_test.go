package main

import (
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"os"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	jose "github.com/go-jose/go-jose/v4"
	"github.com/go-jose/go-jose/v4/jwt"
)

const owner = "01234567-89ab-4def-8123-456789abcdef"

type roundTrip func(*http.Request) (*http.Response, error)

func (f roundTrip) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func setup(t *testing.T) (gateway, *rsa.PrivateKey) {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	cache := &keyCache{fetch: func() (map[string]*rsa.PublicKey, error) {
		return map[string]*rsa.PublicKey{"test": &key.PublicKey}, nil
	}}
	ids, err := subjects([]byte(owner + "\n"))
	if err != nil {
		t.Fatal(err)
	}
	return gateway{verification{cache, ids}, http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(204) })}, key
}

func issue(t *testing.T, k *rsa.PrivateKey, typ string, extra map[string]any) string {
	t.Helper()
	signer, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: k},
		(&jose.SignerOptions{}).WithType(jose.ContentType(typ)).WithHeader("kid", "test"))
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().Unix()
	data := map[string]any{"iss": issuer, "aud": []string{resource, issuer}, "sub": owner,
		"iat": now - 20, "exp": now + 100, "client_id": "client", "jti": "test-id", "scope": "openid " + permission}
	for key, val := range extra {
		data[key] = val
	}
	tok, err := jwt.Signed(signer).Claims(data).Serialize()
	if err != nil {
		t.Fatal(err)
	}
	return tok
}

func request(g gateway, method, target string, auth ...string) *httptest.ResponseRecorder {
	req := httptest.NewRequest(method, target, nil)
	for _, a := range auth {
		req.Header.Add("Authorization", a)
	}
	w := httptest.NewRecorder()
	g.ServeHTTP(w, req)
	return w
}

func TestAccess(t *testing.T) {
	g, k := setup(t)
	for _, tc := range []struct {
		name, typ string
		claims    map[string]any
		status    int
	}{
		{"valid", "at+jwt", nil, 204},
		{"single audience", "application/at+jwt", map[string]any{"aud": resource}, 204},
		{"ID token", "JWT", nil, 401},
		{"no expiry", "at+jwt", map[string]any{"exp": nil}, 401},
		{"expired", "at+jwt", map[string]any{"exp": time.Now().Unix()}, 401},
		{"future", "at+jwt", map[string]any{"iat": time.Now().Unix() + 42}, 401},
		{"early", "at+jwt", map[string]any{"nbf": time.Now().Unix() + 42}, 401},
		{"missing id", "at+jwt", map[string]any{"jti": ""}, 401},
		{"missing client", "at+jwt", map[string]any{"client_id": ""}, 401},
		{"different issuer", "at+jwt", map[string]any{"iss": issuer + "/"}, 401},
		{"other resource", "at+jwt", map[string]any{"aud": origin + "/mcp"}, 401},
		{"no audience", "at+jwt", map[string]any{"aud": nil}, 401},
		{"future member", "at+jwt", map[string]any{"sub": "unlisted"}, 403},
		{"client credential", "at+jwt", map[string]any{"sub": "client-1234"}, 403},
		{"no permission", "at+jwt", map[string]any{"scope": "openid searxng:readall"}, 403},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tok := issue(t, k, tc.typ, tc.claims)
			rr := request(g, "POST", resource, "Bearer "+tok)
			if rr.Code != tc.status || strings.Contains(rr.Body.String(), tok) {
				t.Errorf("response status %d", rr.Code)
			}
			wa := rr.Header().Get("WWW-Authenticate")
			if rr.Code == 401 && !strings.Contains(wa, "invalid_token") {
				t.Error("missing denial")
			}
			if tc.name == "no permission" && !strings.Contains(wa, `error="insufficient_scope"`) {
				t.Error("no scope challenge")
			}
		})
	}
	_, other := setup(t)
	if rr := request(g, "POST", resource, "Bearer "+issue(t, other, "at+jwt", nil)); rr.Code != 401 {
		t.Fatal("wrong signature")
	}
}

func TestDiscovery(t *testing.T) {
	g, key := setup(t)
	for _, m := range []string{"GET", "POST", "DELETE"} {
		rr := request(g, m, resource)
		if rr.Code != 401 || rr.Header().Get("WWW-Authenticate") != challenge {
			t.Fatal("missing challenge", m)
		}
	}
	rr := request(g, "GET", origin+metadata)
	var data map[string]any
	if rr.Code != 200 || json.Unmarshal(rr.Body.Bytes(), &data) != nil || data["resource"] != resource ||
		!reflect.DeepEqual(data["authorization_servers"], []any{issuer}) ||
		!reflect.DeepEqual(data["scopes_supported"], []any{permission}) {
		t.Fatal("bad metadata")
	}
	var spec struct {
		API        struct{ Resource, Name string }
		Permission struct{ Key string }
	}
	raw, err := os.ReadFile("deploy/registration.json")
	if err != nil || json.Unmarshal(raw, &spec) != nil || spec.API.Resource != resource ||
		spec.API.Name != data["resource_name"] || spec.Permission.Key != permission {
		t.Fatal("Pocket ID and resource metadata disagree")
	}
	for _, p := range []string{"/mcp", "/oauth/mcp/", "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp", "/healthz"} {
		if request(g, "GET", origin+p).Code != 404 {
			t.Error(p)
		}
	}
	for _, a := range []string{"Basic xxx", "Bearer", "Bearer ", "Bearer garbage", "Bearer a.b.c, Bearer d.e.f"} {
		if request(g, "POST", resource, a).Code != 401 {
			t.Error("malformed header")
		}
	}
	bearer := "Bearer " + issue(t, key, "at+jwt", nil)
	if request(g, "POST", resource, bearer, bearer).Code != 401 {
		t.Error("duplicate header")
	}
	if request(g, "POST", resource+"?access_token=x", bearer).Code != 400 {
		t.Error("query")
	}
	if request(g, "GET", "https://invalid.example"+endpoint, bearer).Code != 421 {
		t.Error("wrong host")
	}
	if request(g, "PATCH", resource, bearer).Code != 405 {
		t.Error("wrong method")
	}
	for _, id := range []string{"", "all", "*", "not-a-uuid", owner + "\n*"} {
		if _, err := subjects([]byte(id)); err == nil {
			t.Fatal("bad subjects")
		}
	}
}

func TestProxy(t *testing.T) {
	g, k := setup(t)
	proxy := backend().(*httputil.ReverseProxy)
	g.mcp = proxy
	sent := 0
	proxy.Transport = roundTrip(func(req *http.Request) (*http.Response, error) {
		sent++
		if req.URL.String() != "http://127.0.0.1:8781/mcp" || req.Host != "127.0.0.1:8781" || req.Trailer != nil {
			t.Error("wrong target or trailers")
		}
		for _, name := range []string{"Authorization", "Proxy-Authorization", "Cookie", "Forwarded", "X-Api-Key", "X-Forwarded-For", "X-Real-IP", "Origin", "X-Extra"} {
			if req.Header.Get(name) != "" {
				t.Error("forwarded private header", name)
			}
		}
		if req.Header.Get("MCP-Protocol-Version") != "2025-11-25" || req.Header.Get("X-SearXNG-Ingress") != "caddy" {
			t.Error("transport headers lost")
		}
		return &http.Response{StatusCode: 200, Header: http.Header{"Set-Cookie": {"a=1"}}, Body: io.NopCloser(strings.NewReader("OK"))}, nil
	})
	r := httptest.NewRequest("POST", resource, strings.NewReader("{}"))
	r.Header.Set("Authorization", "Bearer "+issue(t, k, "at+jwt", nil))
	for _, name := range []string{"Cookie", "Forwarded", "X-Api-Key", "X-Real-IP", "Proxy-Authorization", "X-Extra"} {
		r.Header.Set(name, "secret")
	}
	r.Header.Set("MCP-Protocol-Version", "2025-11-25")
	r.Header.Set("Origin", "https://other.example")
	w := httptest.NewRecorder()
	g.ServeHTTP(w, r)
	if w.Code != 403 || sent != 0 {
		t.Error("bad origin passed")
	}
	r.Header.Set("Origin", origin)
	w = httptest.NewRecorder()
	g.ServeHTTP(w, r)
	if sent != 1 || w.Code != 200 || w.Body.String() != "OK" || w.Header().Get("Set-Cookie") != "" {
		t.Fatal("proxy failed")
	}
}

func TestCache(t *testing.T) {
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	var calls int
	fail := false
	k := &keyCache{fetch: func() (map[string]*rsa.PublicKey, error) {
		calls++
		if fail {
			return nil, unavailable
		}
		return map[string]*rsa.PublicKey{"id": &key.PublicKey}, nil
	}}
	var wg sync.WaitGroup
	for i := 0; i < 12; i++ {
		wg.Go(func() {
			if _, err := k.lookup("id"); err != nil {
				t.Error(err)
			}
		})
	}
	wg.Wait()
	if _, err := k.lookup("other"); err != invalid || calls != 1 {
		t.Error("miss flood")
	}
	k.fetched = time.Now().Add(-10 * time.Minute)
	k.tried = k.fetched
	fail = true
	if _, err := k.lookup("id"); err != unavailable || calls != 2 {
		t.Error("accepted stale key")
	}
	if _, err := k.lookup("id"); err != unavailable || calls != 2 {
		t.Error("issuer retry storm")
	}
}

func TestToolMetadata(t *testing.T) {
	src := "{\"jsonrpc\":\"2.0\",\"id\":1234567890123456789,\"result\":{\"tools\":[{\"name\":\"tool\",\"inputSchema\":{},\"_meta\":{\"foo\":true}}]}}"
	res := &http.Response{StatusCode: 200, Header: http.Header{"Content-Type": {"application/json"}}, ContentLength: int64(len(src)), Body: io.NopCloser(strings.NewReader(src))}
	if err := toolMetadata(res); err != nil {
		t.Fatal(err)
	}
	result, _ := io.ReadAll(res.Body)
	for _, value := range []string{"1234567890123456789", "securitySchemes", "\"foo\":true", "oauth2", permission} {
		if !strings.Contains(string(result), value) {
			t.Error("missing", value)
		}
	}
	if int64(len(result)) != res.ContentLength {
		t.Error("bad length")
	}
}

func TestToolMetadataBoundaries(t *testing.T) {
	const item = `{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"search","inputSchema":{}}]}}`
	for _, tt := range []struct {
		name, contentType, encoding, body string
		declared                          int64
	}{
		{"SSE", "text/event-stream", "", item, int64(len(item))},
		{"JSON sequence", "application/json-seq", "", item, int64(len(item))},
		{"unknown length", "application/json", "", item, -1},
		{"encoded", "application/json", "gzip", item, int64(len(item))},
		{"over limit", "application/json", "", item, maxToolDocument + 1},
		{"two documents", "application/json", "", item + item, int64(len(item) * 2)},
	} {
		t.Run(tt.name, func(t *testing.T) {
			h := http.Header{"Content-Type": {tt.contentType}, "Content-Encoding": {tt.encoding}}
			res := &http.Response{StatusCode: 200, Header: h, ContentLength: tt.declared, Body: io.NopCloser(strings.NewReader(tt.body))}
			if err := toolMetadata(res); err != nil {
				t.Fatal(err)
			}
			got, err := io.ReadAll(res.Body)
			if err != nil || string(got) != tt.body || res.ContentLength != tt.declared {
				t.Fatal("unexpected change to a non-target response")
			}
		})
	}
	h := http.Header{"Content-Type": {"application/json; charset=utf-8"}}
	res := &http.Response{StatusCode: 200, Header: h, ContentLength: int64(len(item) + 1), Body: io.NopCloser(strings.NewReader(item))}
	if err := toolMetadata(res); err != io.ErrUnexpectedEOF {
		t.Fatalf("truncated JSON returned %v", err)
	}
}
