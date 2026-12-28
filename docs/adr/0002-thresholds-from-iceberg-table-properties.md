# ADR 0002: Take limits from the table's own Iceberg properties, with Iceberg's defaults

Status: Accepted

## Context

"Too many snapshots" or "too many manifests" means nothing without a limit. A tool with its own fixed limits would disagree with the table owner, who has already said what they expect through Iceberg table properties.

## Decision

Where Iceberg has a table property for a limit, the check reads it from the table, and uses Iceberg's documented default when it is not set:

| Check | Table property | Iceberg default |
|---|---|---|
| Snapshot retention | `history.expire.max-snapshot-age-ms` | 5 days |
| Snapshot retention | `history.expire.min-snapshots-to-keep` | 1 |
| Manifest count | `commit.manifest.min-count-to-merge` | 100 |

Where Iceberg has no property, the doctor has a default that the config file can change (`thresholds:`):

| Check | Setting | Default | Why |
|---|---|---|---|
| Small files | `small_file_mb` | 32 MB | Far below Iceberg's 512 MB target file size; files this small mean commits are too frequent or compaction is not running |
| Small files | warn and fail shares | 25% and 50%, once at least 10 files are small | A few small files are normal after a recent commit |
| Orphan files | `orphan_min_age_days` | 3 days | The default of Iceberg's own orphan-removal procedure; newer files may belong to a write in progress |
| Partition skew | warn and fail ratios | largest partition 10 and 100 times the median | Ratios, so they work at any table size; skipped below 3 partitions |

A check that cannot run (an empty table, an unpartitioned table, storage that cannot be listed) reports "skipped", never "ok".

## Consequences

- A team that has tuned its table properties gets verdicts that match its own settings.
- The defaults are judgement calls and are documented here; teams change them in one place.

## Pages checked (December 2026)

- Apache Iceberg, [Configuration](https://iceberg.apache.org/docs/latest/configuration/): `write.target-file-size-bytes` 536870912, `history.expire.max-snapshot-age-ms` 432000000, `history.expire.min-snapshots-to-keep` 1, `commit.manifest.min-count-to-merge` 100, `commit.manifest-merge.enabled` true.
- Apache Iceberg, [Maintenance](https://iceberg.apache.org/docs/latest/maintenance/) and [Spark procedures](https://iceberg.apache.org/docs/latest/spark-procedures/): orphan removal defaults to files older than 3 days; snapshot expiry defaults to 5 days.
- PyIceberg 0.12 source, `pyiceberg/table/__init__.py`: `MANIFEST_MERGE_ENABLED_DEFAULT = False`, so tables written only by PyIceberg build up manifests unless the property is set.
