# ADR 0003: Call a file an orphan only when no snapshot uses it and it is old enough

Status: Accepted

## Context

An orphan file is a file in the table's location that no snapshot references. They come from failed or cancelled writes and from manual copies, and they cost storage forever. But a file written by a commit that is still in progress also looks unreferenced, until the commit lands. Calling it an orphan, and acting on that, can corrupt the table.

## Decision

- The doctor lists every file under the table location with PyArrow's file systems, and compares the data folder against every data and delete file referenced by any snapshot (`inspect.all_files()`), not just the current one, so files that only time travel uses are not called orphans.
- A file is an orphan only if it is also older than `orphan_min_age_days` (3 days, Iceberg's own default). Newer unreferenced files are counted and reported as ignored.
- Only the data folder is checked. Old metadata files are governed by `write.metadata.delete-after-commit.enabled` and `write.metadata.previous-versions-max`, a separate concern.
- If the storage cannot be listed (permissions, an unsupported scheme), the check is skipped and says why.
- Paths are compared after normalising `file:`, `file://` and plain local paths.

## Consequences

- Listing a large table location can be slow and needs list permission on the bucket. `--no-list-storage` skips the check.
- Object stores and other URI schemes are handled by PyArrow's file systems; only the local file system is tested (see the README).
