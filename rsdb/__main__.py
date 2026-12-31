"""施設点と点検明細をGeoParquet・Parquet・PMTilesへ変換する。"""

import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import ALL, KINDS, ROOT, Problem, quiet, save_json, timestamp
from .pipeline import build, last, verify
from .sources import ArcGIS, GraphQL, Http
from .storage import collect, connect, ingest, status


def select(names):
    if not names or names == ["all"]:
        return ALL
    ds = tuple(v if v.startswith("rsdb_") else "rsdb_" + v for v in names)
    if not set(ds).issubset(ALL) or len(ds) != len(set(ds)):
        raise Problem("施設種別を確認してください。選択肢は " + ", ".join(KINDS) + " です。")
    return tuple(d for d in ALL if d in ds)


def parser():
    p = argparse.ArgumentParser(
        description=__doc__,
        epilog="指定のない場合は匿名の国交省ArcGISから全7種を取得。--only で種別を限定できます。",
    )
    p.add_argument(
        "command",
        choices=["probe", "fetch", "run", "ingest", "build", "status", "verify"],
        help="接続確認、取得、取得から変換、手元ファイルの取込と変換、再変換、進捗、再検証",
    )
    p.add_argument(
        "--source",
        choices=["arcgis", "graphql", "local"],
        default="arcgis",
        help="取得経路。GraphQLのみMLIT_API_KEYが必要",
    )
    p.add_argument("--snapshot", default="current", help="取得版の名前。更新時は新しい名前を指定")
    p.add_argument("--only", nargs="+", metavar="種別", help="例 bridge tunnel culvert")
    p.add_argument(
        "--limit",
        type=int,
        default=0,
        help="1種ごとの試験件数。0は全数。試験と全数の保存場所を分離",
    )
    p.add_argument("--input", type=Path, help="ingest用のファイル。複数種はディレクトリを指定")
    p.add_argument(
        "--page-size", type=int, default=500, help="1ページの上限（1〜1000）。GraphQLは500以下"
    )
    p.add_argument("--interval", type=float, default=1.2, help="最短リクエスト間隔（秒）。下限1.1")
    p.add_argument("--max-zoom", type=int, choices=range(9, 15), default=12)
    p.add_argument("--root", type=Path, default=ROOT, help="workとoutの保存先")
    return p


def find_input(path, ds, datasets):
    if not path:
        raise Problem("ingestには --input が必要です。")
    if path.is_file():
        if len(datasets) != 1:
            raise Problem("1ファイルの取込には --only で1種を指定してください。")
        return path
    options = [
        p
        for ext in ("ndjson", "jsonl", "geojson", "csv", "json")
        for stem in (ds, "metadata_" + ds)
        if (p := path / (stem + "." + ext)).is_file()
    ]
    if len(options) != 1:
        raise Problem(f"{ds} の入力ファイルが一意に特定できません。")
    return options[0]


def run(args):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,48}", args.snapshot):
        raise Problem("--snapshot は半角英数から始め、半角英数・_・-の49文字以内にしてください。")
    if not 1 <= args.page_size <= 1000 or not 1.1 <= args.interval <= 3600 or args.limit < 0:
        raise Problem("ページ件数、通信間隔、試験件数を確認してください。")
    if args.command == "ingest":
        args.source = "local"
    if args.source == "local" and (args.command in ("run", "probe", "fetch") or args.limit):
        raise Problem("ローカルの取込には ingest を指定し、件数制限を外してください。")
    if args.input and args.command != "ingest":
        raise Problem("--input は ingest でのみ使用できます。")
    datasets = select(args.only)
    tag = f"{args.source}-{args.snapshot}" + (f"-limit{args.limit}" if args.limit else "-full")
    work = args.root / "work" / tag
    out = (
        args.root / "out" / tag / ("all" if datasets == ALL else "+".join(d[5:] for d in datasets))
    )
    if args.command == "verify":
        m = verify(last(out))
        print(f"再検証合格 {m['totals']['records']:,}行、位置あり {m['totals']['located']:,}件")
        return
    api = (GraphQL if args.source == "graphql" else ArcGIS)(Http(interval=args.interval))
    if args.command == "probe":
        for ds in datasets:
            info = api.info(ds)
            rows, _ = api.page(info, None, min(3, args.page_size))
            from .normalize import normalize

            examples = [normalize(ds, r) for r in rows]
            stats = dict(
                at=timestamp(),
                info=info,
                rows=len(examples),
                populated={
                    k: sum(r[k] is not None for r in examples)
                    for k in (
                        "facility_id",
                        "lon",
                        "lat",
                        "name",
                        "manager",
                        "inspection_year",
                        "rating",
                    )
                },
            )
            save_json(work / "probe" / (ds + ".json"), stats)
            print(
                f"{ds} 原典 {info['count']:,}件、標本 {len(rows)}件、有効位置 {stats['populated']['lon']}件"
            )
            if not examples or not stats["populated"]["lon"]:
                raise Problem("標本に位置情報がありません。列を確認してください。")
        return
    if args.command in ("build", "status") and not (work / "cache.sqlite").exists():
        raise Problem("指定した取得版のキャッシュがありません。")
    with closing(connect(work / "cache.sqlite")) as db:
        for ds in datasets:
            if args.command in ("fetch", "run"):
                collect(db, api, ds, args.limit, args.page_size, lambda m: print(m, flush=True))
            elif args.command == "ingest":
                ingest(db, ds, find_input(args.input, ds, datasets))
            elif args.command == "status":
                st = status(db, ds)
                print(
                    ds,
                    (f"{st['n']:,}/{st['requested']:,}件 " + ("完了" if st["done"] else "取得中"))
                    if st
                    else "未取得",
                )
        if args.command in ("build", "ingest", "run"):
            dest = build(db, datasets, out, args.max_zoom)
            m = json.loads((dest / "manifest.json").read_text(encoding="utf8"))
            print(
                f"検証合格 {m['totals']['records']:,}行、位置あり {m['totals']['located']:,}件、{m['extent']}"
            )
            print("出力", dest)


def main(argv=None):
    quiet()
    args = parser().parse_args(argv)
    try:
        run(args)
        return 0
    except Problem as e:
        print("中断", str(e), file=sys.stderr)
    except KeyboardInterrupt:
        print("中断しました。確定済みページは再開時に再利用します。", file=sys.stderr)
        return 130
    except Exception as exc:
        # API応答、ヘッダー、署名付きURL、ローカルパスは外に出さない。
        kind = "SQLite" if isinstance(exc, sqlite3.Error) else type(exc).__name__
        print(
            "処理に失敗しました。入力形式、原典、空き容量をご確認ください。", kind, file=sys.stderr
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
