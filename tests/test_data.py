"""実測値として扱わない極小の架空データ。"""

import csv
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import pyarrow.parquet as pq
from pmtiles.reader import MmapSource, all_tiles

from rsdb import ALL, Problem
from rsdb.normalize import normalize
from rsdb.pipeline import build, last, verify
from rsdb.storage import connect, ingest
from rsdb.tiles import DETAIL, decoded


def synthetic(ds, i):
    return {
        "id": str(i),
        "title": "テスト用施設",
        "metadata": {
            "DPF:dataset_id": ds,
            "DPF:prefecture_code": ["01"],
            "DPF:catalog_id": "rsdb",
            "DPF:downloadURLs": ["https://invalid.example/?signature=forbidden"],
            "RSDB:shisetsu_id": f"テスト{i}",
            "RSDB:syogen_ichi_ido": 30 + i * 0.1,
            "RSDB:syogen_ichi_keido": 130 + i * 0.2,
            "RSDB:syogen_kensetsu_nendo": 1991,
            "RSDB:tenken_nendo": 2025,
            "RSDB:tenken_kiroku_hantei_kubun": "Ⅲ",
        },
    }


class Values(unittest.TestCase):
    def test_dpf_dotted_columns(self):
        row = {
            "metadata.DPF:id": "test",
            "metadata.RSDB:syogen.ichi.ido": "35.7",
            "metadata.RSDB:syogen.ichi.keido": "139.6",
            "metadata.RSDB:syogen.kyouchou": "12.1",
            "metadata.RSDB:tenken.kiroku.hantei_kubun": "Ⅳ",
            "metadata.RSDB:tenken.nendo": "2025",
        }
        t = normalize(ALL[0], row)
        self.assertEqual(
            (t["lon"], t["lat"], t["rating"], t["length_m"], t["inspection_year"]),
            (139.6, 35.7, 4, 12.1, 2025),
        )

    def test_flat_and_nested(self):
        ds = ALL[0]
        a = synthetic(ds, 1)
        a["metadata"] = json.dumps(a["metadata"])
        t = normalize(ds, a)
        self.assertEqual((t["pref_code"], t["built_year"], t["rating"]), ("01", 1991, 3))
        self.assertNotIn("forbidden", json.dumps(t))
        obj = {
            "shisetsu_id": "35.1,140.1",
            "syogen": {
                "ichi": {"ido": 35.7, "keido": 139.6},
                "kyouchou": 11.1,
                "shisetsu": {"meisyou": "架空橋"},
            },
            "tenken": [
                {"nendo": 2020, "kiroku": {"hantei_kubun": "Ⅲ"}},
                {"nendo": 2025, "kiroku": {"hantei_kubun": "Ⅱ"}},
            ],
        }
        nested = normalize(ds, obj)
        self.assertEqual(
            (nested["lon"], nested["lat"], nested["name"], nested["length_m"]),
            (139.6, 35.7, "架空橋", 11.1),
        )
        self.assertEqual(
            (nested["rating"], nested["inspection_count"], nested["inspection_year"]), (2, 2, 2025)
        )
        self.assertEqual(nested["observations"][0]["rating"], 3)

    def test_zero_noninteger_invalid_rating(self):
        t = normalize(
            ALL[1],
            {
                "attributes": {
                    "DPF_id": "test",
                    "RSDB_tenken_nendo": 0,
                    "RSDB_tenken_kiroku_hantei_kubun": "8",
                    "RSDB_syogen_enchou": "-1",
                    "RSDB_shisetsu_id": "35,139",
                    "RSDB_syogen_ichi_keido": 0,
                    "RSDB_syogen_ichi_ido": 0,
                }
            },
        )
        self.assertEqual(t["position_source"], "outside_or_invalid")
        self.assertTrue(
            all(t[k] is None for k in ("lat", "lon", "rating", "length_m", "inspection_year"))
        )
        self.assertEqual(t["observations"][0]["rating_raw"], "8")
        self.assertEqual(t["observations"][0]["inspection_year_raw"], "0")

    def test_geometry_preference_and_disagreement(self):
        obj = {
            "attributes": {
                "DPF_id": "test",
                "RSDB_syogen_ichi_ido": "35",
                "RSDB_syogen_ichi_keido": "138",
            },
            "geometry": {"x": 139, "y": 35},
        }
        t = normalize(ALL[5], obj)
        self.assertEqual(t["position_source"], "arcgis_4326")
        self.assertTrue(t["coordinate_disagreement"])
        self.assertEqual(t["lon"], 139)
        self.assertEqual(t["inspection_count"], 0)

    def test_foreign_dataset_missing_id_bad_json_unpaired_arrays(self):
        for row in (
            synthetic(ALL[0], 1),
            {},
            {"id": "a", "metadata": "??"},
            {"id": "test", "metadata": {"RSDB:tenken_nendo": [2024, 2025]}},
        ):
            with self.assertRaises(Problem):
                normalize(ALL[2], row)

    def test_ambiguous_latest(self):
        obj = {
            "shisetsu_id": "test",
            "tenken": [
                {"nendo": 2025, "kiroku": {"hantei_kubun": "Ⅱ"}},
                {"nendo": 2025, "kiroku": {"hantei_kubun": "Ⅲ"}},
            ],
        }
        t = normalize(ALL[4], obj)
        self.assertEqual(t["inspection_count"], 2)
        self.assertIsNone(t["rating"])


