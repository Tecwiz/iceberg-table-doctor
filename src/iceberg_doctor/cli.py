"""Command line: iceberg-doctor check --config .iceberg-doctor.yml"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import yaml

from . import __version__
from .checks import SEVERITY_ORDER, Thresholds, run_all, worst
from .report import to_json, to_markdown

ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
FAIL_ON = {"warn": 1, "fail": 2, "never": 99}


def expand_env(value: object) -> object:
    """Replace ${NAME} with the environment variable NAME, so secrets stay out of the config file."""
    if isinstance(value, str):

        def replace(match: re.Match) -> str:
            name = match.group(1)
            if name not in os.environ:
                raise ValueError(f"Environment variable {name} is not set (used in the config file)")
            return os.environ[name]

        return ENV_PATTERN.sub(replace, value)
    if isinstance(value, dict):
        return {k: expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [expand_env(v) for v in value]
    return value


def load_config(path: Path | None) -> dict:
    if path is None:
        return {}
    data = yaml.safe_load(path.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping")
    return expand_env(data)


def exit_code(status: str, fail_on: str) -> int:
    return 1 if SEVERITY_ORDER[status] >= FAIL_ON[fail_on] else 0


def run_check(config: dict, tables: list[str], list_storage: bool) -> dict:  # pragma: no cover - via tests/e2e
    from pyiceberg.catalog import load_catalog

    from .collect import collect

    catalog_cfg = config.get("catalog") or {}
    catalog = load_catalog(catalog_cfg.get("name", "default"), **(catalog_cfg.get("properties") or {}))
    thresholds = Thresholds.from_dict(config.get("thresholds"))
    results = {}
    for name in tables:
        stats = collect(catalog.load_table(name), name, list_files=list_storage)
        results[name] = run_all(stats, thresholds)
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="iceberg-doctor", description="Check Apache Iceberg tables for common faults."
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check one or more tables")
    check.add_argument("--config", type=Path, help="YAML file with catalog, tables and thresholds")
    check.add_argument("--table", action="append", default=[], help="table to check (namespace.name); repeatable")
    check.add_argument("--format", choices=["markdown", "json"], default="markdown")
    check.add_argument("--output", type=Path, help="also write the report to this file")
    check.add_argument("--fail-on", choices=sorted(FAIL_ON), help="exit 1 at this level or worse (default fail)")
    check.add_argument("--no-list-storage", action="store_true", help="skip the orphan file check's storage listing")
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        tables = args.table or list(config.get("tables") or [])
        if not tables:
            raise ValueError("No tables to check: give --table or a 'tables' list in the config")
        fail_on = args.fail_on or config.get("fail_on", "fail")
        if fail_on not in FAIL_ON:
            raise ValueError(f"fail_on must be one of {', '.join(sorted(FAIL_ON))}")
        list_storage = not args.no_list_storage and config.get("list_storage", True)
        results = run_check(config, tables, list_storage)
    except Exception as err:  # noqa: BLE001 - config, catalog or table errors: report plainly, exit 2
        print(f"iceberg-doctor: {type(err).__name__}: {err}", file=sys.stderr)
        return 2

    text = to_json(results) if args.format == "json" else to_markdown(results)
    print(text, end="")
    if args.output:
        args.output.write_text(text)
    return exit_code(worst([f for fs in results.values() for f in fs]), fail_on)


if __name__ == "__main__":
    sys.exit(main())
