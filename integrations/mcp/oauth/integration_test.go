//go:build integration

package main

import (
	"bytes"
	"crypto/rsa"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
)

// For use against the local stateless backend with an isolated test issuer.
// All token material travels through an anonymous pipe. Never use live accounts.
func TestIsolatedGrant(t *testing.T) {
	var fixture struct {
		JWKS                    json.RawMessage
		Subject, Token, IDToken string
	}
	if err := json.NewDecoder(os.Stdin).Decode(&fixture); err != nil {
		t.Fatal("bad fixture")
	}
	ids, err := subjects([]byte(fixture.Subject))
	if err != nil {
		t.Fatal("bad subject")
	}
	client := &http.Client{Transport: roundTrip(func(r *http.Request) (*http.Response, error) {
		if r.URL.String() != issuer+"/.well-known/jwks.json" {
			t.Fatal("bad issuer")
		}
		return &http.Response{StatusCode: 200, Body: io.NopCloser(bytes.NewReader(fixture.JWKS))}, nil
	})}
	keys := &keyCache{fetch: func() (map[string]*rsa.PublicKey, error) { return fetchKeys(client) }}
	g := gateway{verification{keys, ids}, backend()}
	send := func(token, method, params string) *httptest.ResponseRecorder {
		req := httptest.NewRequest("POST", resource, strings.NewReader(`{"jsonrpc":"2.0","id":1,"method":"`+method+`","params":`+params+`}`))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Accept", "application/json, text/event-stream")
		req.Header.Set("Authorization", "Bearer "+token)
		rr := httptest.NewRecorder()
		g.ServeHTTP(rr, req)
		return rr
	}
	if send(fixture.IDToken, "tools/list", "{}").Code != 401 {
		t.Fatal("ID token accepted")
	}
	if send(fixture.Token+"X", "tools/list", "{}").Code != 401 {
		t.Fatal("bad signature accepted")
	}
	for _, tc := range []struct{ method, params, contains string }{
		{"initialize", `{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"isolated-integration-check","version":"1.0"}}`, "serverInfo"},
		{"tools/list", "{}", "securitySchemes"},
		{"tools/call", `{"name":"searxng_list_engines","arguments":{}}`, "content"},
	} {
		rr := send(fixture.Token, tc.method, tc.params)
		var msg struct{ Result map[string]any }
		if rr.Code != 200 || json.Unmarshal(rr.Body.Bytes(), &msg) != nil || msg.Result["isError"] == true ||
			!strings.Contains(rr.Body.String(), tc.contains) || strings.Contains(rr.Body.String(), fixture.Token) {
			t.Fatalf("%s failed, HTTP %d", tc.method, rr.Code)
		}
		t.Log(tc.method, rr.Code)
	}
}
