"""全国一枚のPMTiles。小縮尺は集計点、大縮尺は各施設を省略せず描画する。"""

import gzip
import json
import math
from collections import Counter

from pmtiles.reader import MmapSource, Reader, all_tiles
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

from . import ALL, CREDIT, NOTICE, Problem
from .regions import enrich

EXTENT = 4096
DETAIL = 9
MIN_Z = 4
# Mapbox Vector Tile 2.1 の Point、string、uint のみを使用。
PROPS = [
    "dataset",
    "category",
    "facility_id",
    "name",
    "route",
    "manager",
    "pref_code",
    "municipality",
    "municipality_jis",
    "built_year",
    "inspection_year",
    "rating",
    "action_code",
]
COUNTS = ["n", "rated", "iii", "iv", *[x[5:] for x in ALL]]


def varint(n):
    if n < 0:
        raise Problem("MVTの整数が負です。")
    parts = bytearray()
    while n >= 128:
        parts.append((n & 127) | 128)
        n >>= 7
    parts.append(n)
    return bytes(parts)


def part(number, body):
    return varint(number * 8 + 2) + varint(len(body)) + body


def encode_tile(layer, keys, points):
    data = bytearray(b"\x78\x02" + part(1, layer.encode()) + b"\x28" + varint(EXTENT))
    values = {}
    for uid, x, y, attrs in points:
        tags = bytearray()
        for j, value in enumerate(attrs):
            if value is None:
                continue
            if value not in values:
                values[value] = len(values)
            tags += varint(j) + varint(values[value])
        xy = b"\x09" + varint(x * 2) + varint(y * 2)
        data += part(2, b"\x08" + varint(uid) + part(2, tags) + b"\x18\x01" + part(4, xy))
    for k in keys:
        data += part(3, k.encode())
    for v in values:
        raw = part(1, v.encode("utf8")) if isinstance(v, str) else b"\x28" + varint(v)
        data += part(4, raw)
    return gzip.compress(part(3, data), compresslevel=5, mtime=0)


def base(z):
    return (4**z - 1) // 3


def project(x, y, maxz):
    n = EXTENT << maxz
    return (
        int((x + 180) / 360 * n),
        int((1 - math.asinh(math.tan(math.radians(y))) / math.pi) * n / 2),
    )


