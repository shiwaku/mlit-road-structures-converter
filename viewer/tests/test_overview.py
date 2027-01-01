"""Only aggregate cells and a restricted place index can enter the Pages bundle."""

import gzip
import json
import sys
from pathlib import Path
from unittest import TestCase

import pyarrow as pa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build_overview import OVERVIEW, mesh_counts
from catalog import KINDS


class PublicOverview(TestCase):
    def test_cells_have_counts_only(self):
        rows = [
            {
                "dataset": KINDS[0],
                "rating": 3,
                "lon": 139.71123,
                "lat": 35.65789,
                "pref_name": "東京都",
                "municipality": "例示区",
                "record_key": "not-public",
                "name": "not-public",
            }
            for _ in range(12)
        ]
        rows[0].update(rating=None, municipality="例示区個別住所１番地")
        rows[1].update(lon=None, lat=None)
        cells, places = mesh_counts(pa.Table.from_pylist(rows))
        self.assertEqual(cells, [[6985, 1782, 0, 1, 3, 10]])
        self.assertEqual(
            places,
            [
                ["東京都", 11, 6985, 1782, 6986, 1783],
                ["東京都例示区", 10, 6985, 1782, 6986, 1783],
            ],
        )

    def test_cross_check_against_published_verification(self):
        path = OVERVIEW.parents[2] / "reports" / "national-check.json"
        national = json.loads(path.read_bytes())
        data = json.loads(gzip.decompress(OVERVIEW.read_bytes()))
        self.assertEqual(data["records"], sum(v["records"] for v in national["datasets"].values()))
        totals = [0] * len(KINDS)
        for row in data["cells"]:
            for i in range(2, len(row), 2):
                totals[row[i] // 5] += row[i + 1]
        self.assertEqual(totals, [national["datasets"][k]["located"] for k in KINDS])
        self.assertEqual(data["located"], sum(totals))
