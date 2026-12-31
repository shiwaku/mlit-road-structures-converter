"""検査済み版だけを再集計する。変換キャッシュやネットワークは使用しない。"""

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from . import ALL, KINDS, ROOT, Problem, digest, quiet, save_json, timestamp
from .pipeline import last

RATINGS = ["I", "II", "III", "IV", "unknown"]
HEADERS = ["判定Ⅰ", "判定Ⅱ", "判定Ⅲ", "判定Ⅳ", "判定保留"]
COLUMNS = [
    "dataset",
    "pref_code",
    "uid",
    "inspection_count",
    "inspection_year",
    "rating",
    "lon",
    "lat",
    "position_source",
    "facility_id",
    "built_year",
    "manager",
    "route",
    "municipality_jis",
    "municipality_code_status",
    "coordinate_disagreement",
    "dpf_id",
    "name",
    "manager_class",
    "manager_code",
    "length_m",
    "width_m",
    "record_key",
    "action_code",
]


def csv_table(path, headers, rows):
    temp = path.with_suffix(".csv.tmp")
    with temp.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows)
    temp.replace(path)


def rates(c):
    rated = sum(c[k] for k in RATINGS[:4])
    return [
        *(c[k] for k in RATINGS),
        rated,
        round(100 * (c["III"] + c["IV"]) / rated, 2) if rated else "",
    ]


def safe_cell(value):
    """CSVを表計算ソフトで開いた場合の数式解釈を抑える。原値はParquetに残す。"""
    s = value or ""
    return "'" + s if s.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")) else s


def details(table):
    columns = ["dataset", "uid", "record_key", "seq", "inspection_year", "rating", "action_code"]
    for batch in table.iter_batches(columns=columns, batch_size=8192, use_threads=False):
        yield from zip(*(batch[k].to_pylist() for k in columns), strict=True)


def match_observations(rows, key, n, representative):
    """出力順を利用し、施設1件分ずつ2表のキー、明細連番、代表値を照合する。"""
    if n < 0:
        raise Problem("点検明細件数が負です。")
    chosen = None
    latest_year = 0
    for seq in range(1, n + 1):
        obs = next(rows, None)
        if obs is None or obs[:3] != key or obs[3] != seq:
            raise Problem("施設と点検明細の対応または連番が不正です。")
        year = obs[4] or 0
        if n == 1 or year > latest_year:
            latest_year = year
            chosen = obs[4:]
        elif year == latest_year:
            chosen = None
    if (chosen or (None, None, None)) != representative:
        raise Problem("点検明細と施設の代表点検値が一致しません。")


