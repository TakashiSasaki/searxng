"""Inspect cache sizes or clear cached searches without exposing values."""

import argparse
import json
from pathlib import Path

from cache_runtime import CONTEXT, create_cache, load_config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["status", "clear-searches", "maintenance"])
    args = parser.parse_args()
    config = load_config()
    cache = create_cache(config)
    if args.command == "clear-searches":
        cache.truncate_tables([CONTEXT])
        cache.maintenance(force=True)
    elif args.command == "maintenance":
        cache.maintenance(force=True)
    files = {p.name: p.stat().st_size for p in Path(config["directory"]).glob("cache.sqlite*") if p.is_file()}
    tables = {name: cache.DB.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in cache.table_names}
    print(json.dumps({"database": cache.db_url, "total_bytes": sum(files.values()), "files": files, "entries": tables, "configuration": config, "total_size_limit": None}, indent=2))


if __name__ == "__main__":
    main()
