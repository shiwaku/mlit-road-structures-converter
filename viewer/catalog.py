"""Read only the columns needed by the local road map. No persistent search index."""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import unicodedata
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "out" / "arcgis-current-full" / "all"
LOCAL_MAP = (
    ROOT.parent / "japan-basemap-tile-pipeline" / "work" / "osm" / "openmaptiles-japan.pmtiles"
)
# The order here determines the low-cost numeric index transmitted to the map.
KINDS = (
    "rsdb_bridge",
    "rsdb_tunnel",
    "rsdb_culvert",
    "rsdb_shed",
    "rsdb_pedestrian_deck",
    "rsdb_overhead_signage",
    "rsdb_earthwork",
)
ATTRS = [
    "uid",
    "dataset",
    "name",
    "kana",
    "pref_name",
    "municipality",
    "manager",
    "route",
    "inspection_year",
    "built_year",
    "rating",
    "lon",
    "lat",
]
SEARCH_FIELDS = ["name", "kana", "route", "pref_name", "municipality"]
# A search works across character widths, and katakana and hiragana.
KANA = str.maketrans({n: n - 0x60 for n in range(0x30A1, 0x30F7)})


def normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().lower()


def dataset_directory(output: Path) -> Path:
    """Resolve latest once per session to avoid mixing snapshots."""
    root = output.resolve()
    latest = root / "latest.json"
    if latest.is_file():
        meta = json.loads(latest.read_bytes())
        version = meta["directory"]
        directory = (root / version).resolve()
        if directory.parent != root or directory.name.startswith("."):
            raise ValueError("latest.json の参照先が不正です。")
        if "manifest_sha256" in meta:
            digest = hashlib.sha256((directory / "manifest.json").read_bytes()).hexdigest()
            if digest != meta["manifest_sha256"]:
                raise ValueError("マニフェストと latest.json が一致しません。")
        return directory
    return root


def coordinates(table: pa.Table) -> bytes:
    """lon and lat in 10^-7 degrees, then one byte per kind × rating. All little endian."""
    if sys.byteorder != "little":
        raise RuntimeError("リトルエンディアンの環境で実行してください。")
    table = table.filter(pc.and_(pc.is_valid(table["lon"]), pc.is_valid(table["lat"])))
    kind = pc.index_in(table["dataset"], value_set=pa.array(KINDS))
    grade = pc.fill_null(table["rating"], 0)
    if kind.null_count or pc.any(pc.or_(pc.less(grade, 0), pc.greater(grade, 4))).as_py():
        raise ValueError("施設種別または判定の値を確認してください。")
    coded = pc.add(pc.multiply(kind, 5), grade).cast(pa.uint8())
    result = bytearray()
    for key in ["lon", "lat"]:
        values = pc.round(pc.multiply(table[key], 10_000_000)).cast(pa.int32())
        result.extend(values.combine_chunks().buffers()[1])
    result.extend(coded.combine_chunks().buffers()[1])
    if len(result) != len(table) * 9:
        raise ValueError("集計用の位置データを検証できません。")
    return bytes(result)


def norm_col(arr):
    return pc.utf8_lower(pc.utf8_normalize(pc.fill_null(arr, ""), form="NFKC"))


