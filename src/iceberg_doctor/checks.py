"""The five checks. Each one is a pure function of TableStats and Thresholds, so rules decide every
verdict and the tests can build any table state by hand (ADR 0001, ADR 0002)."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from .model import (
    DAY_MS,
    DEFAULT_MAX_SNAPSHOT_AGE_MS,
    DEFAULT_MIN_COUNT_TO_MERGE,
    DEFAULT_MIN_SNAPSHOTS_TO_KEEP,
    MIB,
    TableStats,
)

OK, WARN, FAIL, SKIPPED = "ok", "warn", "fail", "skipped"
SEVERITY_ORDER = {OK: 0, SKIPPED: 0, WARN: 1, FAIL: 2}


@dataclass(frozen=True)
class Thresholds:
    small_file_mb: float = 32
    small_files_warn_share: float = 0.25
    small_files_fail_share: float = 0.5
    small_files_min_count: int = 10
    expirable_snapshots_fail: int = 100
    orphan_min_age_days: float = 3
    orphan_files_fail: int = 1000
    skew_min_partitions: int = 3
    skew_warn_ratio: float = 10
    skew_fail_ratio: float = 100
    manifests_fail_multiplier: int = 10

    @classmethod
    def from_dict(cls, values: dict | None) -> Thresholds:
        values = values or {}
        unknown = set(values) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"Unknown threshold(s): {', '.join(sorted(unknown))}")
        return cls(**values)


@dataclass
class Finding:
    check: str
    status: str
    summary: str
    advice: str = ""
    metrics: dict = field(default_factory=dict)


def _fmt_size(size_bytes: float) -> str:
    if size_bytes < 1024:
        return f"{size_bytes:,.0f} bytes"
    if size_bytes < MIB:
        return f"{size_bytes / 1024:,.1f} KB"
    return f"{size_bytes / MIB:,.1f} MB"


def _fmt_duration(ms: float) -> str:
    for unit, size in (("day", DAY_MS), ("hour", 3_600_000), ("minute", 60_000), ("second", 1000)):
        if ms >= size or unit == "second":
            value = round(ms / size, 1)
            text = f"{value:g}"
            return f"{text} {unit}" + ("" if text == "1" else "s")
    return f"{ms:g} ms"  # pragma: no cover


def _n(count: int, word: str) -> str:
    return f"{count:,} {word}" + ("" if count == 1 else "s")


def check_small_files(stats: TableStats, t: Thresholds) -> Finding:
    data = [f for f in stats.current_files if f.content == "data"]
    if not data:
        return Finding("small_files", SKIPPED, "The table has no data files.")
    limit = t.small_file_mb * MIB
    small = [f for f in data if f.size_bytes < limit]
    share = len(small) / len(data)
    metrics = {
        "data_files": len(data),
        "small_files": len(small),
        "small_share": round(share, 3),
        "average_file_mb": round(statistics.fmean(f.size_bytes for f in data) / MIB, 3),
    }
    summary = (
        f"{len(small)} of {len(data)} data files are under {t.small_file_mb:g} MB "
        f"({share:.0%}); average file size {_fmt_size(statistics.fmean(f.size_bytes for f in data))}."
    )
    advice = (
        "Compact the table: rewrite data files towards write.target-file-size-bytes "
        "(for example Spark `CALL <catalog>.system.rewrite_data_files('<table>')`), and check how often writers commit."
    )
    if len(small) >= t.small_files_min_count and share >= t.small_files_fail_share:
        return Finding("small_files", FAIL, summary, advice, metrics)
    if len(small) >= t.small_files_min_count and share >= t.small_files_warn_share:
        return Finding("small_files", WARN, summary, advice, metrics)
    return Finding("small_files", OK, summary, "", metrics)


def check_snapshot_retention(stats: TableStats, t: Thresholds) -> Finding:
    if not stats.snapshots:
        return Finding("snapshot_retention", SKIPPED, "The table has no snapshots.")
    max_age = stats.prop_int("history.expire.max-snapshot-age-ms", DEFAULT_MAX_SNAPSHOT_AGE_MS)
    keep = max(stats.prop_int("history.expire.min-snapshots-to-keep", DEFAULT_MIN_SNAPSHOTS_TO_KEEP), 1)
    newest_first = sorted(stats.snapshots, key=lambda s: s.timestamp_ms, reverse=True)
    expirable = [s for s in newest_first[keep:] if stats.now_ms - s.timestamp_ms > max_age]
    oldest_days = (stats.now_ms - newest_first[-1].timestamp_ms) / DAY_MS
    metrics = {
        "snapshots": len(stats.snapshots),
        "expirable_snapshots": len(expirable),
        "oldest_snapshot_age_days": round(oldest_days, 2),
        "max_snapshot_age_days": round(max_age / DAY_MS, 3),
        "min_snapshots_to_keep": keep,
    }
    summary = (
        f"{_n(len(stats.snapshots), 'snapshot')}; {len(expirable)} older than the table's retention "
        f"({_fmt_duration(max_age)}, keeping at least {keep}) and could have been expired. "
        f"Oldest is {_fmt_duration(stats.now_ms - newest_first[-1].timestamp_ms)} old."
    )
    advice = (
        "Snapshot expiry is not running, or not often enough. Schedule it, for example Spark "
        "`CALL <catalog>.system.expire_snapshots(table => '<table>')`, so old metadata and the data files only they "
        "reference can be removed."
    )
    if len(expirable) >= t.expirable_snapshots_fail:
        return Finding("snapshot_retention", FAIL, summary, advice, metrics)
    if expirable:
        return Finding("snapshot_retention", WARN, summary, advice, metrics)
    return Finding("snapshot_retention", OK, summary, "", metrics)


def check_orphan_files(stats: TableStats, t: Thresholds) -> Finding:
    if stats.stored_files is None:
        return Finding(
            "orphan_files",
            SKIPPED,
            "The table's storage could not be listed, so orphan files were not checked.",
            "Run with credentials that can list the table location.",
        )
    min_age_ms = t.orphan_min_age_days * DAY_MS
    data_dir = stats.location.rstrip("/") + "/data/"
    unreferenced = [
        f
        for f in stats.stored_files
        if _normalise(f.path).startswith(_normalise(data_dir)) and _normalise(f.path) not in stats.referenced_paths
    ]
    old = [f for f in unreferenced if stats.now_ms - f.modified_ms > min_age_ms]
    recent = len(unreferenced) - len(old)
    metrics = {
        "orphan_files": len(old),
        "orphan_bytes": sum(f.size_bytes for f in old),
        "recent_unreferenced_files_ignored": recent,
        "orphan_min_age_days": t.orphan_min_age_days,
    }
    summary = (
        f"{_n(len(old), 'file')} under the data folder ({_fmt_size(metrics['orphan_bytes'])}) not used by any "
        f"snapshot and older than {t.orphan_min_age_days:g} days."
    )
    if recent:
        summary += f" {_n(recent, 'newer unreferenced file')} ignored: may belong to a write in progress."
    advice = (
        "Remove orphan files with a retention at least as long as your longest write. In Spark, run "
        "`CALL <catalog>.system.remove_orphan_files(table => '<table>', dry_run => true)` to see the list, then "
        "again without dry_run; its default retention is 3 days. A shorter retention can delete files a running "
        "write is about to commit."
    )
    if len(old) >= t.orphan_files_fail:
        return Finding("orphan_files", FAIL, summary, advice, metrics)
    if old:
        return Finding("orphan_files", WARN, summary, advice, metrics)
    return Finding("orphan_files", OK, summary, "", metrics)


def check_partition_skew(stats: TableStats, t: Thresholds) -> Finding:
    counts = [c for c in stats.partition_record_counts.values() if c > 0]
    if len(counts) < t.skew_min_partitions:
        return Finding(
            "partition_skew",
            SKIPPED,
            f"Fewer than {t.skew_min_partitions} non-empty partitions, so skew is not meaningful.",
            metrics={"partitions": len(counts)},
        )
    median = statistics.median(counts)
    biggest = max(counts)
    ratio = biggest / median
    metrics = {
        "partitions": len(counts),
        "largest_partition_records": biggest,
        "median_partition_records": median,
        "skew_ratio": round(ratio, 2),
    }
    summary = (
        f"{len(counts)} partitions; the largest holds {biggest:,} records, {ratio:,.1f} times the median ({median:,g})."
    )
    advice = (
        "One partition is doing most of the work. Review the partition spec: partition on a column with a "
        "more even spread, add a bucket transform, or use a coarser time grain for the busy values."
    )
    if ratio >= t.skew_fail_ratio:
        return Finding("partition_skew", FAIL, summary, advice, metrics)
    if ratio >= t.skew_warn_ratio:
        return Finding("partition_skew", WARN, summary, advice, metrics)
    return Finding("partition_skew", OK, summary, "", metrics)


def check_manifest_count(stats: TableStats, t: Thresholds) -> Finding:
    if not stats.snapshots:
        return Finding("manifest_count", SKIPPED, "The table has no current snapshot.")
    merge_at = stats.prop_int("commit.manifest.min-count-to-merge", DEFAULT_MIN_COUNT_TO_MERGE)
    merge_on = str(stats.properties.get("commit.manifest-merge.enabled", "")).lower()
    count = stats.current_manifest_count
    metrics = {"manifests": count, "min_count_to_merge": merge_at, "manifest_merge_enabled": merge_on or "not set"}
    summary = f"The current snapshot reads {_n(count, 'manifest')} (merging is expected at {merge_at})."
    advice = (
        "Every query plans through these manifests. Rewrite them (for example Spark "
        "`CALL <catalog>.system.rewrite_manifests('<table>')`), and check that commit.manifest-merge.enabled is on "
        "for the engines that write: PyIceberg, for one, leaves it off by default."
    )
    if count > merge_at * t.manifests_fail_multiplier:
        return Finding("manifest_count", FAIL, summary, advice, metrics)
    if count > merge_at:
        return Finding("manifest_count", WARN, summary, advice, metrics)
    return Finding("manifest_count", OK, summary, "", metrics)


ALL_CHECKS = [
    check_small_files,
    check_snapshot_retention,
    check_orphan_files,
    check_partition_skew,
    check_manifest_count,
]


def run_all(stats: TableStats, thresholds: Thresholds) -> list[Finding]:
    return [check(stats, thresholds) for check in ALL_CHECKS]


def worst(findings: list[Finding]) -> str:
    """The overall verdict: fail, then warn, else ok (a skipped check is not a problem)."""
    status = max((f.status for f in findings), key=lambda s: SEVERITY_ORDER[s], default=OK)
    return OK if status == SKIPPED else status


def _normalise(path: str) -> str:
    """Compare paths whatever the scheme spelling: file:/x, file:///x and /x are the same file."""
    for prefix in ("file://", "file:"):
        if path.startswith(prefix):
            return "/" + path[len(prefix) :].lstrip("/")
    return path
