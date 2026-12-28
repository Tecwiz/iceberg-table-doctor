"""Rule tests: every check, every verdict, on hand-built table states."""

import pytest

from iceberg_doctor.checks import (
    FAIL,
    OK,
    SKIPPED,
    WARN,
    Thresholds,
    check_manifest_count,
    check_orphan_files,
    check_partition_skew,
    check_small_files,
    check_snapshot_retention,
    run_all,
    worst,
)
from iceberg_doctor.model import DAY_MS, MIB, DataFile, Snapshot, StoredFile, TableStats

NOW = 1_800_000_000_000
T = Thresholds()


def stats(**kwargs) -> TableStats:
    base = {"name": "db.t", "location": "file:///wh/db/t", "now_ms": NOW}
    return TableStats(**{**base, **kwargs})


def files(sizes_mb):
    return [DataFile(f"/wh/db/t/data/f{i}.parquet", int(mb * MIB), 100) for i, mb in enumerate(sizes_mb)]


# Small files


@pytest.mark.parametrize(
    ("sizes", "status"),
    [
        ([128] * 20, OK),
        ([1] * 5 + [128] * 5, OK),  # half small, but fewer than the minimum count
        ([1] * 10 + [128] * 30, WARN),  # 25% small
        ([1] * 20 + [128] * 20, FAIL),  # 50% small
        ([0.01] * 500, FAIL),
    ],
)
def test_small_files(sizes, status):
    assert check_small_files(stats(current_files=files(sizes)), T).status == status


def test_small_files_ignores_delete_files_and_skips_an_empty_table():
    deletes = [DataFile(f"/d{i}", 10, 1, content="position-deletes") for i in range(50)]
    assert check_small_files(stats(current_files=deletes), T).status == SKIPPED
    assert check_small_files(stats(), T).status == SKIPPED


def test_small_file_size_is_configurable():
    f = check_small_files(stats(current_files=files([100] * 20)), Thresholds(small_file_mb=256))
    assert f.status == FAIL and f.metrics["small_files"] == 20


# Snapshot retention


def snaps(*ages_days):
    return [Snapshot(i, NOW - int(age * DAY_MS)) for i, age in enumerate(ages_days)]


def test_snapshots_inside_retention_are_ok():
    assert check_snapshot_retention(stats(snapshots=snaps(0, 1, 4.9)), T).status == OK


def test_old_snapshots_warn_with_the_iceberg_default_of_five_days():
    f = check_snapshot_retention(stats(snapshots=snaps(0, 6, 30)), T)
    assert f.status == WARN and f.metrics["expirable_snapshots"] == 2


def test_the_newest_snapshots_are_kept_whatever_their_age():
    assert check_snapshot_retention(stats(snapshots=snaps(40)), T).status == OK
    props = {"history.expire.min-snapshots-to-keep": "3"}
    assert check_snapshot_retention(stats(snapshots=snaps(10, 20, 30), properties=props), T).status == OK


def test_retention_follows_the_table_property():
    props = {"history.expire.max-snapshot-age-ms": str(30 * DAY_MS)}
    assert check_snapshot_retention(stats(snapshots=snaps(0, 10, 20), properties=props), T).status == OK


def test_many_expirable_snapshots_fail():
    assert check_snapshot_retention(stats(snapshots=snaps(*range(0, 200))), T).status == FAIL


def test_a_bad_property_value_falls_back_to_the_default():
    props = {"history.expire.max-snapshot-age-ms": "five days"}
    assert check_snapshot_retention(stats(snapshots=snaps(0, 6), properties=props), T).status == WARN


# Orphan files


def stored(path, age_days, size=1000):
    return StoredFile(path, size, NOW - int(age_days * DAY_MS))


def test_unreferenced_old_data_files_are_orphans():
    s = stats(
        referenced_paths={"/wh/db/t/data/a.parquet"},
        stored_files=[
            stored("/wh/db/t/data/a.parquet", 10),
            stored("/wh/db/t/data/old-orphan.parquet", 10),
            stored("/wh/db/t/data/recent.parquet", 0.1),
            stored("/wh/db/t/metadata/v1.metadata.json", 10),  # metadata is not checked here
        ],
    )
    f = check_orphan_files(s, T)
    assert f.status == WARN
    assert f.metrics["orphan_files"] == 1 and f.metrics["recent_unreferenced_files_ignored"] == 1


def test_path_spellings_match():
    s = stats(
        location="file:/wh/db/t",
        referenced_paths={"/wh/db/t/data/a.parquet"},
        stored_files=[stored("file:///wh/db/t/data/a.parquet", 10)],
    )
    assert check_orphan_files(s, T).status == OK


def test_many_orphans_fail_and_unlisted_storage_is_skipped():
    many = [stored(f"/wh/db/t/data/x{i}.parquet", 9) for i in range(1000)]
    assert check_orphan_files(stats(stored_files=many), T).status == FAIL
    assert check_orphan_files(stats(stored_files=None), T).status == SKIPPED


# Partition skew


@pytest.mark.parametrize(
    ("counts", "status"),
    [
        ({"a": 100, "b": 110, "c": 90}, OK),
        ({"a": 1000, "b": 100, "c": 90}, WARN),
        ({"a": 100_000, "b": 100, "c": 90}, FAIL),
        ({"a": 1000, "b": 1}, SKIPPED),  # too few partitions
        ({}, SKIPPED),  # unpartitioned
    ],
)
def test_partition_skew(counts, status):
    assert check_partition_skew(stats(partition_record_counts=counts), T).status == status


# Manifest count


def test_manifest_count_uses_the_tables_merge_threshold():
    one = snaps(0)
    assert check_manifest_count(stats(snapshots=one, current_manifest_count=50), T).status == OK
    assert check_manifest_count(stats(snapshots=one, current_manifest_count=150), T).status == WARN
    assert check_manifest_count(stats(snapshots=one, current_manifest_count=1500), T).status == FAIL
    props = {"commit.manifest.min-count-to-merge": "10"}
    assert check_manifest_count(stats(snapshots=one, current_manifest_count=20, properties=props), T).status == WARN
    assert check_manifest_count(stats(), T).status == SKIPPED


# Overall


def test_worst_and_run_all():
    findings = run_all(stats(), T)
    assert len(findings) == 5 and {f.status for f in findings} == {SKIPPED}
    assert worst(findings) == OK and worst([]) == OK
    one_warn = run_all(stats(snapshots=snaps(0, 6)), T)
    assert worst(one_warn) == WARN


def test_unknown_thresholds_are_rejected():
    with pytest.raises(ValueError, match="small_files_mb"):
        Thresholds.from_dict({"small_files_mb": 10})