def inspect_result(base):
    import pyarrow.parquet as pq

    pa = pq.ParquetFile(base / "facilities.parquet")
    if not set(COLUMNS) <= set(pa.schema_arrow.names):
        raise Problem("市区町村コードの検査列を含む版が必要です。buildで再出力してください。")
    totals = defaultdict(Counter)
    regional = defaultdict(Counter)
    years = defaultdict(Counter)
    managers = defaultdict(Counter)
    pa_names = set()
    rows = details(pq.ParquetFile(base / "inspections.parquet"))
    for batch in pa.iter_batches(batch_size=8192, columns=COLUMNS, use_threads=False):
        for (
            ds,
            pref,
            uid,
            n,
            yr,
            rating,
            x,
            y,
            loc,
            fid,
            built,
            manager,
            route,
            jis,
            stat,
            conflict,
            dpf_id,
            name,
            manager_class,
            manager_code,
            length,
            width,
            record_key,
            action_code,
        ) in zip(*(col.to_pylist() for col in batch.columns), strict=True):
            if ds not in ALL or not 0 <= uid < 2**52 or rating not in (1, 2, 3, 4, None):
                raise Problem("施設種別、地図ID、判定区分に想定外の値があります。")
            match_observations(rows, (ds, uid, record_key), n, (yr, rating, action_code))
            pref = pref or "未確認"
            cat = RATINGS[rating - 1] if rating else "unknown"
            if (x is None) != (y is None):
                raise Problem("緯度経度の片方だけが空です。")
            a = totals[ds]
            b = regional[ds, pref]
            c = years[ds, yr or 0]
            d = managers[ds, manager_class or "", manager_code or "", manager or ""]
            pa_names.add(ds)
            for counter in (a, b, c, d):
                counter["records"] += 1
                counter["located"] += x is not None
                counter[cat] += 1
            a["inspections"] += n
            a["missing_id"] += not fid
            a["missing_dpf_id"] += not dpf_id
            a["missing_name"] += not name
            a["with_length"] += length is not None
            a["with_width"] += width is not None
            a["missing_manager"] += not manager
            a["missing_route"] += not route
            a["missing_year"] += yr is None
            a["missing_built"] += built is None
            a["verified_code"] += bool(jis)
            a["zero_padded"] += stat == "padded"
            a["missing_code"] += stat == "missing"
            a["unverified_code"] += stat not in {"padded", "valid", "missing"}
            a["coordinate_conflicts"] += conflict
            a["missing_coordinate"] += loc == "missing"
            a["invalid_coordinate"] += loc == "outside_or_invalid"
    if next(rows, None) is not None:
        raise Problem("施設に対応しない点検明細があります。")
    return totals, regional, years, managers, pa_names