class Search:
    """Lazy national search; the browser receives only the best matches."""

    def __init__(self, path: Path):
        data = pq.read_table(path, columns=ATTRS, use_threads=False)
        self.data = data.filter(pc.and_(pc.is_valid(data["lon"]), pc.is_valid(data["lat"])))
        self.fields = None

    def prepare(self):
        fields = norm_col(
            pc.binary_join_element_wise(
                *(self.data[key] for key in SEARCH_FIELDS), " ", null_handling="replace"
            )
        )
        self.names = norm_col(self.data["name"])
        # Geographic results are defined by the facilities, not administrative boundaries.
        regions = []
        for keys in (["pref_name"], ["pref_name", "municipality"]):
            groups = self.data.group_by(keys, use_threads=False).aggregate(
                [("lon", "min_max"), ("lat", "min_max"), ("uid", "count")]
            )
            for group in groups.to_pylist():
                if not all(group[k] for k in keys):
                    continue
                lng, lat = group["lon_min_max"], group["lat_min_max"]
                city = group[keys[-1]]
                label = "".join(group[k] for k in keys)
                regions.append(
                    {
                        "label": label,
                        "local": city,
                        "n": group["uid_count"],
                        "bounds": [lng["min"], lat["min"], lng["max"], lat["max"]],
                    }
                )
        self.regions = regions
        self.fields = fields

    def find(self, query: str, limit=18) -> dict:
        query = normalize(query)
        terms = query.split()
        if not terms:
            return {"regions": [], "items": [], "count": 0}
        if self.fields is None:
            self.prepare()
        regions = [
            area for area in self.regions if all(term in normalize(area["label"]) for term in terms)
        ]
        regions.sort(
            key=lambda a: (
                query not in (normalize(a["local"]), normalize(a["label"])),
                not normalize(a["local"]).startswith(query),
                -a["n"],
            )
        )
        matches = None
        for term in terms:
            # Arrow's normalization may leave composing sound marks split.
            value = norm_col(pa.array([term]))[0].as_py()
            mask = pc.match_substring(self.fields, value)
            hira = term.translate(KANA)
            kata = "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c for c in hira)
            for variant in {hira, kata} - {term}:
                value = norm_col(pa.array([variant]))[0].as_py()
                mask = pc.or_(mask, pc.match_substring(self.fields, value))
            matches = mask if matches is None else pc.and_(matches, mask)
        ids = pc.indices_nonzero(matches)
        names = self.names.take(ids)
        exact = norm_col(pa.array([query]))[0].as_py()
        priority = pc.equal(names, exact).combine_chunks()
        ordered = pa.concat_arrays(
            [
                ids.filter(priority).slice(0, limit),
                ids.filter(pc.invert(priority)).slice(0, limit),
            ]
        )
        return {
            "regions": regions[:4],
            "items": self.data.take(ordered.slice(0, limit)).to_pylist(),
            "count": len(ids),
        }


class Catalog:
    def __init__(self, output: Path, basemap: Path | None):
        self.directory = dataset_directory(output)
        self.tiles = self.directory / "facilities.pmtiles"
        self.parquet = self.directory / "facilities.parquet"
        self.basemap = basemap if basemap and basemap.is_file() else None
        self._search = None
        self._points = None
        self._lock = threading.Lock()
        self.ready = all(
            (self.directory / key).is_file()
            for key in ("manifest.json", "facilities.pmtiles", "facilities.parquet")
        )
        if not self.ready:
            return
        info = json.loads((self.directory / "manifest.json").read_bytes())
        for f in [self.tiles, self.parquet]:
            entry = info["files"][f.name]
            if f.stat().st_size != entry["bytes"]:
                raise ValueError(f"{f.name} のサイズが検査記録と一致しません。")
            if "sha256" in entry:
                with f.open("rb") as source:
                    if hashlib.file_digest(source, "sha256").hexdigest() != entry["sha256"]:
                        raise ValueError(f"{f.name} と検査記録が一致しません。")
        self.info = {
            "ready": True,
            "localMap": self.basemap is not None,
            "generated": info["generated"],
            "records": info["totals"]["records"],
            "located": info["totals"]["located"],
            "bounds": info["totals"]["bbox"],
            "kinds": list(KINDS),
            "source": info["source_notice"],
            "notice": info["api_notice"],
            "channels": sorted({s["source"] for s in info["sources"]}),
        }

    def config(self):
        return self.info if self.ready else {"ready": False}

    def points(self) -> bytes:
        with self._lock:
            if self._points is None:
                data = pq.read_table(
                    self.parquet, columns=["lon", "lat", "dataset", "rating"], use_threads=False
                )
                result = coordinates(data)
                if len(result) != self.info["located"] * 9:
                    raise ValueError("位置あり件数が検査記録と一致しません。")
                self._points = result
            return self._points

    def _records(self):
        if self._search is None:
            self._search = Search(self.parquet)
        return self._search

    def page(self, rows: list[int]) -> list[dict]:
        with self._lock:
            return self._records().data.take(rows).to_pylist()

    def by_id(self, uid: int) -> dict | None:
        # MVT geometry is quantised. Use the original point for copying coordinates.
        with self._lock:
            data = self._records().data
            position = pc.index(data["uid"], uid).as_py()
            if position < 0:
                return None
            return data.slice(position, 1).to_pylist()[0]

    def search(self, query: str) -> dict:
        with self._lock:
            return self._records().find(query)
