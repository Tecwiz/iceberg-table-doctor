"""End-to-end tests on real Iceberg tables written by PyIceberg to a local SQLite catalog.

Nothing is mocked here: the tables have real Parquet files, manifests and snapshots, and the doctor
reads them through PyIceberg and lists the files on disk, as it would on object storage.
"""

import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

from iceberg_doctor.checks import FAIL, OK, SKIPPED, WARN, Thresholds, run_all
from iceberg_doctor.cli import main
from iceberg_doctor.collect import collect

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("demo", ROOT / "examples" / "make_demo_warehouse.py")
demo = importlib.util.module_from_spec(spec)
sys.modules["demo"] = demo
spec.loader.exec_module(demo)


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    root = tmp_path_factory.mktemp("wh")
    return root, demo.build(root)


def by_check(findings):
    return {f.check: f for f in findings}


def test_healthy_table_passes_every_check(warehouse):
    _, catalog = warehouse
    findings = by_check(
        run_all(collect(catalog.load_table("demo.healthy_orders"), "demo.healthy_orders"), Thresholds())
    )
    assert {k: f.status for k, f in findings.items()} == {
        "small_files": OK,
        "snapshot_retention": OK,
        "orphan_files": OK,
        "partition_skew": OK,
        "manifest_count": OK,
    }
    assert findings["partition_skew"].metrics["partitions"] == 4


def test_unhealthy_table_shows_each_fault(warehouse):
    _, catalog = warehouse
    stats = collect(catalog.load_table("demo.unhealthy_events"), "demo.unhealthy_events")
    findings = by_check(run_all(stats, Thresholds()))
    assert findings["small_files"].status == FAIL and findings["small_files"].metrics["data_files"] == 160
    assert findings["orphan_files"].status == WARN and findings["orphan_files"].metrics["orphan_files"] == 1
    assert findings["partition_skew"].status == WARN and findings["partition_skew"].metrics["skew_ratio"] == 50
    assert findings["manifest_count"].status == WARN and findings["manifest_count"].metrics["manifests"] == 40
    # 40 snapshots, all younger than the table's one-hour retention: nothing to expire yet.
    assert findings["snapshot_retention"].status == OK


def test_snapshot_retention_on_a_real_table(warehouse):
    root, catalog = warehouse
    table = catalog.create_table(
        "demo.short_retention",
        schema=demo.SCHEMA,
        properties={"history.expire.max-snapshot-age-ms": "1"},
    )
    for i in range(3):
        table.append(demo.batch(f"r{i}", {"north": 2}))
    time.sleep(0.05)
    finding = by_check(run_all(collect(catalog.load_table("demo.short_retention"), "x"), Thresholds()))
    assert finding["snapshot_retention"].status == WARN
    assert finding["snapshot_retention"].metrics["expirable_snapshots"] == 2  # the newest is always kept
    assert finding["partition_skew"].status == SKIPPED  # unpartitioned


def test_a_recent_unreferenced_file_is_not_called_an_orphan(warehouse):
    _, catalog = warehouse
    table = catalog.load_table("demo.healthy_orders")
    in_flight = Path(table.location().removeprefix("file://")) / "data" / "region=north" / "in-flight.parquet"
    in_flight.write_bytes(b"a write in progress")
    try:
        f = by_check(run_all(collect(table, "demo.healthy_orders"), Thresholds()))["orphan_files"]
        assert f.status == OK and f.metrics["recent_unreferenced_files_ignored"] == 1
    finally:
        in_flight.unlink()


def test_cli_with_the_demo_config(warehouse, tmp_path, capsys, monkeypatch):
    root, _ = warehouse
    config = tmp_path / "doctor.yml"
    config.write_text(
        "catalog:\n  name: demo\n  properties:\n    type: sql\n"
        "    uri: sqlite:///${DEMO_ROOT}/catalog.db\n    warehouse: file://${DEMO_ROOT}\n"
        "tables: [demo.healthy_orders, demo.unhealthy_events]\n"
    )
    monkeypatch.setenv("DEMO_ROOT", str(root))
    out = tmp_path / "report.json"

    assert main(["check", "--config", str(config), "--format", "json", "--output", str(out)]) == 1
    report = json.loads(out.read_text())
    assert report["status"] == FAIL
    assert {f["check"]: f["status"] for f in report["tables"]["demo.healthy_orders"]}["small_files"] == OK

    capsys.readouterr()
    assert main(["check", "--config", str(config), "--table", "demo.healthy_orders"]) == 0
    assert "Iceberg table doctor: ✅ ok" in capsys.readouterr().out
    assert main(["check", "--config", str(config), "--fail-on", "never"]) == 0
    assert main(["check", "--config", str(config), "--table", "demo.healthy_orders", "--fail-on", "warn"]) == 0


def test_cli_reports_config_and_table_errors_plainly(warehouse, tmp_path, capsys, monkeypatch):
    root, _ = warehouse
    config = tmp_path / "doctor.yml"
    config.write_text("catalog:\n  name: demo\n  properties:\n    type: sql\n    uri: sqlite:///${MISSING_VAR}/c.db\n")
    monkeypatch.delenv("MISSING_VAR", raising=False)
    assert main(["check", "--config", str(config), "--table", "x.y"]) == 2
    assert "MISSING_VAR" in capsys.readouterr().err

    config.write_text(f"catalog:\n  name: demo\n  properties:\n    type: sql\n    uri: sqlite:///{root}/catalog.db\n")
    assert main(["check", "--config", str(config), "--table", "demo.no_such_table"]) == 2
    assert "NoSuchTable" in capsys.readouterr().err
    assert main(["check", "--config", str(config)]) == 2  # no tables given


def test_the_doctor_changes_nothing(warehouse):
    root, catalog = warehouse
    before = {p: p.stat().st_mtime_ns for p in Path(root).rglob("*") if p.is_file() and p.suffix != ".db"}
    metadata = catalog.load_table("demo.unhealthy_events").metadata_location
    run_all(collect(catalog.load_table("demo.unhealthy_events"), "x"), Thresholds())
    after = {p: p.stat().st_mtime_ns for p in Path(root).rglob("*") if p.is_file() and p.suffix != ".db"}
    assert before == after
    assert catalog.load_table("demo.unhealthy_events").metadata_location == metadata
    assert os.path.exists(metadata.removeprefix("file://"))
