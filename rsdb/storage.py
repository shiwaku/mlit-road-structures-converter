"""取得と再開。1ページと次のカーソルを同一SQLiteトランザクションで確定する。"""

import csv
import hashlib
import json
import sqlite3
from pathlib import Path

from . import Problem, digest, encode, timestamp
from .normalize import normalize
from .sources import stable


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.executescript("""
    PRAGMA cache_size=-12000;
    PRAGMA temp_store=FILE;
    PRAGMA threads=1;
    PRAGMA foreign_keys=ON;
    CREATE TABLE IF NOT EXISTS state(
        ds TEXT PRIMARY KEY, info TEXT NOT NULL,
        requested INTEGER NOT NULL, n INTEGER NOT NULL DEFAULT 0, pages INTEGER NOT NULL DEFAULT 0,
        cursor TEXT, done INTEGER NOT NULL DEFAULT 0, started TEXT NOT NULL, updated TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS item(
        uid INTEGER PRIMARY KEY, ds TEXT NOT NULL REFERENCES state(ds), pref TEXT,
        fid TEXT, x REAL, y REAL, payload TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS region ON item(ds,pref,uid);
    CREATE INDEX IF NOT EXISTS facility ON item(ds,fid);
    CREATE TABLE IF NOT EXISTS seen(ds TEXT, fingerprint TEXT, PRIMARY KEY(ds,fingerprint));
    """)
    return db


def status(db, ds):
    return db.execute("SELECT * FROM state WHERE ds=?", (ds,)).fetchone()


def start(db, info, cap):
    ds = info["dataset"]
    if info["count"] < 1:
        raise Problem("該当件数が0。空の全国版を作成しません。")
    target = min(cap or info["count"], info["count"])
    current = status(db, ds)
    if current:
        if stable(json.loads(current["info"])) != stable(info) or current["requested"] != target:
            raise Problem(
                "件数・更新版・対象範囲に変化があります。別の --snapshot で取り直してください。"
            )
        return current
    stamp = timestamp()
    with db:
        db.execute(
            "INSERT INTO state(ds,info,requested,started,updated) VALUES (?,?,?,?,?)",
            (ds, encode(info), target, stamp, stamp),
        )
    return status(db, ds)


def put(db, state, rows, cursor):
    ds = state["ds"]
    if not rows:
        raise Problem("途中で空ページを受信。取得済みの行は保持します。")
    if state["n"] + len(rows) > state["requested"]:
        raise Problem("想定件数を超過しました。")
    try:
        with db:
            if cursor is not None:
                fp = hashlib.sha256(cursor.encode()).hexdigest()
                db.execute("INSERT INTO seen VALUES(?,?)", (ds, fp))
            for obj in rows:
                r = normalize(ds, obj)
                db.execute(
                    "INSERT INTO item VALUES(?,?,?,?,?,?,?)",
                    (r["uid"], ds, r["pref_code"], r["facility_id"], r["lon"], r["lat"], encode(r)),
                )
            result = db.execute(
                """UPDATE state SET cursor=?,pages=pages+1,n=n+?,updated=?
                  WHERE ds=? AND pages=? AND done=0""",
                (cursor, len(rows), timestamp(), ds, state["pages"]),
            )
            if not result.rowcount:
                raise Problem("同時取得または更新の競合です。")
    except sqlite3.IntegrityError:
        raise Problem("重複IDまたは継続トークンの循環。問題のページは未確定です。") from None
    return status(db, ds)


def finish(db, ds):
    state = status(db, ds)
    n = db.execute("SELECT count(*) FROM item WHERE ds=?", (ds,)).fetchone()[0]
    if n != state["requested"] or n != state["n"]:
        raise Problem("取得件数と保存件数が一致しません。")
    with db:
        db.execute("UPDATE state SET done=1,cursor=NULL,updated=? WHERE ds=?", (timestamp(), ds))


