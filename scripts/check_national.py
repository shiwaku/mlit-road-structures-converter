"""標本を種別・都道府県で層化し、独立したデコーダーで全国版のPMTilesを照合する。"""

import argparse
import gzip
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import mapbox_vector_tile
import pyarrow.parquet as pq
from pmtiles.reader import MmapSource, Reader, all_tiles
from shapely import from_wkb

ATTRS = (
    "dataset",
    "category",
    "name",
    "facility_id",
    "route",
    "manager",
    "pref_code",
    "municipality",
    "municipality_jis",
    "rating",
    "inspection_year",
    "built_year",
    "action_code",
)


def select_rows(table):
    """位置ありの全行を集計し、各層で最初の1件を保持する。"""
    attrs = [k for k in ATTRS if k in table.schema_arrow.names]
    columns = [*attrs, "geometry", "lon", "lat", "uid"]
    expected = Counter()
    rows = {}
    for batch in table.iter_batches(columns=columns, batch_size=8192, use_threads=False):
        iterator = (batch[k].to_pylist() for k in ("dataset", "pref_code", "lon", "rating"))
        for i, (ds, pref, lon, rating) in enumerate(zip(*iterator, strict=True)):
            if lon is None:
                continue
            expected["n"] += 1
            expected[ds.removeprefix("rsdb_")] += 1
            expected["rated"] += rating is not None
            expected["iii"] += rating == 3
            expected["iv"] += rating == 4
            if (ds, pref) not in rows:
                row = {k: batch[k][i].as_py() for k in columns}
                g = from_wkb(row["geometry"])
                if g.geom_type != "Point" or (g.x, g.y) != (lon, row["lat"]):
                    raise ValueError("標本のWKBが位置列と一致しません。")
                rows[ds, pref] = row
    if not rows:
        raise ValueError("位置ありの標本がありません。")
    return attrs, expected, rows


def decode(payload, layer):
    return mapbox_vector_tile.decode(
        gzip.decompress(payload), default_options={"y_coord_down": True}
    )[layer]["features"]


def check(base):
    path = base / json.loads((base / "latest.json").read_text(encoding="utf8"))["directory"]
    table = pq.ParquetFile(path / "facilities.parquet")
    attrs, expected, rows = select_rows(table)
    with (path / "facilities.pmtiles").open("rb") as stream:
        src = MmapSource(stream)
        reader = Reader(src)
        header = reader.header()
        summaries = defaultdict(Counter)
        for (z, _, _), payload in all_tiles(src):
            if z >= 9:
                break
            for feature in decode(payload, "summary"):
                summaries[z].update(feature["properties"])
        if set(summaries) != set(range(4, 9)) or any(c != expected for c in summaries.values()):
            raise ValueError("z4〜8の施設種別・判定集計に不一致があります。")
        z = header["max_zoom"]
        if z < 9:
            raise ValueError("施設点のズームがありません。")
        groups = defaultdict(dict)
        for row in rows.values():
            scale = 4096 << z
            px = int((row["lon"] + 180) / 360 * scale)
            py = int((1 - math.asinh(math.tan(math.radians(row["lat"]))) / math.pi) * scale / 2)
            groups[px // 4096, py // 4096][row["uid"]] = (row, [px % 4096, py % 4096])
        seen = set()
        for (x, y), wanted in groups.items():
            payload = reader.get(z, x, y)
            if payload is None:
                raise ValueError("標本位置のタイルがありません。")
            for feature in decode(payload, "facilities"):
                uid = feature["id"]
                if uid not in wanted:
                    continue
                row, position = wanted[uid]
                if uid in seen or feature["geometry"]["coordinates"] != position:
                    raise ValueError("標本の位置不一致または重複があります。")
                if any(feature["properties"].get(k) != row[k] for k in attrs):
                    raise ValueError("標本の属性が一致しません。")
                seen.add(uid)
        if len(seen) != len(rows):
            raise ValueError("標本の一部がタイルにありません。")
    return dict(
        summary_zooms=sorted(summaries),
        located=expected["n"],
        detail_zoom=z,
        sample_tiles=len(groups),
        matched=len(seen),
        matched_by_dataset=dict(Counter(ds for ds, _ in rows)),
        properties=attrs,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path, help="latest.jsonのある出力先")
    print(json.dumps(check(p.parse_args().base), indent=2, ensure_ascii=False))