class Conversion(unittest.TestCase):
    def test_complete_local_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db:
            base = Path(tmp)
            for i, ds in enumerate(ALL):
                f = base / (ds + ".ndjson")
                r = synthetic(ds, i)
                no_pos = synthetic(ds, 999)
                no_pos["metadata"]["RSDB:syogen_ichi_ido"] = None
                f.write_text(json.dumps(r) + "\n" + json.dumps(no_pos) + "\n", encoding="utf-8")
                ingest(db, ds, f)
                ingest(db, ds, f)
            dest = build(db, ALL, base / "out", 12, report=lambda _: None)
            self.assertEqual(dest, last(base / "out"))
            m = verify(dest)
            self.assertEqual(m["extent"], "local_input")
            self.assertEqual(m["totals"]["located"], 7)
            self.assertEqual(m["totals"]["no_location"], 7)
            f = pq.read_table(dest / "facilities.parquet", use_threads=False)
            i = pq.read_table(dest / "inspections.parquet", use_threads=False)
            self.assertEqual(f.num_rows, 14)
            self.assertEqual(i.num_rows, 14)
            self.assertEqual(set(f["uid"].to_pylist()), set(i["uid"].to_pylist()))
            self.assertEqual(len(set(f["uid"].to_pylist())), 14)
            self.assertTrue(all(0 <= uid < 2**53 for uid in f["uid"].to_pylist()))
            with (dest / "coverage.csv").open(encoding="utf-8-sig", newline="") as fp:
                self.assertEqual(len(list(csv.DictReader(fp))), 7)
            expected = {r["uid"] for r in f.to_pylist() if r["lon"] is not None}
            sets = {}
            with (dest / "facilities.pmtiles").open("rb") as out:
                for (z, _, _), data in all_tiles(MmapSource(out)):
                    for layer, uid, attrs in decoded(data):
                        if z >= DETAIL:
                            self.assertEqual(layer, "facilities")
                            self.assertEqual(attrs["rating"], 3)
                            self.assertIn(attrs["dataset"], ALL)
                            sets.setdefault(z, set()).add(uid)
            self.assertEqual(sets, {z: expected for z in range(DETAIL, 13)})
            (dest / "coverage.csv").write_text("intentionally corrupted")
            with self.assertRaises(Problem):
                verify(dest)

    def test_reject_partial_or_no_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp, closing(connect(":memory:")) as db:
            base = Path(tmp)
            file = base / "a.json"
            file.write_text(json.dumps([dict(shisetsu_id="35,139")]))
            ingest(db, ALL[0], file)
            with self.assertRaises(Problem):
                build(db, ALL, base / "out", 12)
            with self.assertRaises(Problem):
                build(db, ALL[:1], base / "out", 12)
            self.assertFalse((base / "out/latest.json").exists())
