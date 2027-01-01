"""Build only mesh counts and a place index for the public map, without facility rows."""

from __future__ import annotations

import argparse
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from catalog import DEFAULT_OUTPUT, KINDS, Catalog

OVERVIEW = Path(__file__).resolve().parent / "src" / "overview.json.gz"
SCALE = 50  # 0.02 degrees per mesh
FIELDS = ["lon", "lat", "dataset", "rating", "pref_name", "municipality"]
PREF = re.compile(r"[一-鿿]{2,3}[都道府県]")
CITY = re.compile(r"[一-鿿々ヶケぁ-んァ-ヶ]{1,14}[市区町村]")


def mesh_counts(table):
    located = table.filter(pc.and_(pc.is_valid(table["lon"]), pc.is_valid(table["lat"])))
    kind = pc.index_in(located["dataset"], value_set=pa.array(KINDS))
    grade = pc.fill_null(located["rating"], 0)
    if kind.null_count or pc.any(pc.or_(pc.less(grade, 0), pc.greater(grade, 4))).as_py():
        raise ValueError("Unknown kind or rating")
    codes = pc.add(pc.multiply(kind, 5), grade).cast(pa.uint8())
    for axis in ["lon", "lat"]:
        cell = pc.floor(pc.multiply(located[axis], SCALE)).cast(pa.int32())
        located = located.append_column("x" if axis == "lon" else "y", cell)

    # Only counts by mesh, kind and grade. The order of source records is discarded.
    groups = located.append_column("code", codes).group_by(["x", "y", "code"], use_threads=False)
    rows = groups.aggregate([("code", "count")])
    counts = defaultdict(list)
    for x, y, code, count in zip(*(col.to_pylist() for col in rows.columns), strict=True):
        counts[(x, y)].append((code, count))
    cells = [
        [x, y, *(value for pair in sorted(groups) for value in pair)]
        for (x, y), groups in sorted(counts.items())
    ]
    # Search suggestions contain administrative names only. Never copy free-form
    # address strings or extrema of actual facility coordinates.
    places = []
    for keys in [["pref_name"], ["pref_name", "municipality"]]:
        result = located.group_by(keys, use_threads=False).aggregate(
            [("x", "min_max"), ("y", "min_max"), ("lon", "count")]
        )
        for row in result.to_pylist():
            if row["lon_count"] < 10 or not PREF.fullmatch(row["pref_name"] or ""):
                continue
            if len(keys) == 2 and not CITY.fullmatch(row["municipality"] or ""):
                continue
            name = "".join(row[key] for key in keys)
            x, y = row["x_min_max"], row["y_min_max"]
            places.append([name, row["lon_count"], x["min"], y["min"], x["max"] + 1, y["max"] + 1])
    return cells, sorted(places)


def build(directory: Path, target: Path):
    cat = Catalog(directory, None)
    if not cat.ready:
        raise ValueError("No verified output")
    manifest = json.loads((cat.directory / "manifest.json").read_bytes())
    sources = manifest["sources"]
    if {s["ds"] for s in sources} != set(KINDS) or any(
        s["source"] != "arcgis" or s["n"] != s["source_count"] for s in sources
    ):
        raise ValueError("Use the complete seven-layer public ArcGIS snapshot.")
    table = pq.read_table(cat.parquet, columns=FIELDS, use_threads=False)
    cells, places = mesh_counts(table)
    total = sum(sum(cell[3::2]) for cell in cells)
    if total != cat.info["located"] or len(table) != cat.info["records"]:
        raise ValueError("Counts do not match")
    payload = {
        "version": 1,
        "generated": cat.info["generated"],
        "records": len(table),
        "located": total,
        "scale": SCALE,
        "cells": cells,
        "places": places,
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    target.write_bytes(gzip.compress(raw, compresslevel=9, mtime=0))
    print(
        f"{len(cells)} cells, {len(places)} places, {total} mapped, {target.stat().st_size} bytes"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT, help="Converter output directory"
    )
    parser.add_argument("--target", type=Path, default=OVERVIEW)
    options = parser.parse_args()
    build(options.output, options.target)
