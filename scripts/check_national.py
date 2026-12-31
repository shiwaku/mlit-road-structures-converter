"""標本を種別・都道府県で層化し、独立したデコーダーで全国版のPMTilesを照合する。"""

import argparse
import csv
import gzip
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta, timezone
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


def jst(value):
    dt = datetime.fromisoformat(value)
    return dt.astimezone(timezone(timedelta(hours=9))).isoformat(timespec="seconds")


def table_rows(filename):
    with filename.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def aggregate(base, sample):
    """国交省ArcGISの全国版の件数だけを集計。施設の行や管理者名は転記しない。"""
    latest = json.loads((base / "latest.json").read_text(encoding="utf8"))
    folder = base / latest["directory"]
    audit = base / "audit" / folder.name
    raw = (folder / "manifest.json").read_bytes()
    m = json.loads(raw)
    checks = json.loads((audit / "checks.json").read_text(encoding="utf8"))
    if not (
        hashlib.sha256(raw).hexdigest() == latest["manifest_sha256"] == checks["manifest_sha256"]
        and m["extent"] == "all_seven_source_counts_matched"
        and len(m["sources"]) == 7
        and m["totals"]["located"] == sample["located"]
    ):
        raise ValueError("全国7種の検査結果と集計対象の版を確認してください。")
    recap = {r["データセットID"]: r for r in table_rows(audit / "summary.csv")}
    years = table_rows(audit / "by-year.csv")
    sources = {}
    prefix = "https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/"
    for s in m["sources"]:
        ds = s["ds"]
        row = recap[ds]
        if not (
            re.fullmatch("rsdb_[a-z_]+", ds)
            and s["source"] == "arcgis"
            and re.fullmatch(re.escape(prefix + ds + "/FeatureServer/") + "[0-9]+", s["url"])
            and re.fullmatch("[a-f0-9]{32}", s.get("item_id") or "")
            and s["source_count"] == s["n"] == int(row["取得行数"])
            and s["located"] == int(row["位置あり"])
            and s.get("version")
        ):
            raise ValueError("ArcGISの原典・版・照合件数を確認してください。")
        known = [
            int(r["代表点検年度"])
            for r in years
            if r["データセットID"] == ds and r["代表点検年度"].isdigit()
        ]
        counts = {k: int(v) for k, v in checks["by_dataset"][ds].items()}
        for grade in ("I", "II", "III", "IV", "unknown"):
            counts.setdefault(grade, 0)
        sources[ds] = dict(
            source_url=s["url"],
            arcgis_item=s["item_id"],
            edited=jst(datetime.fromtimestamp(s["version"] / 1000, UTC).isoformat()),
            started=jst(s["started"]),
            completed=jst(s["updated"]),
            pages=s["pages"],
            source_count=s["source_count"],
            previous_catalog=int(row["保存目録20260926"]),
            duplicate_facility_id_groups=s["duplicate_facility_ids"],
            prefectures=int(row["収録都道府県数"]),
            manager_groups=int(row["管理者区分・コード・名称の組数"]),
            year_range=[min(known), max(known)] if known else None,
            **counts,
        )
        if repair := s.get("installation_year_check"):
            matched = int(repair["matched"])
            changed = int(repair["changed"])
            valid = int(repair["valid_years"])
            if not (
                ds == "rsdb_overhead_signage"
                and matched == s["n"]
                and 0 <= changed <= matched
                and 0 <= valid <= matched
                and matched - valid == counts["missing_built"]
            ):
                raise ValueError("設置年度の補完記録と施設表の集計が一致しません。")
            sources[ds]["installation_year_check"] = dict(
                completed=jst(repair["completed"]),
                matched=matched,
                changed=changed,
                valid_years=valid,
                unknown_years=matched - valid,
            )
    if len(sources) != 7 or set(sources) != set(sample["matched_by_dataset"]):
        raise ValueError("全種別の標本がそろいません。")
    return dict(
        source=m["source_notice"],
        notice=m["api_notice"],
        extent=m["extent"],
        generated=jst(m["generated"]),
        checked=jst(checks["checked"]),
        datasets=sources,
        totals={k: int(v) for k, v in m["totals"].items() if k != "bbox"},
        coverage_rows=len(table_rows(folder / "coverage.csv")),
        by_year_rows=len(years),
        by_manager_rows=len(table_rows(audit / "by-manager.csv")),
        output_bytes={k: v["bytes"] for k, v in m["files"].items()},
        tiles=m["tiles"],
        independent_check=sample,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("base", type=Path, help="latest.jsonのある出力先")
    p.add_argument("--report", type=Path, help="rsdb.audit 実行後の集計結果を新規JSONに出力")
    args = p.parse_args()
    sample = check(args.base)
    if args.report:
        record = aggregate(args.base, sample)
        with args.report.open("x", encoding="utf8", newline="\n") as dest:
            dest.write(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(sample, indent=2, ensure_ascii=False))
