"""検査後にだけ新しい出力フォルダを指す。前の検査済み出力は消さない。"""

import json
import re
from datetime import UTC, datetime
from uuid import uuid4

from . import ALL, CREDIT, NOTICE, Problem, digest, save_json, timestamp
from .storage import summary

REQUIRED = ("facilities.parquet", "inspections.parquet", "coverage.csv", "facilities.pmtiles")


def verify(folder):
    from .parquet import verify_parquet
    from .tiles import verify_tiles

    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if set(manifest["files"]) != set(REQUIRED):
        raise Problem("成果物一覧に過不足があります。")
    for name in REQUIRED:
        file = folder / name
        if (
            not file.is_file()
            or file.stat().st_size != manifest["files"][name]["bytes"]
            or digest(file) != manifest["files"][name]["sha256"]
        ):
            raise Problem(f"{name} のサイズまたはSHA-256が不一致です。")
    totals = manifest["totals"]
    if (
        sum(s["n"] for s in manifest["sources"]) != totals["records"]
        or sum(s["located"] for s in manifest["sources"]) != totals["located"]
        or totals["located"] + totals["no_location"] != totals["records"]
    ):
        raise Problem("入出力の施設レコード件数が一致しません。")
    if sum(totals[f"rating_{i}"] for i in (1, 2, 3, 4, "unknown")) != totals["records"]:
        raise Problem("判定別の件数が一致しません。")
    verify_parquet(folder, totals)
    verify_tiles(folder, manifest["tiles"], totals["located"])
    return manifest


def build(db, datasets, base, maxz, report=print):
    from .parquet import export
    from .tiles import write

    sources = [summary(db, ds) for ds in datasets]
    if not all(s and s["done"] == 1 and s["n"] == s["requested"] and s["n"] > 0 for s in sources):
        raise Problem("未完了のデータセットがあります。対象を揃えてから変換してください。")
    # 取得元の件数との一致だけを示す。実際の施設の網羅性と配布権は別途確認。
    full = (
        set(datasets) == set(ALL)
        and len(sources) == 7
        and all(
            s["source"] in {"arcgis", "graphql"} and s["n"] == s["source_count"] for s in sources
        )
    )
    local = all(s["source"] == "local" for s in sources)
    label = "local_input" if local else ("all_seven_source_counts_matched" if full else "subset")
    run = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:8]
    dest = base / run
    tmp = base / (".building-" + run)
    tmp.mkdir(exist_ok=False, parents=True)
    totals = export(db, tmp, sources)
    tiles = write(db, tmp, sources, totals, maxz, report)
    files = {
        name: dict(bytes=(tmp / name).stat().st_size, sha256=digest(tmp / name))
        for name in REQUIRED
    }
    manifest = dict(
        schema_version=1,
        generated=timestamp(),
        extent=label,
        source_notice=CREDIT,
        api_notice=NOTICE,
        release="未審査・ローカル検証用",
        sources=sources,
        totals=totals,
        tiles=tiles,
        files=files,
    )
    save_json(tmp / "manifest.json", manifest)
    verify(tmp)
    tmp.rename(dest)
    save_json(
        base / "latest.json",
        {
            "directory": run,
            "extent": label,
            "records": totals["records"],
            "manifest_sha256": digest(dest / "manifest.json"),
        },
    )
    return dest


def last(base):
    info = json.loads((base / "latest.json").read_text(encoding="utf8"))
    if not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}", info["directory"]):
        raise Problem("出力フォルダの識別子が不正です。")
    path = base / info["directory"]
    if digest(path / "manifest.json") != info["manifest_sha256"]:
        raise Problem("最新のマニフェストが書き換わっています。")
    return path
