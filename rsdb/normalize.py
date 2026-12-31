"""無償基礎項目を選択。座標のような文字列の施設IDは座標値として使わない。"""

import hashlib
import json
import math
import re
import unicodedata
from datetime import UTC, datetime
from functools import lru_cache

from . import ALL, KINDS, Problem


def text(value):
    if isinstance(value, (tuple, list)):
        if len(value) != 1:
            return None
        return text(value[0])
    if isinstance(value, (dict, bool)) or value is None:
        return None
    s = str(value).strip()
    if not s or s.lower() in {"null", "none", "nan", "-", "－"}:
        return None
    if len(s) > 1024 or re.search(r"https?://|api[_-]?key\s*[=:]|[\x00-\x08]", s, re.I):
        return None
    return s


@lru_cache(maxsize=2048)
def folded(value):
    return re.sub(r"[:_./\s-]", "", unicodedata.normalize("NFKC", str(value)).lower())


def flatten(item, prefix="", depth=0):
    if depth > 8:
        raise Problem("属性の入れ子が深すぎます。")
    fields = {}
    for k, v in item.items():
        # pandas.json_normalize による metadata.RSDB:... 列も扱う。
        name = prefix + folded(k.removeprefix("metadata."))
        if isinstance(v, dict):
            fields.update(flatten(v, name, depth + 1))
        else:
            fields[name] = v
    return fields


def lookup(fields, *keys):
    for k in keys:
        k = folded(k)
        for name in ("rsdb" + k, k):
            raw = fields.get(name)
            value = text(raw)
            if value is not None:
                return value
    return None