def prepare(db, dslist, maxz):
    # 一つの最詳細ズームのHilbert順だけを保持。親のタイルIDはその上位ビットから求める。
    db.execute("DROP TABLE IF EXISTS temp.point")
    db.execute(
        "CREATE TEMP TABLE point(h INTEGER,uid INTEGER,x INTEGER,y INTEGER,ds INTEGER,rating INTEGER,props TEXT,PRIMARY KEY(h,uid)) WITHOUT ROWID"
    )
    indexes = {ds: i for i, ds in enumerate(ALL)}
    with db:
        for ds in dslist:
            cur = db.execute("SELECT uid,x,y,payload FROM item WHERE ds=? AND x IS NOT NULL", (ds,))
            while batch := cur.fetchmany(4096):
                rows = []
                for uid, x, y, payload in batch:
                    obj = json.loads(payload)
                    enrich(obj)
                    px, py = project(x, y, maxz)
                    h = zxy_to_tileid(maxz, px // EXTENT, py // EXTENT) - base(maxz)
                    props = json.dumps(
                        [obj[k] for k in PROPS], ensure_ascii=False, separators=(",", ":")
                    )
                    rows.append((h, uid, px, py, indexes[ds], obj["rating"], props))
                db.executemany("INSERT INTO point VALUES(?,?,?,?,?,?,?)", rows)


def features(db, z, maxz):
    shift = maxz - z
    if z >= DETAIL:
        for h, uid, x, y, props in db.execute("SELECT h,uid,x,y,props FROM point ORDER BY h,uid"):
            yield (
                base(z) + (h >> (shift * 2)),
                (uid, (x >> shift) % EXTENT, (y >> shift) % EXTENT, json.loads(props)),
                1,
            )
    else:
        # タイル内16×16区画。異なる種別が重なっても区画単位の総件数を再現できる。
        bucket = {}
        last = None
        for h, x, y, ds, rating in db.execute("SELECT h,x,y,ds,rating FROM point ORDER BY h,uid"):
            tid = base(z) + (h >> (shift * 2))
            if last != tid and last is not None:
                yield from grouped(last, bucket)
                bucket = {}
            last = tid
            xy = ((x >> shift) % EXTENT // 256, (y >> shift) % EXTENT // 256)
            if xy not in bucket:
                bucket[xy] = [0] * len(COUNTS)
            vals = bucket[xy]
            vals[0] += 1
            vals[1] += int(rating is not None)
            vals[2] += int(rating == 3)
            vals[3] += int(rating == 4)
            vals[4 + ds] += 1
        if last is not None:
            yield from grouped(last, bucket)


def grouped(tid, groups):
    for (x, y), v in sorted(groups.items()):
        yield tid, (tid * 256 + 16 * y + x, x * 256 + 128, y * 256 + 128, v), v[0]


def write(db, folder, sources, totals, maxz, report=print):
    west, south, east, north = totals["bbox"]
    header = dict(
        tile_compression=Compression.GZIP,
        tile_type=TileType.MVT,
        min_lon_e7=math.floor(west * 1e7),
        min_lat_e7=math.floor(south * 1e7),
        max_lon_e7=math.ceil(east * 1e7),
        max_lat_e7=math.ceil(north * 1e7),
        center_lon_e7=round((west + east) * 5e6),
        center_lat_e7=round((south + north) * 5e6),
        center_zoom=5 if east - west > 5 else min(11, maxz),
    )
    layers = [
        {
            "id": "summary",
            "minzoom": MIN_Z,
            "maxzoom": DETAIL - 1,
            "fields": dict.fromkeys(COUNTS, "Number"),
        },
        {
            "id": "facilities",
            "minzoom": DETAIL,
            "maxzoom": maxz,
            "fields": {
                k: "Number" if k in ("rating", "built_year", "inspection_year") else "String"
                for k in PROPS
            },
        },
    ]
    ids = [s["ds"] for s in sources]
    meta = {
        "name": "全国道路施設点検データベース・施設位置（対象分）",
        "attribution": CREDIT,
        "description": NOTICE + " 位置欠損は除外。集計点はセルの中心。",
        "datasets": ids,
        "sources": [s["source"] for s in sources],
        "vector_layers": layers,
    }
    prepare(db, ids, maxz)
    stats = {}
    with (folder / "facilities.pmtiles").open("wb") as stream:
        writer = Writer(stream)
        try:
            for z in range(MIN_Z, maxz + 1):
                layer, keys = ("summary", COUNTS) if z < DETAIL else ("facilities", PROPS)
                members = []
                last = None
                log = Counter()

                def flush(tid, layer=layer, keys=keys, log=log, members=members):
                    payload = encode_tile(layer, keys, members)
                    writer.write_tile(tid, payload)
                    log["tiles"] += 1
                    log["features"] += len(members)
                    log["max_gzip_bytes"] = max(log["max_gzip_bytes"], len(payload))
                    members.clear()

                for tid, pt, n in features(db, z, maxz):
                    if last is not None and tid != last:
                        flush(last)
                    last = tid
                    members.append(pt)
                    log["represented"] += n
                if members:
                    flush(last)
                if log["represented"] != totals["located"]:
                    raise Problem("ズームごとの施設件数が不一致です。")
                stats[str(z)] = dict(log)
                if z in (DETAIL - 1, maxz):
                    report(f"z{z} 施設換算 {log['represented']:,}件")
            writer.finalize(header, meta)
        finally:
            writer.tile_f.close()
    db.execute("DROP TABLE temp.point")
    return stats


def readvar(data, p):
    n = 0
    for shift in range(0, 70, 7):
        if p >= len(data):
            raise Problem("MVTのデータが途切れています。")
        v = data[p]
        p += 1
        n |= (v & 127) << shift
        if not v & 128:
            return n, p
    raise Problem("MVTの整数フィールドが壊れています。")


def parts(data):
    p = 0
    while p < len(data):
        tag, p = readvar(data, p)
        num, p = readvar(data, p)
        if (tag & 7) == 0:
            yield tag >> 3, num
        elif (tag & 7) == 2 and p + num <= len(data):
            yield tag >> 3, data[p : p + num]
            p += num
        else:
            raise Problem("MVTのメッセージ形式が不正です。")


def decoded(tile):
    fields = list(parts(gzip.decompress(tile)))
    if len(fields) != 1 or fields[0][0] != 3:
        raise Problem("MVTレイヤーが不正です。")
    items = list(parts(fields[0][1]))
    name = next(v.decode() for k, v in items if k == 1)
    keys = [v.decode() for k, v in items if k == 3]
    values = []
    for k, msg in items:
        if k != 4:
            continue
        t, v = next(parts(msg))
        values.append(v.decode() if t == 1 else v)
    for k, f in items:
        if k != 2:
            continue
        feature = dict(parts(f))
        if feature[3] != 1 or feature[4][0] != 9:
            raise Problem("MVTの点形式が不正です。")
        x, p = readvar(feature[4], 1)
        y, p = readvar(feature[4], p)
        if p != len(feature[4]) or x % 2 or y % 2 or max(x, y) >= EXTENT * 2:
            raise Problem("MVTの座標が範囲外です。")
        tags = feature[2]
        pos = 0
        attrs = {}
        while pos < len(tags):
            a, pos = readvar(tags, pos)
            b, pos = readvar(tags, pos)
            attrs[keys[a]] = values[b]
        yield name, feature[1], attrs


def verify_tiles(folder, stats, expected):
    counts = Counter()
    found = Counter()
    with (folder / "facilities.pmtiles").open("rb") as f:
        src = MmapSource(f)
        reader = Reader(src)
        h = reader.header()
        if h["tile_type"] != TileType.MVT or h["tile_compression"] != Compression.GZIP:
            raise Problem("PMTilesの形式が不正です。")
        if set(stats) != {str(z) for z in range(h["min_zoom"], h["max_zoom"] + 1)}:
            raise Problem("PMTilesのズーム範囲が異なります。")
        for (z, x, y), payload in all_tiles(src):
            code = str(z)
            if not found[code] and reader.get(z, x, y) != payload:
                raise Problem("タイルの索引不一致です。")
            found[code] += 1
            for name, _, attrs in decoded(payload):
                if z < DETAIL:
                    if name != "summary" or sum(attrs[k[5:]] for k in ALL) != attrs["n"]:
                        raise Problem("集計タイルが不正です。")
                    counts[code] += attrs["n"]
                else:
                    if name != "facilities" or attrs.get("dataset") not in ALL:
                        raise Problem("施設タイルが不正です。")
                    counts[code] += 1
        if sum(found.values()) != h["addressed_tiles_count"] or any(
            counts[z] != expected or found[z] != s["tiles"] for z, s in stats.items()
        ):
            raise Problem("PMTilesを読み戻した件数が一致しません。")