def check_coverage(folder, regional):
    keys = set()
    with (folder / "coverage.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            key = row["dataset"], row["pref_code"]
            if key in keys or key not in regional:
                raise Problem("都道府県集計のキーに過不足があります。")
            keys.add(key)
            ref = regional[key]
            if (
                ref["records"] != int(row["records"])
                or ref["located"] != int(row["located"])
                or any(
                    ref[col] != int(row["rating_" + name])
                    for col, name in zip(RATINGS, ["1", "2", "3", "4", "unknown"], strict=True)
                )
            ):
                raise Problem("都道府県別の件数または判定内訳が一致しません。")
    if set(regional) != keys:
        raise Problem("都道府県集計に未収録行があります。")


def audit(parent):
    folder = last(parent)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    for name in ("facilities.parquet", "inspections.parquet", "coverage.csv", "facilities.pmtiles"):
        if digest(folder / name) != manifest["files"][name]["sha256"]:
            raise Problem("入力ファイルに変更があります。")
    ref = json.loads((ROOT / "config/catalog-20260926.json").read_text(encoding="utf8"))
    old = {x["id"]: x["data_count"] for x in ref["catalog"]["datasets"]}
    totals, regional, years, managers, kinds = inspect_result(folder)
    check_coverage(folder, regional)
    sources = {s["ds"]: s for s in manifest["sources"]}
    if set(sources) != kinds or len(sources) != len(manifest["sources"]):
        raise Problem("テーブル間で対象種別が一致しません。")
    if sum(c["inspections"] for c in totals.values()) != manifest["totals"]["inspections"]:
        raise Problem("点検明細の合計がマニフェストと一致しません。")
    full = manifest["extent"] == "all_seven_source_counts_matched"
    if full and set(ALL) != kinds:
        raise Problem("全国版の対象種別が不足しています。")
    summary = []
    annual = []
    management = []
    for ds in ALL:
        if ds not in kinds:
            continue
        s = sources[ds]
        n = totals[ds]
        if s["n"] != n["records"] or s["located"] != n["located"]:
            raise Problem(f"{ds} の施設または位置の件数が一致しません。")
        if n["missing_coordinate"] + n["invalid_coordinate"] != n["records"] - n["located"]:
            raise Problem("位置欠損の理由と件数が一致しません。")
        if full and (s["source_count"] != n["records"] or s["source"] not in {"arcgis", "graphql"}):
            raise Problem("全国版と取得元の件数が不一致です。")
        ready = sum(
            regional.get((ds, f"{code:02d}"), {}).get("records", 0) > 0 for code in range(1, 48)
        )
        groups = [(key, c) for key, c in managers.items() if key[0] == ds]
        if any(sum(c[k] for _, c in groups) != n[k] for k in ("records", "located", *RATINGS)):
            raise Problem("管理者別の件数が一致しません。")
        label = KINDS[ds[5:]]
        summary.append(
            [
                ds,
                label,
                old[ds] if full else "",
                n["records"],
                n["records"] - old[ds] if full else "",
                n["located"],
                n["missing_coordinate"],
                n["invalid_coordinate"],
                n["coordinate_conflicts"],
                ready,
                n["inspections"],
                *rates(n),
                n["missing_year"],
                n["missing_built"],
                n["missing_id"],
                s["duplicate_facility_ids"],
                n["missing_manager"],
                n["missing_route"],
                n["verified_code"],
                n["zero_padded"],
                n["missing_code"],
                n["unverified_code"],
                n["missing_dpf_id"],
                n["missing_name"],
                n["with_length"],
                n["with_width"],
                len(groups),
            ]
        )
        for (_, kind, code, name), c in sorted(groups):
            management.append(
                [
                    ds,
                    label,
                    safe_cell(kind),
                    safe_cell(code),
                    safe_cell(name),
                    c["records"],
                    c["located"],
                    *rates(c),
                ]
            )
        for kind, year in sorted(years):
            if kind == ds:
                c = years[kind, year]
                annual.append([ds, label, year or "未確認", c["records"], c["located"], *rates(c)])
    destination = parent / "audit" / folder.name
    destination.mkdir(parents=True, exist_ok=True)
    grade_cols = [*HEADERS, "判定Ⅰ〜Ⅳの件数", "判定Ⅲ・Ⅳの割合（%）"]
    csv_table(
        destination / "summary.csv",
        [
            "データセットID",
            "施設種別",
            "保存目録20260926",
            "取得行数",
            "目録との差",
            "位置あり",
            "座標なし",
            "座標範囲外等",
            "座標不一致",
            "収録都道府県数",
            "点検明細行数",
            *grade_cols,
            "点検年度不明",
            "架設建設年不明",
            "施設ID欠損",
            "重複した施設IDの種類数",
            "管理者名欠損",
            "路線名欠損",
            "市区町村コード検査合格",
            "うち先頭ゼロ補正",
            "市区町村コード欠損",
            "市区町村コード要確認",
            "DPF ID欠損",
            "施設名欠損",
            "正の橋長延長あり",
            "正の幅員あり",
            "管理者区分・コード・名称の組数",
        ],
        summary,
    )
    csv_table(
        destination / "by-year.csv",
        ["データセットID", "施設種別", "代表点検年度", "施設レコード数", "位置あり", *grade_cols],
        annual,
    )
    csv_table(
        destination / "by-manager.csv",
        [
            "データセットID",
            "施設種別",
            "管理者区分",
            "管理者コード",
            "管理者名",
            "施設レコード数",
            "位置あり",
            *grade_cols,
        ],
        management,
    )
    save_json(
        destination / "checks.json",
        dict(
            checked=timestamp(),
            source=folder.name,
            extent=manifest["extent"],
            manifest_sha256=digest(folder / "manifest.json"),
            by_dataset={ds: dict(n) for ds, n in totals.items()},
            note="年度は施設行の代表点検年度。判定Ⅰ〜Ⅳを分母に使用。年度ごとの全点検実績ではない。",
        ),
    )
    return destination


def main():
    quiet()
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "base",
        nargs="?",
        type=Path,
        default=ROOT / "out/arcgis-current-full/all",
        help="latest.jsonのある出力先",
    )
    args = p.parse_args()
    try:
        print("集計先", audit(args.base))
    except (Problem, FileNotFoundError, KeyError, ValueError) as exc:
        print(
            "検査中断",
            str(exc)
            if isinstance(exc, Problem)
            else "検査済みの版とファイル一式を確認してください。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
