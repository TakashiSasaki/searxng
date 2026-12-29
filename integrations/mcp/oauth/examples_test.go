package main

import (
	"encoding/json"
	"net/http"
	"os"
	"reflect"
	"slices"
	"testing"
)

// Compare the public snapshots with what this gateway actually serves.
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
	var g gateway
	rr := request(g, http.MethodGet, origin+metadata)
	var actual map[string]any
	if rr.Code != http.StatusOK || json.Unmarshal(rr.Body.Bytes(), &actual) != nil ||
		!reflect.DeepEqual(actual, example(t, "oauth-protected-resource")) {
		t.Fatal("protected resource snapshot differs from the live handler")
	}
	for _, name := range []string{"oauth-authorization-server", "openid-configuration"} {
		doc := example(t, name)
		methods, _ := doc["code_challenge_methods_supported"].([]any)
		if doc["issuer"] != issuer || doc["jwks_uri"] != issuer+"/.well-known/jwks.json" ||
			doc["authorization_endpoint"] != issuer+"/authorize" || doc["token_endpoint"] != issuer+"/api/oidc/token" ||
			doc["client_id_metadata_document_supported"] != true || !slices.Contains(methods, any("S256")) {
			t.Fatalf("%s does not describe the configured Pocket ID issuer and PKCE flow", name)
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
