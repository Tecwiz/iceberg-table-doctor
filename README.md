# Iceberg table doctor

Apache Iceberg tables rarely break all at once. They slow down and grow quietly: thousands of tiny files from frequent commits, snapshots nobody expires, files left behind by failed writes, one partition doing all the work, manifests piling up. Queries get slower and storage bills grow long before anyone looks.

The doctor checks a table for those five faults, says how bad each one is, and gives the fix to run. It only reads: it never changes a table ([ADR 0001](docs/adr/0001-report-only-never-change-a-table.md)).

```mermaid
flowchart LR
  C[(Iceberg catalog<br/>REST, Glue, SQL, ...)] -->|metadata via PyIceberg| D[iceberg-doctor]
  S[(Table storage<br/>local, S3, GCS, ADLS)] -->|file listing via PyArrow| D
  D --> R1[Small files]
  D --> R2[Snapshot retention]
  D --> R3[Orphan files]
  D --> R4[Partition skew]
  D --> R5[Manifest count]
  R1 & R2 & R3 & R4 & R5 --> O[Markdown or JSON report<br/>exit code for CI]
```

## What it checks

| Check | Fault | Limit used |
|---|---|---|
| Small files | Most data files are tiny, so every query opens thousands of files | Under 32 MB; warns at 25% of files, fails at 50% |
| Snapshot retention | Snapshots older than the table's retention are still there, so expiry is not running | The table's `history.expire.*` properties, or Iceberg's defaults (5 days, keep 1) |
| Orphan files | Files in the data folder that no snapshot uses, older than 3 days | Iceberg's own 3-day default; newer files are ignored as possibly in flight ([ADR 0003](docs/adr/0003-orphan-files-need-an-age-and-a-listing.md)) |
| Partition skew | One partition holds far more rows than the rest | Largest partition 10 times the median warns, 100 times fails |
| Manifest count | The current snapshot reads more manifests than the table expects to merge at | The table's `commit.manifest.min-count-to-merge`, or Iceberg's default of 100 |

Where Iceberg has a table property for a limit, the doctor uses the table's own setting ([ADR 0002](docs/adr/0002-thresholds-from-iceberg-table-properties.md)). The other limits can be changed in the config file.

## Example

The demo builds two real Iceberg tables on the local disk. The unhealthy one was written by 40 small commits, with almost all rows in one region and a file left behind by a failed write:

```text
### `demo.unhealthy_events`

| Check              | Result    | What was found                                                                    |
|--------------------|-----------|-----------------------------------------------------------------------------------|
| Small files        | ❌ fail    | 160 of 160 data files are under 32 MB (100%); average file size 1.3 KB.           |
| Snapshot retention | ✅ ok      | 40 snapshots; 0 older than the table's retention (1 hour, keeping at least 1) ... |
| Orphan files       | ⚠️ warn    | 1 file under the data folder (27 bytes) not used by any snapshot and older than 3 days. |
| Partition skew     | ⚠️ warn    | 4 partitions; the largest holds 2,000 records, 50.0 times the median (40).        |
| Manifest count     | ⚠️ warn    | The current snapshot reads 40 manifests (merging is expected at 20).              |

What to do
- Small files. Compact the table: rewrite data files towards write.target-file-size-bytes
  (for example Spark `CALL <catalog>.system.rewrite_data_files('<table>')`) ...
```

Snapshot retention is "ok" in the demo because its snapshots are minutes old; the tests cover the failing case on a real table with a short retention.

## Quick start

```bash
pip install "iceberg-table-doctor[sql] @ git+https://github.com/Tecwiz/iceberg-table-doctor"
python examples/make_demo_warehouse.py demo-warehouse       # two real Iceberg tables in ./demo-warehouse
iceberg-doctor check --config examples/demo.yml              # Markdown report; exit code 1 on a failure
iceberg-doctor check --config examples/demo.yml --format json --output report.json
```

For your own catalog, write a config. Catalog properties go straight to PyIceberg's `load_catalog`; `${NAME}` is read from the environment, so secrets stay out of the file:

```yaml
catalog:
  name: lake
  properties:
    type: rest
    uri: ${ICEBERG_REST_URI}
    credential: ${ICEBERG_CLIENT_ID}:${ICEBERG_CLIENT_SECRET}
tables:
  - sales.orders
fail_on: fail          # warn, fail or never
thresholds:
  small_file_mb: 64
```

Install the PyIceberg extras your catalog and storage need, for example `pip install "pyiceberg[glue,s3fs]"`.

## GitHub Action

```yaml
- uses: Tecwiz/iceberg-table-doctor@v0.1.0
  with:
    config: .iceberg-doctor.yml
    fail-on: fail
    pyiceberg-extras: glue,s3fs
  env:
    AWS_REGION: eu-west-2   # plus whatever credentials your catalog needs
```

The report goes to the job summary. Outputs: `status` (ok, warn or fail) and `exit-code`.

## What is tested and what is not

| Part | Status |
|---|---|
| The five rules, every verdict, including skipped cases | Tested: rule tests on hand-built table states |
| Reading real Iceberg tables (Parquet data, manifests, snapshots, partitions, properties) | Tested: tables written by PyIceberg to a local SQLite catalog in every CI run |
| Orphan files on a real table, including ignoring a recent unreferenced file | Tested on the local file system |
| The doctor changes nothing | Tested: file modification times and the metadata location are unchanged after a run |
| The GitHub Action | Tested: CI runs it on the demo warehouse and checks it fails on the unhealthy table |
| REST, Glue, Hive or other catalogs | **Untested.** PyIceberg handles them; this tool uses only its public table API |
| Listing S3, GCS or ADLS for orphan files | **Untested.** PyArrow's file systems handle them; needs list permission |
| Very large tables (millions of files) | **Untested.** Collection reads file metadata into memory |
| Tables with delete files (merge-on-read) | Partly: delete files are excluded from the small-files check and counted as referenced, but no test table has them |

## Repository layout

| Path | What it contains |
|---|---|
| `src/iceberg_doctor/checks.py` | The five rules, pure functions of the collected table state |
| `src/iceberg_doctor/collect.py` | Reads a table through PyIceberg and lists its storage |
| `src/iceberg_doctor/cli.py`, `report.py` | Command line, config, Markdown and JSON reports |
| `examples/` | Demo warehouse builder and config |
| `action.yml` | GitHub Action |
| `docs/adr` | Design decisions |

## Licence

MIT. See [LICENSE](LICENSE).

Author: Kevin Brennan