def collect(db, api, ds, cap=0, page_size=500, report=print):
    cur = status(db, ds)
    if cur and cur["done"]:
        if cur["requested"] != min(
            cap or json.loads(cur["info"])["count"], json.loads(cur["info"])["count"]
        ):
            raise Problem("既存の取得上限と一致しません。")
        report(f"{ds} 取得済み {cur['n']:,}件")
        return
    info = api.info(ds)
    cur = start(db, info, cap)
    target = cur["requested"]
    while cur["n"] < target:
        n = min(target - cur["n"], page_size)
        rows, token = api.page(info, cur["cursor"], n)
        if len(rows) > n:
            raise Problem("要求ページサイズを超過しました。")
        if not token and cur["n"] + len(rows) < target:
            raise Problem("予定件数より前に継続情報が消失しました。")
        cur = put(db, cur, rows, token)
        if cur["pages"] == 1 or cur["pages"] % 25 == 0 or cur["n"] == target:
            report(
                f"{ds} {cur['n']:,} / {target:,} 件",
            )
    if target == info["count"]:
        if api.name == "graphql" and cur["cursor"]:
            # 最終行にもトークンが付く実装では空終端を確認。
            extra, _ = api.page(info, cur["cursor"], 1)
            if extra:
                raise Problem("目録件数の先にもデータがあります。")
        if stable(info) != stable(api.info(ds)):
            raise Problem("取得中に原典が更新されました。別の --snapshot で取り直してください。")
    finish(db, ds)


def row_iter(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        ext = path.suffix.lower()
        if ext in (".jsonl", ".ndjson"):
            for line in f:
                if line.strip():
                    yield json.loads(line)
        elif ext == ".csv":
            yield from csv.DictReader(f)
        else:
            if path.stat().st_size > 64 * 1024**2:
                raise Problem("大容量の入力は1行1件のNDJSONを使用してください。")
            data = json.load(f)
            if isinstance(data, dict):
                sr = data.get("spatialReference") or {}
                if sr and (sr.get("latestWkid") or sr.get("wkid")) != 4326:
                    raise Problem("JSONは経度緯度に変換してから入力してください。")
                if "data" in data and isinstance(data["data"], dict):
                    data = data["data"]
                if "getAllData" in data:
                    data = data["getAllData"]
                if "search" in data:
                    data = data["search"]
                data = next(
                    (data[k] for k in ("features", "result", "data", "searchResults") if k in data),
                    None,
                )
            if not isinstance(data, list):
                raise Problem("配列・GeoJSON・検索結果・xROAD形式のいずれかが必要です。")
            yield from data


def ingest(db, ds, path):
    import itertools

    if not path.is_file():
        raise Problem("入力ファイルが存在しません。")
    # 入力ファイルは参照だけ。行の再開位置とハッシュの両方を照合。
    before = digest(path)
    n = sum(1 for _ in row_iter(path))
    info = dict(dataset=ds, source="local", url=None, count=n, version=before)
    cur = start(db, info, 0)
    if cur["done"]:
        return
    items = itertools.islice(row_iter(path), cur["n"], None)
    for batch in itertools.batched(items, 500):
        cur = put(db, cur, list(batch), None)
    if before != digest(path):
        raise Problem("取込中にファイルが変更されました。")
    finish(db, ds)


def summary(db, ds):
    cur = status(db, ds)
    if not cur:
        return None
    info = json.loads(cur["info"])
    data = {k: cur[k] for k in ("ds", "requested", "n", "pages", "started", "updated", "done")}
    duplicate_ids = db.execute(
        """SELECT count(*) FROM (
        SELECT fid FROM item WHERE ds=? AND fid IS NOT NULL GROUP BY fid HAVING count(*)>1)""",
        (ds,),
    ).fetchone()[0]
    located = db.execute("SELECT count(x) FROM item WHERE ds=?", (ds,)).fetchone()[0]
    return dict(
        **data,
        source=info["source"],
        source_count=info["count"],
        url=info["url"],
        version=info["version"],
        item_id=info.get("item"),
        fields=info.get("fields"),
        located=located,
        duplicate_facility_ids=duplicate_ids,
        **(
            {"installation_year_check": info["installation_year_check"]}
            if "installation_year_check" in info
            else {}
        ),
    )
