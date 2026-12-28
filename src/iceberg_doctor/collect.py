"""Read what the checks need from a live Iceberg table. Read-only: nothing here writes (ADR 0001)."""

from __future__ import annotations

import time
from urllib.parse import urlparse

from .checks import _normalise
from .model import DataFile, Snapshot, StoredFile, TableStats

CONTENT = {0: "data", 1: "position-deletes", 2: "equality-deletes"}


def _partition_key(partition: object) -> str:
    if isinstance(partition, dict):
        return ", ".join(f"{k}={v}" for k, v in sorted(partition.items()))
    return str(partition)


def list_storage(location: str) -> list[StoredFile] | None:
    """List every file under the table location with pyarrow's filesystems. None if it cannot be listed."""
    from pyarrow import fs

    try:
        filesystem, root = fs.FileSystem.from_uri(location)
        infos = filesystem.get_file_info(fs.FileSelector(root, recursive=True, allow_not_found=True))
    except Exception:  # noqa: BLE001 - no permission or unsupported scheme: report the check as skipped
        return None
    scheme = urlparse(location).scheme
    files = []
    for info in infos:
        if info.type != fs.FileType.File:
            continue
        path = info.path if scheme in ("", "file") else f"{scheme}://{info.path}"
        modified = int(info.mtime.timestamp() * 1000) if info.mtime else 0
        files.append(StoredFile(path=_normalise(path), size_bytes=info.size or 0, modified_ms=modified))
    return files


def collect(table, name: str, now_ms: int | None = None, list_files: bool = True) -> TableStats:
    """Build TableStats from a pyiceberg Table."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    snapshot = table.current_snapshot()
    stats = TableStats(
        name=name,
        location=table.location(),
        now_ms=now_ms,
        properties=dict(table.properties),
        snapshots=[Snapshot(s.snapshot_id, s.timestamp_ms) for s in table.metadata.snapshots],
    )
    if snapshot is None:
        stats.stored_files = list_storage(stats.location) if list_files else None
        return stats

    files = table.inspect.files().select(["content", "file_path", "file_size_in_bytes", "record_count"]).to_pylist()
    stats.current_files = [
        DataFile(
            path=_normalise(f["file_path"]),
            size_bytes=int(f["file_size_in_bytes"]),
            record_count=int(f["record_count"]),
            content=CONTENT.get(f["content"], str(f["content"])),
        )
        for f in files
    ]
    every_file = table.inspect.all_files().select(["file_path"]).to_pylist()
    stats.referenced_paths = {_normalise(f["file_path"]) for f in every_file}
    stats.current_manifest_count = table.inspect.manifests().num_rows
    if table.spec().fields:
        for row in table.inspect.partitions().select(["partition", "record_count"]).to_pylist():
            stats.partition_record_counts[_partition_key(row["partition"])] = int(row["record_count"])
    stats.stored_files = list_storage(stats.location) if list_files else None
    return stats
