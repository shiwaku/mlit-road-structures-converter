"""変換済みファイルと年度別集計の突合。"""

import csv
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from rsdb import Problem
from rsdb.audit import audit, match_observations
from rsdb.pipeline import build
from rsdb.storage import connect, ingest


def csvrows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class AuditChecks(unittest.TestCase):
    def test_annual_and_no_unknown_denominator(self):
        with tempfile.TemporaryDirectory() as temp, closing(connect(":memory:")) as db:
            root = Path(temp)
            data = []
            for index, (grade, year) in enumerate(
                [("Ⅲ", 2024), ("Ⅰ", 2024), ("8", 2024), ("8", 0)]
            ):
                data.append(
                    {
                        "shisetsu_id": "sample-" + str(index),
                        "kanrisya_code": "0001" if index != 3 else None,
                        "syogen": {
                            "ichi": {"ido": 34.8, "keido": 133.0},
                            "kyouchou": 8.0 if index == 2 else 0,
                            "kanrisya": {"meisyou": "=TEST" if index != 3 else None},
                        },
                        "tenken": {"nendo": year, "kiroku": {"hantei_kubun": grade}},
                    }
                )
            path = root / "demo.json"
            path.write_text(json.dumps(data), encoding="utf8")
            ingest(db, "rsdb_bridge", path)
            output = build(db, ("rsdb_bridge",), root / "output", 9, report=lambda _: None)
            report = audit(output.parent)
            summary = csvrows(report / "summary.csv")
            self.assertEqual(len(summary), 1)
            self.assertEqual(summary[0]["取得行数"], "4")
            self.assertEqual(summary[0]["判定Ⅲ・Ⅳの割合（%）"], "50.0")
            self.assertEqual(summary[0]["目録との差"], "")
            self.assertEqual(summary[0]["DPF ID欠損"], "4")
            self.assertEqual(summary[0]["正の橋長延長あり"], "1")
            self.assertEqual(summary[0]["管理者区分・コード・名称の組数"], "2")
            by_manager = {r["管理者コード"]: r for r in csvrows(report / "by-manager.csv")}
            self.assertEqual(by_manager["0001"]["管理者名"], "'=TEST")
            self.assertEqual(by_manager["0001"]["施設レコード数"], "3")
            self.assertEqual(by_manager["0001"]["判定Ⅲ・Ⅳの割合（%）"], "50.0")
            self.assertEqual(by_manager[""]["判定保留"], "1")
            by_year = {r["代表点検年度"]: r for r in csvrows(report / "by-year.csv")}
            self.assertEqual(by_year["2024"]["施設レコード数"], "3")
            self.assertEqual(by_year["2024"]["判定保留"], "1")
            self.assertEqual(by_year["未確認"]["判定Ⅲ・Ⅳの割合（%）"], "")
            (output / "coverage.csv").write_bytes(b"truncated")
            with self.assertRaises(Problem):
                audit(output.parent)

    def test_row_link_and_unique_latest(self):
        key = ("rsdb_bridge", 15, "row-1")
        first = (*key, 1, 2018, 2, "0")
        second = (*key, 2, 2023, 1, None)
        match_observations(iter([first, second]), key, 2, (2023, 1, None))
        tie = (*key, 3, 2023, 4, "1")
        match_observations(iter([first, second, tie]), key, 3, (None, None, None))
        match_observations(iter([]), key, 0, (None, None, None))
        with self.assertRaises(Problem):
            match_observations(iter([first, second]), key, 2, (2018, 2, "0"))
        with self.assertRaises(Problem):
            match_observations(iter([second, first]), key, 2, (2023, 1, None))
        with self.assertRaises(Problem):
            match_observations(iter([first]), ("rsdb_bridge", 16, "row-1"), 1, first[4:])
        with self.assertRaises(Problem):
            match_observations(iter([]), key, 1, (None, None, None))
