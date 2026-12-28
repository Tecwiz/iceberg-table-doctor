"""Plain data that the checks read. Collected from a live table by collect.py, built by hand in tests."""

from __future__ import annotations

from dataclasses import dataclass, field

MIB = 1024 * 1024
DAY_MS = 24 * 60 * 60 * 1000

# Iceberg's own defaults for the table properties the checks read (Iceberg configuration docs).
DEFAULT_MAX_SNAPSHOT_AGE_MS = 5 * DAY_MS  # history.expire.max-snapshot-age-ms
DEFAULT_MIN_SNAPSHOTS_TO_KEEP = 1  # history.expire.min-snapshots-to-keep
DEFAULT_MIN_COUNT_TO_MERGE = 100  # commit.manifest.min-count-to-merge


@dataclass(frozen=True)
class DataFile:
    path: str
    size_bytes: int
    record_count: int
    content: str = "data"  # "data", "position-deletes" or "equality-deletes"


@dataclass(frozen=True)
class StoredFile:
    """A file found by listing the table's storage location."""

    path: str
    size_bytes: int
    modified_ms: int


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: int
    timestamp_ms: int


@dataclass
class TableStats:
    name: str
    location: str
    now_ms: int
    properties: dict[str, str] = field(default_factory=dict)
    current_files: list[DataFile] = field(default_factory=list)
    referenced_paths: set[str] = field(default_factory=set)  # every data or delete file any snapshot uses
    snapshots: list[Snapshot] = field(default_factory=list)
    current_manifest_count: int = 0
    partition_record_counts: dict[str, int] = field(default_factory=dict)  # empty for an unpartitioned table
    stored_files: list[StoredFile] | None = None  # None when the storage could not be listed

    def prop_int(self, key: str, default: int) -> int:
        try:
            return int(self.properties.get(key, default))
        except (TypeError, ValueError):
            return default
