"""SearXNG entry point with its native persistent cache configured first."""

import hashlib
import json
import logging
import os
import re
import sys
from pathlib import Path
from time import monotonic

from flask import g, request
import searx.enginelib
from cache_runtime import create_cache, install_search_cache, load_config
from cache_stats import install_cache_statistics

config = load_config()
cache = create_cache(config)
searx.enginelib.ENGINES_CACHE = cache

from searx import webutils  # noqa: E402
from searx import webapp  # noqa: E402
from searx.engines import engines  # noqa: E402

app = webapp.app
_LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})


def _ensure_loopback_proxy_headers(wsgi_app):
    def wrapper(environ, start_response):
        if (
            not environ.get("HTTP_X_FORWARDED_FOR")
            and not environ.get("HTTP_X_REAL_IP")
            and environ.get("REMOTE_ADDR") in _LOOPBACK_ADDRS
        ):
            addr = environ["REMOTE_ADDR"]
            environ = dict(environ)
            environ["HTTP_X_REAL_IP"] = "127.0.0.1" if addr == "::ffff:127.0.0.1" else addr
        return wsgi_app(environ, start_response)

    return wrapper


app.wsgi_app = _ensure_loopback_proxy_headers(app.wsgi_app)
_get_json_response = webutils.get_json_response
_get_search_query_from_webapp = webapp.get_search_query_from_webapp
# The SearXNG engine loader uses the source filename as the module name.
DDG_ERROR_CODES = {
    "duckduckgo_web.DuckDuckGoQueryTooLong": ("QUERY_TOO_LONG", "query too long"),
    "duckduckgo_web.DuckDuckGoMissingResults": ("MISSING_RESULTS", "missing results field"),
}
webutils.exception_classname_to_text.update({name: detail for name, (_, detail) in DDG_ERROR_CODES.items()})
ACCESS_LOG = logging.getLogger("searxng_mcp.backend_access")
ACCESS_LOG.addHandler(logging.StreamHandler(sys.stderr))
ACCESS_LOG.propagate = False
ACCESS_LOG.setLevel(logging.INFO)


def search_query_with_mcp_engine_exclusion(preferences, form):
    parsed = _get_search_query_from_webapp(preferences, form)
    if form.get("mcp_exclude_duckduckgo_html") == "1":
        # Filter after resolving both category arguments and inline shortcuts.
        query = parsed[0]
        query.engineref_list = [ref for ref in query.engineref_list if ref.name != "duckduckgo"]
    return parsed


def search_json_with_language(search_query, result_container):
    # Use the resolved SearchQuery, which also reflects inline language selectors.
    data = json.loads(_get_json_response(search_query, result_container))
    data["language_applied"] = search_query.lang
    codes = {
        failure.engine: DDG_ERROR_CODES[failure.error_type][0]
        for failure in result_container.unresponsive_engines
        if failure.error_type in DDG_ERROR_CODES
    }
    if codes:
        data["_engine_error_codes"] = codes
    return json.dumps(data)


webutils.get_json_response = search_json_with_language
webapp.get_search_query_from_webapp = search_query_with_mcp_engine_exclusion


@app.before_request
def start_mcp_backend_trace():
    request_id = request.headers.get("X-Request-ID", "")
    if request.path in {"/search", "/config"} and re.fullmatch(r"[0-9a-f]{32}", request_id):
        g.mcp_backend_trace = (request_id, monotonic())


@app.after_request
def log_mcp_backend_response(response):
    trace = g.get("mcp_backend_trace")
    if trace is not None:
        request_id, started = trace
        ACCESS_LOG.info(json.dumps({
            "event": "mcp_backend_completed",
            "request_id": request_id,
            "endpoint": request.path,
            "http_status": response.status_code,
            "duration_ms": round((monotonic() - started) * 1_000, 1),
            "cache_status": response.headers.get("X-SearXNG-Cache"),
        }))
    return response


settings = Path(os.environ.get("SEARXNG_SETTINGS_PATH", "/etc/searxng/settings.yml"))
settings_tag = hashlib.sha256(settings.read_bytes()).hexdigest() if settings.is_file() else "default"
install_search_cache(app, cache, config, {name: engine.categories for name, engine in engines.items()}, settings_tag)
install_cache_statistics(app, cache.db_url, config)
print("SearXNG cache integration " + os.environ.get("SEARXNG_CACHE_VERSION", "2026.12.4-e734a72f5+local.archive"), file=sys.stderr)
