"""小規模の実データ標本を独立したMVTデコーダーで全件照合する。全国一括には使用しない。"""

import argparse
import gzip
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import mapbox_vector_tile
import pyarrow.parquet as pq
from pmtiles.reader import MmapSource, all_tiles
from shapely import from_wkb


def check(base):
    path = base / json.loads((base / "latest.json").read_text(encoding="utf8"))["directory"]
    pf = pq.ParquetFile(path / "facilities.parquet")
    if pf.metadata.num_rows > 10000:
        raise ValueError(
            "この追加検査は1万行以下の標本専用です。全国版では rsdb verify を使用してください。"
        )
    table = pf.read(use_threads=False)
    geom = {}
    for row in table.to_pylist():
        if row["geometry"] is None:
            continue
        g = from_wkb(row["geometry"])
        if g.geom_type != "Point" or (g.x, g.y) != (row["lon"], row["lat"]):
            raise ValueError("WKBの位置不一致")
        geom[row["uid"]] = row
    seen = defaultdict(set)
    totals = Counter()
    with (path / "facilities.pmtiles").open("rb") as f:
        for (z, x, y), tile in all_tiles(MmapSource(f)):
            data = mapbox_vector_tile.decode(
                gzip.decompress(tile), default_options={"y_coord_down": True}
            )
            if z < 9:
                totals[z] += sum(feat["properties"]["n"] for feat in data["summary"]["features"])
            else:
                for feat in data["facilities"]["features"]:
                    uid = feat["id"]
                    row = geom[uid]
                    u, v = feat["geometry"]["coordinates"]
                    n = 4096 << z
                    px = int((row["lon"] + 180) / 360 * n)
                    py = int((1 - math.asinh(math.tan(math.radians(row["lat"]))) / math.pi) * n / 2)
                    if (x * 4096 + u, y * 4096 + v) != (px, py):
                        raise ValueError("投影座標の不一致")
                    if uid in seen[z]:
                        raise ValueError("同じズームに重複")
                    seen[z].add(uid)
                    for k in (
                        "name",
                        "dataset",
                        "facility_id",
                        "rating",
                        "built_year",
                        "inspection_year",
                    ):
                        if feat["properties"].get(k) != row[k]:
                            raise ValueError("属性の不一致")
                    totals[z] += 1
    if (
        not seen
        or set(totals) != set(range(4, max(seen) + 1))
        or any(v != len(geom) for v in totals.values())
        or any(v != set(geom) for v in seen.values())
    ):
        raise ValueError("件数または識別子の不一致")
    print(base.name, dict(sorted(totals.items())))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path, help="latest.jsonのある標本ディレクトリ")
    check(p.parse_args().base)
