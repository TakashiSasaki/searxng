FROM docker.io/searxng/searxng@sha256:a20a461d9fc6b6ac3715291d8aa2b180ba0ce479a0663cbe068a5ee95e77f7b9
ARG SOURCE_REVISION=archive
ENV SEARXNG_CACHE_VERSION=2026.12.4-e734a72f5+local.${SOURCE_REVISION}
LABEL work.moukaeritai.searxng-cache.revision=${SOURCE_REVISION} \
      work.moukaeritai.searxng-cache.version=2026.12.4-e734a72f5+local.${SOURCE_REVISION}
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

# Apply the fork's actual engine changes inside this standalone build context.
# The pinned image ships unchecked-hash bytecode. Clear it after patching.
RUN cd /usr/local/searxng && \
    patch -p1 < /opt/searxng-cache/duckduckgo_web.patch && \
    rm -f searx/engines/__pycache__/duckduckgo_web.*.pyc
