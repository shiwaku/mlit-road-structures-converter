"""門型標識の設置年度を同じ版の施設にだけ戻せるか、外部接続なしで確認する。"""

import json
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from rsdb import ALL, Problem, encode
from rsdb.normalize import normalize
from rsdb.pipeline import build, last, verify
from rsdb.repair import DS, TAG, repair, supplement
from rsdb.storage import connect, finish, put, start, status, summary


def fill(db, ds=DS, *, missing=False, version=42):
    info = {
        "source": "arcgis",
        "dataset": ds,
        "count": 3,
        "version": version,
        "url": "https://example.invalid/" + ds,
        "fields": ["RSDB_syogen_setti_nendo"] if ds == DS else ["RSDB_syogen_kasetsu_nendo"],
    }
    rows = []
    for i in range(3):
        attrs = {"DPF_id": str(i), "RSDB_shisetsu_id": str(i), "RSDB_tenken_nendo": 2023}
        if not missing and ds == DS:
            attrs["RSDB_syogen_setti_nendo"] = [1999, "2020", 9999][i]
        rows.append({"attributes": attrs, "geometry": {"x": 133.0 + i * 0.001, "y": 33.0}})
    put(db, start(db, info, 0), rows, "3")
    finish(db, ds)


class SignageTests(unittest.TestCase):
    def test_year_aliases(self):
        for field in ("RSDB_syogen_setti_nendo", "RSDB:syogen.setti.nendo", "設置年度"):
            row = normalize(DS, {"id": 1, field: 2012})
            self.assertEqual((row["built_year"], row["built_year_raw"]), (2012, "2012"))

    def test_restore_and_retry(self):
        with closing(connect(":memory:")) as db, closing(connect(":memory:")) as temp:
            fill(db, missing=True)
            fill(temp)
            self.assertEqual(supplement(db, temp), (3, 3, 2))
            self.assertEqual(supplement(db, temp), (3, 0, 2))
            self.assertEqual(summary(db, DS)["installation_year_check"]["valid_years"], 2)
            actual = [
                json.loads(r[0])["built_year"]
                for r in db.execute("SELECT payload FROM item ORDER BY fid")
            ]
            self.assertEqual(actual, [1999, 2020, None])

    def test_different_version(self):
        with closing(connect(":memory:")) as db, closing(connect(":memory:")) as temp:
            fill(db, missing=True)
            fill(temp, version=43)
            with self.assertRaises(Problem):
                supplement(db, temp)

    def test_changed_attribute_rolls_back(self):
        with closing(connect(":memory:")) as db, closing(connect(":memory:")) as temp:
            fill(db, missing=True)
            fill(temp)
            uid, raw = temp.execute(
                "SELECT uid,payload FROM item ORDER BY uid DESC LIMIT 1"
            ).fetchone()
            with temp:
                temp.execute(
                    "UPDATE item SET payload=? WHERE uid=?",
                    (encode({**json.loads(raw), "manager": "changed"}), uid),
                )
            with self.assertRaises(Problem):
                supplement(db, temp)
            self.assertTrue(
                all(
                    json.loads(r[0])["built_year"] is None
                    for r in db.execute("SELECT payload FROM item")
                )
            )
            self.assertNotIn("installation_year_check", json.loads(status(db, DS)["info"]))

    def test_offline_repair_all(self):
        with tempfile.TemporaryDirectory() as td, redirect_stdout(StringIO()):
            root = Path(td)
            parent = root / "out" / TAG / "all"
            with closing(connect(root / "work" / TAG / "cache.sqlite")) as db:
                for ds in ALL:
                    fill(db, ds, missing=True)
                original = build(db, ALL, parent, 9)
                single = parent.parent / DS[5:]
                initial = build(db, (DS,), single, 10)
            with closing(connect(root / "work" / TAG / "signage-installation.sqlite")) as temp:
                fill(temp)
            with patch("rsdb.repair.ArcGIS.info", side_effect=AssertionError("再通信を検出")):
                repair(root)
                corrected = last(parent)
                self.assertNotEqual(original, corrected)
                self.assertNotEqual(last(single), initial)
                individual = verify(last(single))
                self.assertIn("installation_year_check", individual["sources"][0])
                self.assertEqual(max(map(int, individual["tiles"])), 10)
                self.assertEqual(verify(original)["totals"]["records"], 21)
                fixed = verify(corrected)
                self.assertEqual(fixed["totals"]["records"], 21)
                self.assertEqual(
                    [s["ds"] for s in fixed["sources"] if s.get("installation_year_check")], [DS]
                )
                repair(root)
                self.assertEqual(last(parent), corrected)
                self.assertTrue((parent / "audit" / corrected.name / "summary.csv").is_file())
