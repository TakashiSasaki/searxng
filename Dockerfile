FROM docker.io/searxng/searxng@sha256:f4aa660c54d062dedb268be84e821ea24e39f48c7a496af8dd02cc9eedb93847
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
