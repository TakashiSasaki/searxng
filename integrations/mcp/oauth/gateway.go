package main

import (
	"encoding/json"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"strings"
	"time"
)

const challenge = `Bearer resource_metadata="` + origin + metadata + `", scope="` + permission + `"`

type gateway struct {
	verification
	mcp http.Handler
}

func writeJSON(w http.ResponseWriter, code int, value any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(value)
}

func problem(w http.ResponseWriter, code int, msg string) {
	writeJSON(w, code, map[string]string{"error": msg})
}

func reject(w http.ResponseWriter, why error) {
	switch why {
	case nil:
		w.Header().Set("WWW-Authenticate", challenge)
		problem(w, 401, "unauthorized")
	case insufficient:
		w.Header().Set("WWW-Authenticate", challenge+`, error="insufficient_scope"`)
		problem(w, 403, insufficient.Error())
	case denied:
		problem(w, 403, denied.Error())
	case unavailable:
		w.Header().Set("Retry-After", "15")
		problem(w, 503, unavailable.Error())
	default:
		w.Header().Set("WWW-Authenticate", challenge+`, error="invalid_token"`)
		problem(w, 401, invalid.Error())
	}
}

func (g gateway) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if r.Host != "searxng.moukaeritai.work" && r.Host != "searxng.moukaeritai.work:443" {
		problem(w, 421, "misdirected_request")
		return
	}
	// No caller-controlled proxy targets or URL credentials.
	if r.URL.RawQuery != "" || r.URL.ForceQuery || r.URL.EscapedPath() != r.URL.Path {
		problem(w, 400, "invalid_request")
		return
	}
	switch r.URL.Path {
	case metadata:
		w.Header().Set("Access-Control-Allow-Origin", "*")
		if r.Method != http.MethodGet && r.Method != http.MethodHead {
			w.Header().Set("Allow", "GET, HEAD")
			problem(w, 405, "method_not_allowed")
			return
		}
		writeJSON(w, 200, map[string]any{
			"resource":                 resource,
			"resource_name":            "SearXNG MCP",
			"authorization_servers":    []string{issuer},
			"scopes_supported":         []string{permission},
			"bearer_methods_supported": []string{"header"},
		})
		return
	case endpoint:
	default:
		problem(w, 404, "not_found")
		return
	}
	if origins := r.Header.Values("Origin"); len(origins) > 1 || (len(origins) == 1 && origins[0] != origin) {
		problem(w, 403, "invalid_origin")
		return
	}
	auth := r.Header.Values("Authorization")
	if len(auth) == 0 {
		reject(w, nil)
		return
	}
	scheme, token, ok := strings.Cut(auth[0], " ")
	if len(auth) != 1 || !ok || !strings.EqualFold(scheme, "Bearer") {
		reject(w, invalid)
		return
	}
	if err := g.verify(token); err != nil {
		reject(w, err)
		return
	}
	switch r.Method {
	case http.MethodPost, http.MethodGet, http.MethodDelete:
	default:
		w.Header().Set("Allow", "POST, GET, DELETE")
		problem(w, 405, "method_not_allowed")
		return
	}
	g.mcp.ServeHTTP(w, r)
}

func backend() http.Handler {
	// The existing service is a stateless Streamable HTTP server. Preserve
	// its MCP headers and response streaming, never forward bearer or cookies.
	return &httputil.ReverseProxy{
		Transport:     &http.Transport{ResponseHeaderTimeout: 120 * time.Second, IdleConnTimeout: 60 * time.Second},
		FlushInterval: -1,
		ErrorLog:      log.New(io.Discard, "", 0),
		ErrorHandler:  func(w http.ResponseWriter, _ *http.Request, _ error) { problem(w, 502, "bad_gateway") },
		Rewrite: func(p *httputil.ProxyRequest) {
			out := p.Out
			out.URL = &url.URL{Scheme: "http", Host: "127.0.0.1:8781", Path: "/mcp"}
			out.Host = out.URL.Host
			h := make(http.Header)
			for _, name := range []string{"Content-Type", "Accept", "Mcp-Protocol-Version", "Mcp-Session-Id", "Mcp-Method", "Mcp-Name", "Last-Event-Id"} {
				for _, v := range out.Header.Values(name) {
					h.Add(name, v)
				}
			}
			h.Set("X-SearXNG-Ingress", "caddy")
			h.Set("User-Agent", "mcp-oauth-gateway")
			out.Header = h
			out.Trailer = nil
		},
		ModifyResponse: func(r *http.Response) error {
			r.Header.Del("Set-Cookie")
			r.Header.Del("WWW-Authenticate")
			r.Header.Del("Location")
			r.Header.Del("Cache-Control")
			return toolMetadata(r)
		},
	}
}
