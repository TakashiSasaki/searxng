package main

import (
	"encoding/json"
	"net/http"
	"os"
	"reflect"
	"slices"
	"testing"
)

// The public snapshots record the original site, even in a configured clone.
// No network access, Pocket ID database or real token is required.
func example(t *testing.T, name string) map[string]any {
	t.Helper()
	raw, err := os.ReadFile("examples/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	var doc map[string]any
	if err := json.Unmarshal(raw, &doc); err != nil {
		t.Fatal(err)
	}
	return doc
}

func TestPublicExamples(t *testing.T) {
	const sampleIssuer = "https://auth.moukaeritai.work"
	const sampleOrigin = "https://searxng.moukaeritai.work"
	expected := example(t, "oauth-protected-resource")
	if expected["resource"] != sampleOrigin+endpoint ||
		!reflect.DeepEqual(expected["authorization_servers"], []any{sampleIssuer}) {
		t.Fatal("unexpected original deployment snapshot")
	}
	// Only the two deployment-specific values change. Keep all scopes and
	// supported authentication methods under test, as well as the real URLs.
	expected["resource"] = resource
	expected["authorization_servers"] = []any{issuer}
	var g gateway
	rr := request(g, http.MethodGet, origin+metadata)
	var actual map[string]any
	if rr.Code != http.StatusOK || json.Unmarshal(rr.Body.Bytes(), &actual) != nil ||
		!reflect.DeepEqual(actual, expected) {
		t.Fatal("protected resource snapshot differs from the live handler")
	}
	for _, name := range []string{"oauth-authorization-server", "openid-configuration"} {
		doc := example(t, name)
		methods, _ := doc["code_challenge_methods_supported"].([]any)
		if doc["issuer"] != sampleIssuer || doc["jwks_uri"] != sampleIssuer+"/.well-known/jwks.json" ||
			doc["authorization_endpoint"] != sampleIssuer+"/authorize" || doc["token_endpoint"] != sampleIssuer+"/api/oidc/token" ||
			doc["client_id_metadata_document_supported"] != true || !slices.Contains(methods, any("S256")) {
			t.Fatalf("%s does not describe the original Pocket ID issuer and PKCE flow", name)
		}
		if _, ok := doc["registration_endpoint"]; ok {
			t.Fatalf("%s advertises DCR, review the setup instructions", name)
		}
	}
	client := example(t, "chatgpt-cimd")
	if client["client_id"] != "https://chatgpt.com/oauth/client.json" ||
		!reflect.DeepEqual(client["redirect_uris"], []any{"https://chatgpt.com/connector_platform_oauth_redirect"}) {
		t.Fatal("review the documented ChatGPT CIMD and redirect URI")
	}
}