def number(value):
    s = text(value)
    if not s:
        return None
    try:
        v = float(unicodedata.normalize("NFKC", s))
    except (ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def positive(value):
    v = number(value)
    return v if v is not None and v > 0 else None


def year(value):
    if not (v := text(value)):
        return None
    m = re.fullmatch(r"(\d{4})(?:\.0|年度|年)?", unicodedata.normalize("NFKC", v))
    if m and 1800 <= int(m[1]) <= datetime.now(UTC).year + 1:
        return int(m[1])
    return None


def quality(value):
    if not text(value):
        return None
    value = unicodedata.normalize("NFKC", str(value)).strip().upper()
    return {"I": 1, "II": 2, "III": 3, "IV": 4, "1": 1, "2": 2, "3": 3, "4": 4}.get(value)


def point(row, fields):
    g = row.get("geometry") or {}
    candidates = []
    if isinstance(g, dict):
        if (
            g.get("type") == "Point"
            and isinstance(g.get("coordinates"), list)
            and len(g["coordinates"]) >= 2
        ):
            candidates.append(("geojson", *g["coordinates"][:2]))
        if "x" in g or "y" in g:
            candidates.append(("arcgis_4326", g.get("x"), g.get("y")))
    candidates.extend(
        [
            ("rsdb", lookup(fields, "syogen_ichi_keido"), lookup(fields, "syogen_ichi_ido")),
            (
                "dpf",
                lookup(fields, "longitude", "DPF:longitude", "lon", "経度"),
                lookup(fields, "latitude", "DPF:latitude", "lat", "緯度"),
            ),
            ("search", row.get("lon"), row.get("lat")),
        ]
    )
    good = []
    present = False
    for source, x, y in candidates:
        present = present or text(x) is not None or text(y) is not None
        x, y = number(x), number(y)
        if x is not None and y is not None and 118 <= x <= 156 and 18 <= y <= 47:
            good.append((x, y, source))
    if not good:
        return None, None, "outside_or_invalid" if present else "missing", False
    x, y, origin = good[0]
    disagreement = any(abs(x - a) > 0.001 or abs(y - b) > 0.001 for a, b, _ in good[1:])
    return x, y, origin, disagreement


def inspection(values):
    raw = lookup(
        values, "tenken_kiroku_hantei_kubun", "hantei_kubun", "判定区分", "点検記録判定区分"
    )
    when = lookup(values, "tenken_nendo", "点検年度")
    status = lookup(
        values, "tenken_syuzen_sochi_joukyou", "sochi_joukyou", "措置状況", "修繕処置状況"
    )
    if when is None and raw is None and status is None:
        return None
    return dict(
        inspection_year=year(when),
        inspection_year_raw=when,
        rating=quality(raw),
        rating_raw=raw,
        action_code=status,
    )


def observations(meta, fields):
    # 明示的にまとまった点検情報のみ展開。互いに独立な配列は勝手に結合しない。
    for key, raw in meta.items():
        if folded(key) in {"tenken", "rsdbtenken"} and isinstance(raw, list):
            if not all(isinstance(v, dict) for v in raw):
                raise Problem("点検配列の形式が不明です。")
            return [r for v in raw if (r := inspection(flatten(v, "tenken")))]
    if any(
        k.endswith(("tenkennendo", "kirokuhanteikubun", "syuzensochijoukyou"))
        and isinstance(v, list)
        and len(v) > 1
        for k, v in fields.items()
    ):
        raise Problem("対応関係の不明な複数の点検属性があります。")
    obs = inspection(fields)
    return [obs] if obs else []


def normalize(ds, row):
    if ds not in ALL or not isinstance(row, dict):
        raise Problem("入力データの形式が不正です。")
    meta = row.get("attributes", row.get("properties", row.get("metadata", row)))
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            raise Problem("metadataがJSONとして読めません。") from None
    if not isinstance(meta, dict):
        raise Problem("metadataはオブジェクトが必要です。")
    fields = flatten(meta)

    def val(*keys):
        return lookup(fields, *keys)

    for received in (val("DPF:dataset_id", "dataset_id"), text(row.get("dataset_id"))):
        if received and received != ds:
            raise Problem("異なるデータセットの混在を検出しました。")
    cat = val("DPF:catalog_id", "catalog_id") or text(row.get("catalog_id"))
    if cat and cat != "rsdb":
        raise Problem("対象外のカタログが混入しました。")
    fid = val("shisetsu_id", "施設ID", "facility_id")
    dpf = val("DPF:id") or (text(row.get("id")) if "metadata" in row else None)
    oid = text(row.get("_oid")) or val("ObjectID") or text(row.get("id"))
    if dpf:
        source_id = "dpf:" + dpf
    elif fid:
        source_id = "facility:" + fid
    elif oid:
        source_id = "object:" + oid
    else:
        raise Problem("DPF ID、施設ID、行IDのすべてが欠落しています。")
    key = ds + "/" + source_id
    # 地図とParquetを照合するための整数。SQLiteの一意制約でも衝突を確認。
    uid = int.from_bytes(hashlib.sha256(key.encode()).digest()[:7], "big") >> 4
    x, y, where, mismatch = point(row, fields)
    pref = val("syogen_gyousei_kuiki_todoufuken_code", "DPF:prefecture_code", "都道府県コード")
    pref = (
        pref.zfill(2)
        if pref and pref.isascii() and pref.isdigit() and 1 <= int(pref) <= 47
        else None
    )
    muni = val("syogen_gyousei_kuiki_shikuchouson_code", "DPF:municipality_code", "市区町村コード")
    built = val(
        "syogen_kasetsu_nendo",
        "syogen_kensetsu_nendo",
        "syogen_kansei_nendo",
        "syogen_setti_nendo",
        "架設年度",
        "建設年度",
        "完成年度",
        "設置年度",
    )
    obs = observations(meta, fields)
    dated = [o for o in obs if o["inspection_year"] is not None]
    latest = None
    if len(obs) == 1:
        latest = obs[0]
    elif dated:
        newest = max(o["inspection_year"] for o in dated)
        ties = [o for o in dated if o["inspection_year"] == newest]
        if len(ties) == 1:
            latest = ties[0]
    latest = latest or {}
    return dict(
        uid=uid,
        record_key=key,
        dataset=ds,
        category=KINDS[ds[5:]],
        dpf_id=dpf,
        facility_id=fid,
        facility_type_code=val("shisetsu_kubun", "施設区分"),
        name=val("syogen_shisetsu_meisyou", "DPF:title", "施設名称", "橋梁名", "施設名")
        or text(row.get("title")),
        kana=val("syogen_shisetsu_furigana", "DPF:title_furigana", "施設名称フリガナ"),
        route=val("syogen_rosen_meisyou", "DPF:route_name", "路線名", "路線名称"),
        manager=val("syogen_kanrisya_meisyou", "管理者名称", "管理者"),
        manager_code=val("kanrisya_code", "管理者コード"),
        manager_class=val("syogen_kanrisya_kubun", "管理者区分"),
        office=val("syogen_kanrisya_jimusyo", "管理事務所"),
        pref_code=pref,
        pref_name=val("syogen_gyousei_kuiki_todoufuken_mei", "DPF:prefecture_name", "都道府県名"),
        municipality_code=muni,
        municipality=val(
            "syogen_gyousei_kuiki_shikuchouson_mei", "DPF:municipality_name", "市区町村名"
        ),
        built_year=year(built),
        built_year_raw=built,
        length_m=positive(val("syogen_kyouchou", "syogen_enchou", "橋長", "延長")),
        width_m=positive(val("syogen_fukuin", "幅員")),
        updated_raw=val("koushin_nichiji", "DPF:last_update_datetime", "更新日時"),
        lon=x,
        lat=y,
        position_source=where,
        coordinate_disagreement=mismatch,
        inspection_year=latest.get("inspection_year"),
        rating=latest.get("rating"),
        action_code=latest.get("action_code"),
        inspection_count=len(obs),
        observations=obs,
    )
