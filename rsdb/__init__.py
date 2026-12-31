"""国土交通DPF 全国道路施設点検データベース変換ツール。"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KINDS = {
    "bridge": "橋梁",
    "tunnel": "トンネル",
    "culvert": "大型カルバート",
    "shed": "シェッド",
    "pedestrian_deck": "横断歩道橋",
    "overhead_signage": "門型標識",
    "earthwork": "特定道路土工構造物",
}
ALL = tuple("rsdb_" + key for key in KINDS)
PORTAL = "https://data-platform.mlit.go.jp/"
DPF = PORTAL + "api/v1/"
ARCGIS = "https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/"
CREDIT = "出典：全国道路施設点検データベース（一般財団法人日本みち研究所、国土交通省）を加工"
NOTICE = "このサービスは、国土交通データプラットフォームの API 機能を使用していますが、最新のデータを保証するものではありません。"


class Problem(Exception):
    """利用者に表示してよい、入力値を含まないエラー。"""


def timestamp():
    return datetime.now(UTC).isoformat(timespec="seconds")


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    tmp.replace(path)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def quiet():
    # 変換は逐次。外部スレッドプールの既定値も抑える。
    for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "ARROW_NUM_THREADS"):
        os.environ[k] = "1"
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL
    elif hasattr(os, "nice"):
        try:
            os.nice(5)
        except OSError:
            pass
