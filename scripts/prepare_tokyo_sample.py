"""参考検証用。公開分析で選別済みの東京23区の橋梁点を、検証時の版に限定して変換。"""

import argparse
import hashlib
import json
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

from pyproj import Transformer

EXPECTED = "c8a690a709d8c113334a73f8ed348bc69c4d1bb829dbe84505ef6d5813ab21dd"


def prepare(source, dest):
    with source.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != EXPECTED:
            raise ValueError("検証対象の版と一致しません。docs/validation.mdを確認してください。")
    transformer = Transformer.from_crs(6677, "OGC:CRS84", always_xy=True)
    with closing(
        sqlite3.connect(source.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        geometry = db.execute(
            "SELECT geometry_type_name,srs_id FROM gpkg_geometry_columns WHERE table_name='final_analysis_gdf'"
        ).fetchone()
        if geometry != ("POINT", 6677):
            raise ValueError("座標系または形状が想定外です。")
        rows = db.execute(
            "SELECT fid,geom,bridge_name,dpf_kasetsu_nendo,dpf_fukuin,dpf_kyouchou FROM final_analysis_gdf ORDER BY fid"
        )
        dest.parent.mkdir(exist_ok=True, parents=True)
        count = 0
        with dest.with_suffix(".tmp").open("w", encoding="utf-8", newline="\n") as out:
            for fid, geom, title, built, width, length in rows:
                # 固定版のGeoPackageBinaryヘッダー、包絡矩形なし、little endian、Point 2Dだけ。
                if len(geom) != 29 or geom[:13] != b"GP\x00\x01" + struct.pack("<IBI", 6677, 1, 1):
                    raise ValueError("想定しないGeoPackage点形式です。")
                x, y = transformer.transform(*struct.unpack("<dd", geom[13:]), errcheck=True)
                if not (139 < x < 141 and 35 < y < 37):
                    raise ValueError("座標変換を確認してください。")
                obj = {
                    "type": "Feature",
                    "id": f"tokyo-sample-{fid}",
                    "properties": {
                        "橋梁名": title,
                        "架設年度": built,
                        "幅員": width,
                        "橋長": length,
                    },
                    "geometry": {"type": "Point", "coordinates": [x, y]},
                }
                out.write(json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n")
                count += 1
        if count != 1226:
            raise ValueError("標本の件数が異なります。")
        dest.with_suffix(".tmp").replace(dest)
        print(f"加工済み標本 {count}件。点検結果と施設IDはこの入力に含まれません。")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("dest", type=Path)
    a = p.parse_args()
    prepare(a.source, a.dest)
