#!/usr/bin/env python3
"""Build a local Iceberg warehouse with one healthy and one unhealthy table, for the demo and CI.

Both are real Iceberg tables (Parquet data, manifests, snapshots) written by PyIceberg to a SQLite
catalog on the local disk. The unhealthy one is made the way tables really go wrong: many small
commits, one busy partition, no snapshot expiry, and a file left behind by a failed write.

  python examples/make_demo_warehouse.py demo-warehouse
  iceberg-doctor check --config examples/demo.yml
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pyarrow as pa
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import LongType, NestedField, StringType

SCHEMA = Schema(
    NestedField(1, "event_id", StringType(), required=False),
    NestedField(2, "region", StringType(), required=False),
    NestedField(3, "amount_pence", LongType(), required=False),
)
SPEC = PartitionSpec(PartitionField(source_id=2, field_id=1000, transform=IdentityTransform(), name="region"))
DAY_SECONDS = 24 * 60 * 60


def batch(prefix: str, regions: dict[str, int]) -> pa.Table:
    rows = [(f"{prefix}-{r}-{i}", r, 100 + i) for r, n in regions.items() for i in range(n)]
    return pa.table(
        {
            "event_id": [r[0] for r in rows],
            "region": [r[1] for r in rows],
            "amount_pence": [r[2] for r in rows],
        }
    )


def build(root: Path) -> SqlCatalog:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    catalog = SqlCatalog("demo", uri=f"sqlite:///{root}/catalog.db", warehouse=f"file://{root}")
    if ("demo",) not in catalog.list_namespaces():
        catalog.create_namespace("demo")

    # Healthy: one well-sized commit, an even spread across regions, default retention.
    if not catalog.table_exists("demo.healthy_orders"):
        healthy = catalog.create_table("demo.healthy_orders", schema=SCHEMA, partition_spec=SPEC)
        healthy.append(batch("h", {"north": 400, "south": 380, "east": 410, "west": 390}))

    # Unhealthy: 40 tiny commits, nearly everything in one region, retention set to one hour but never run.
    if not catalog.table_exists("demo.unhealthy_events"):
        sick = catalog.create_table(
            "demo.unhealthy_events",
            schema=SCHEMA,
            partition_spec=SPEC,
            properties={
                "history.expire.max-snapshot-age-ms": str(60 * 60 * 1000),
                "commit.manifest.min-count-to-merge": "20",
            },
        )
        for i in range(40):
            sick.append(batch(f"u{i}", {"north": 50, "south": 1, "east": 1, "west": 1}))
        # A data file left behind by a write that never committed, last touched ten days ago.
        orphan = Path(sick.location().removeprefix("file://")) / "data" / "region=north" / "abandoned-write.parquet"
        orphan.write_bytes(b"left over by a failed write")
        ten_days_ago = time.time() - 10 * DAY_SECONDS
        os.utime(orphan, (ten_days_ago, ten_days_ago))
    return catalog


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "demo-warehouse")
    build(target)
    print(f"Demo warehouse ready in {target.resolve()}")
