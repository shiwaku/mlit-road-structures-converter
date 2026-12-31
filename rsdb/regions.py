"""自治体の原値を保持し、検査できた行に限り地域統計との結合キーを付与する。"""

import json
from functools import lru_cache

from . import Problem


@lru_cache(maxsize=16384)
def scalar(value):
    """ArcGISの文字列列に入った空配列と複数候補を区別する。"""
    if value is None:
        return None, "missing"
    s = str(value).strip()
    if s.startswith("[") and s.endswith("]"):
        try:
            items = json.loads(s)
        except (ValueError, RecursionError):
            return None, "invalid"
        if not items:
            return None, "missing"
        if len(items) > 1:
            return None, "multiple"
        if items[0] is None:
            return None, "missing"
        if isinstance(items[0], (dict, list, bool)):
            return None, "invalid"
        s = str(items[0]).strip()
    return (s, None) if s else (None, "missing")


@lru_cache(maxsize=16384)
def municipality_keys(raw, pref):
    """J-LIS（総務省提供）の第6桁検査式。収録時点で実在する自治体かは判定しない。"""
    code, problem = scalar(raw)
    if problem:
        return None, None, problem
    if not code.isascii() or not code.isdigit() or len(code) not in (5, 6):
        return None, None, "invalid"
    if (
        not pref
        or len(pref) != 2
        or not pref.isascii()
        or not pref.isdigit()
        or not 1 <= int(pref) <= 47
    ):
        return None, None, "no_prefecture"
    if len(code) == 5 and code[:2] == pref:
        # 検査数字を伴わない既存の5桁コードには、架空の6桁目を作らない。
        return None, None, "unchecked5"
    restored = code.zfill(6)
    if restored[:2] != pref:
        return None, None, "prefecture_mismatch"
    weighted = sum(int(x) * w for x, w in zip(restored[:5], range(6, 1, -1), strict=True))
    if (11 - weighted % 11) % 10 != int(restored[-1]):
        return None, None, "invalid_check_digit"
    return restored[:5], restored, "padded" if len(code) == 5 else "valid"


def enrich(item):
    code = item["municipality_code"]
    name = item["municipality"]
    item["municipality_code_raw"] = code
    item["municipality_raw"] = name
    item["municipality_code"] = scalar(code)[0]
    item["municipality"] = scalar(name)[0]
    key, full, status = municipality_keys(code, item["pref_code"])
    item.update(municipality_jis=key, municipality_code6=full, municipality_code_status=status)


def verify_keys(table, expected):
    """全国取得数と独立に、市区町村コードの補正結果を読み戻す。"""
    names = [
        "municipality_code_raw",
        "pref_code",
        "municipality_jis",
        "municipality_code6",
        "municipality_code_status",
    ]
    if "municipality_verified" not in expected:
        return  # 初期版の検査も可能にする
    if not set(names) <= set(table.schema_arrow.names):
        raise Problem("市区町村コードの検査列が不足しています。")
    count = padded = 0
    for batch in table.iter_batches(columns=names, batch_size=8192, use_threads=False):
        for raw, pref, k, full, status in zip(*(v.to_pylist() for v in batch.columns), strict=True):
            if (k, full, status) != municipality_keys(raw, pref):
                raise Problem("市区町村コードの検査結果が一致しません。")
            count += k is not None
            padded += status == "padded"
    if (count, padded) != (expected["municipality_verified"], expected["municipality_zero_padded"]):
        raise Problem("市区町村コードの検査件数が一致しません。")
