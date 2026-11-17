FROM docker.io/searxng/searxng@sha256:f4aa660c54d062dedb268be84e821ea24e39f48c7a496af8dd02cc9eedb93847
ARG SOURCE_REVISION=archive
ENV SEARXNG_CACHE_VERSION=2026.10.30-ffa88e3ba+local.${SOURCE_REVISION}
LABEL work.moukaeritai.searxng-cache.revision=${SOURCE_REVISION} \
      work.moukaeritai.searxng-cache.version=2026.10.30-ffa88e3ba+local.${SOURCE_REVISION}
COPY native_cache/ /opt/searxng-cache/
ENV PYTHONPATH=/usr/local/searxng:/opt/searxng-cache
# Keep upstream setup and certificate handling; change only the WSGI target.
RUN python - <<'PY'
from pathlib import Path
path = Path('/usr/local/searxng/entrypoint.sh')
source = path.read_text()
old = 'exec /usr/local/searxng/.venv/bin/granian searx.webapp:app'
assert source.count(old) == 1, 'Upstream startup changed; review the cache integration.'
path.write_text(source.replace(old, 'exec /usr/local/searxng/.venv/bin/granian --working-dir /opt/searxng-cache cached_app:app'))
PY

# Report first-page failures through SearXNG's normal engine diagnostics.
RUN python - <<'PY'
from pathlib import Path
path = Path('/usr/local/searxng/searx/engines/duckduckgo_web.py')
source = path.read_text()
replacements = (
    (
        'from searx.enginelib import EngineCache\n',
        'from searx.enginelib import EngineCache\nfrom searx.exceptions import SearxEngineAPIException\n',
    ),
    (
        'about = {\n',
        'class DuckDuckGoQueryTooLong(SearxEngineAPIException):\n'
        '    """DuckDuckGo rejected the length of the parsed search query."""\n\n\n'
        'class DuckDuckGoMissingResults(SearxEngineAPIException):\n'
        '    """The upstream JSON object lacked the results field."""\n\n\n'
        'about = {\n',
    ),
    (
        '        logger.error("vqd: failed to load first page JS url from ddg response (return empty string)")\n'
        '        return ""',
        '        raise SearxEngineAPIException("DuckDuckGo search page lacked the results URL")',
    ),
    (
        '        # DDG does not accept queries with more than 499 chars\n'
        '        params["url"] = None\n'
        '        return',
        '        raise DuckDuckGoQueryTooLong("DuckDuckGo Web accepts at most 499 query characters")',
    ),
    (
        '    results = resp.json()["results"]\n',
        '    payload = resp.json()\n'
        '    if isinstance(payload, dict) and "results" not in payload:\n'
        '        raise DuckDuckGoMissingResults("DuckDuckGo Web JSON response lacked the results field")\n'
        '    results = payload["results"]\n',
    ),
)
for old, new in replacements:
    assert source.count(old) == 1, 'Upstream DuckDuckGo Web handling changed; review the diagnostics patch.'
    source = source.replace(old, new, 1)
path.write_text(source)
# The base image ships unchecked-hash bytecode that would mask the patched source.
for compiled in (path.parent / '__pycache__').glob(f'{path.stem}.*.pyc'):
    compiled.unlink()
PY
