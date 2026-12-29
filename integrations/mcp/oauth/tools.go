package main

import (
	"bytes"
	"encoding/json"
	"io"
	"mime"
	"net/http"
	"strconv"
)

const maxToolDocument = 256 << 10

// The upstream uses stateless JSON. Declare the permission only on this
// route's tools/list result. Leave SSE, large payloads and all RPC IDs intact.
func toolMetadata(r *http.Response) error {
	if r.StatusCode != 200 || r.ContentLength <= 0 || r.ContentLength > maxToolDocument ||
		r.Header.Get("Content-Encoding") != "" {
		return nil
	}
	if media, _, err := mime.ParseMediaType(r.Header.Get("Content-Type")); err != nil || media != "application/json" {
		return nil
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, r.ContentLength+1))
	r.Body.Close()
	if err != nil || int64(len(raw)) != r.ContentLength {
		return io.ErrUnexpectedEOF
	}
	r.Body = io.NopCloser(bytes.NewReader(raw))
	if !bytes.Contains(raw, []byte(`"tools"`)) {
		return nil
	}
	var msg map[string]any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if dec.Decode(&msg) != nil || msg["jsonrpc"] != "2.0" || len(bytes.TrimSpace(raw[dec.InputOffset():])) != 0 {
		return nil
	}
	result, _ := msg["result"].(map[string]any)
	tools, _ := result["tools"].([]any)
	if len(tools) == 0 {
		return nil
	}
	for _, rawTool := range tools {
		tool, ok := rawTool.(map[string]any)
		if !ok || tool["name"] == nil || tool["inputSchema"] == nil {
			return nil
		}
		meta, _ := tool["_meta"].(map[string]any)
		if meta == nil {
			meta = make(map[string]any)
			tool["_meta"] = meta
		}
		meta["securitySchemes"] = []map[string]any{{"type": "oauth2", "scopes": []string{permission}}}
	}
	data, err := json.Marshal(msg)
	if err != nil {
		return err
	}
	r.Body = io.NopCloser(bytes.NewReader(data))
	r.ContentLength = int64(len(data))
	r.Header.Set("Content-Length", strconv.Itoa(len(data)))
	r.Header.Del("ETag")
	return nil
}
