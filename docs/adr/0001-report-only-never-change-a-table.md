# ADR 0001: Report only, never change a table

Status: Accepted

## Context

Every fault this tool finds has a fix that rewrites or deletes something: compaction rewrites data files, snapshot expiry deletes metadata and data, orphan removal deletes files, manifest rewrites replace metadata. Each of those can lose data when it runs at the wrong time or with the wrong settings. The Iceberg maintenance guide warns that removing orphan files with a retention shorter than a running write "might corrupt the table".

A checking tool runs often, in CI and on schedules, often with broad read access. It should be safe to run anywhere, at any time, by anyone who can read the table.

## Decision

The doctor only reads. It loads table metadata through PyIceberg and lists files in the table's storage location. It never commits to the catalog and never writes, moves or deletes a file. Each finding says what to run instead, with the standard Spark procedure, and leaves the decision to the table's owner.

## Consequences

- The tool needs read access only: catalog read, and list and read on the table location for the orphan check.
- Running it cannot change a table. A test checks that no file's modification time and no metadata location changes during a run.
- Fixes are a separate, deliberate step, run by the table's owner with the engine they already use.
