"""SearXNG entry point with its native persistent cache configured first."""

import hashlib
import json
import os
import sys
from pathlib import Path

import searx.enginelib
from cache_runtime import create_cache, install_search_cache, load_config
from cache_stats import install_cache_statistics

config = load_config()
cache = create_cache(config)
searx.enginelib.ENGINES_CACHE = cache

from searx import webutils  # noqa: E402
from searx.engines import engines  # noqa: E402
from searx.webapp import app  # noqa: E402

_get_json_response = webutils.get_json_response


def search_json_with_language(search_query, result_container):
    # Use the resolved SearchQuery, which also reflects inline language selectors.
    data = json.loads(_get_json_response(search_query, result_container))
    data["language_applied"] = search_query.lang
    return json.dumps(data)


webutils.get_json_response = search_json_with_language

settings = Path(os.environ.get("SEARXNG_SETTINGS_PATH", "/etc/searxng/settings.yml"))
settings_tag = hashlib.sha256(settings.read_bytes()).hexdigest() if settings.is_file() else "default"
install_search_cache(app, cache, config, {name: engine.categories for name, engine in engines.items()}, settings_tag)
install_cache_statistics(app, cache.db_url, config)
print("SearXNG cache integration " + os.environ.get("SEARXNG_CACHE_VERSION", "2026.10.30-ffa88e3ba+local.archive"), file=sys.stderr)
