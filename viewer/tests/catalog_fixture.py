"""Create a small, real Parquet and PMTiles pair for offline browser tests."""

import base64
import io
import json
import struct
import sys
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from rsdb import ALL, CREDIT, NOTICE, tiles

KEYS = [
    "dataset",
    "name",
    "route",
    "manager",
    "pref_name",
    "municipality",
    "built_year",
    "inspection_year",
    "rating",
]
STEM = "jp-mlit-road-structures"
BBOX = [135.15, 34.65, 139.81, 35.69]


def generate():
    rows = []
    points = defaultdict(list)
    for i in range(55):
        # Two disjoint row groups. One point is missing in each group.
        tokyo = i < 44
        lon = round(139.791 + i * 0.00035, 7) if tokyo else 135.15 + (i - 44) / 1000
        lat = 35.6675 if tokyo else 34.65
        if i in (43, 54):
            lon = lat = None
        item = {
            "row_id": i + 1,
            "dataset": ALL[i % 7],
            "name": "試験施設" + str(i),
            "kana": "シケンシセツ" + str(i),
            "route": "テスト道路１号",
            "manager": "試験管理者",
            "pref_name": "東京都" if tokyo else "兵庫県",
            "municipality": "中央区" if tokyo else "神戸市",
            "built_year": 1977,
            "inspection_year": 2025,
            "rating": (i % 5) or None,
            "bbox": dict(xmin=lon, ymin=lat, xmax=lon, ymax=lat) if lon else None,
            "geometry": struct.pack("<BIdd", 1, 1, lon, lat) if lon else None,
        }
        rows.append(item)
        if lon is None:
            continue
        for z in range(9, 13):
            x, y = tiles.project(lon, lat, z)
            h = zxy_to_tileid(z, x // tiles.EXTENT, y // tiles.EXTENT)
            points[h].append((i + 1, x % tiles.EXTENT, y % tiles.EXTENT, [item[k] for k in KEYS]))
    table = pa.Table.from_pylist(rows)
    for name, dtype in [
        ("built_year", pa.int16()),
        ("inspection_year", pa.int16()),
        ("rating", pa.int8()),
    ]:
        table = table.set_column(table.column_names.index(name), name, table[name].cast(dtype))
    table = table.replace_schema_metadata(
        {
            "snapshot": "2026-12-31",
            "source": CREDIT,
            "notice": NOTICE,
            "geo": json.dumps(
                {
                    "version": "1.1.0",
                    "primary_column": "geometry",
                    "columns": {
                        "geometry": {"encoding": "WKB", "geometry_types": ["Point"], "bbox": BBOX}
                    },
                }
            ),
        }
    )
    parquet = io.BytesIO()
    pq.write_table(table, parquet, row_group_size=44, compression="zstd")
    archive = io.BytesIO()
    writer = Writer(archive)
    for h, features in sorted(points.items()):
        writer.write_tile(h, tiles.encode_tile("facilities", KEYS, features))
    writer.finalize(
        {
            "tile_type": TileType.MVT,
            "tile_compression": Compression.GZIP,
            **{
                key + "_e7": round(v * 1e7)
                for key, v in zip(["min_lon", "min_lat", "max_lon", "max_lat"], BBOX, strict=True)
            },
        },
        {"vector_layers": [{"id": "facilities", "minzoom": 9, "maxzoom": 12}]},
    )
    assets = {}
    files = {}
    for name, key, mime, buf in [
        ("parquet", STEM, "application/vnd.apache.parquet", parquet),
        ("pmtiles", STEM + "-tiles", "application/vnd.pmtiles", archive),
    ]:
        b = buf.getvalue()
        assets[key] = {"href": "./" + STEM + "." + name, "file:size": len(b), "type": mime}
        files[name] = base64.b64encode(b).decode()
    return {
        **files,
        "doc": {
            "type": "Collection",
            "id": "jp-mlit/road-structures",
            "table:row_count": len(rows),
            "extent": {"spatial": {"bbox": [BBOX]}},
            "assets": assets,
        },
    }


if __name__ == "__main__":
    print(json.dumps(generate()))
