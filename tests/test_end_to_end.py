"""架空の応答で両経路の7種を全件処理し、ページ境界と出力を照合する。"""

import tempfile
import unittest
import urllib.parse
from contextlib import closing
from pathlib import Path

import pyarrow.parquet as pq

from rsdb import ALL, ARCGIS, DPF
from rsdb.pipeline import build, verify
from rsdb.sources import ArcGIS, GraphQL
from rsdb.storage import collect, connect


class FakeApi:
    def __init__(self):
        self.last_ds = None

    def read(self, url, query=None):
        if url == DPF:
            if "dataCatalog" in query:
                return {
                    "data": {
                        "dataCatalog": [
                            {
                                "id": "rsdb",
                                "datasets": [{"id": ds, "data_count": "3"} for ds in ALL],
                            }
                        ]
                    }
                }
            if "attributeFilter" in query:
                ds = next(ds for ds in ALL if '"' + ds + '"' in query)
                self.last_ds = ds
                batch = (4, 12)
                token = "resume"
            else:
                ds = self.last_ds
                batch = (17,)
                token = None
            rows = [
                {
                    "id": f"{ds}-TEST-{i}",
                    "metadata": {
                        "DPF:dataset_id": ds,
                        "RSDB:syogen.shisetsu.meisyou": "架空施設",
                        "RSDB:syogen.ichi.ido": 34.99,
                        "RSDB:syogen.ichi.keido": 135.5 + i * 0.001,
                        "RSDB:tenken.kiroku.hantei_kubun": "Ⅱ",
                        "RSDB:tenken.nendo": "2020",
                    },
                }
                for i in batch
            ]
            return {"data": {"getAllData": {"data": rows, "nextDataRequestToken": token}}}
        ds = url.removeprefix(ARCGIS).split("/")[0]
        u = urllib.parse.urlsplit(url)
        args = urllib.parse.parse_qs(u.query)
        if u.path.endswith("/FeatureServer"):
            return {"layers": [{"id": 0, "name": ds + "_points"}], "serviceItemId": ds}
        if u.path.endswith("/0"):
            cols = [
                "DPF_id",
                "DPF_dataset_id",
                "RSDB_syogen_shisetsu_meisyou",
                "RSDB_tenken_kiroku_hantei_kubun",
                "RSDB_tenken_nendo",
            ]
            return {
                "geometryType": "esriGeometryPoint",
                "objectIdField": "ObjectId",
                "fields": [{"name": k, "type": "esriFieldTypeString"} for k in cols],
                "editingInfo": {"lastEditDate": 123456},
                "maxRecordCount": 2,
            }
        if "returnCountOnly" in args:
            return {"count": 3}
        if args["where"] == ["1=1"]:
            batch = (4, 12)
        elif args["where"] == ["ObjectId>12"]:
            batch = (17,)
        else:
            raise AssertionError("予期しない抽出条件")
        return {
            "spatialReference": {"wkid": 4326},
            "features": [
                {
                    "attributes": {
                        "ObjectId": i,
                        "DPF_dataset_id": ds,
                        "DPF_id": f"{ds}-TEST-{i}",
                        "RSDB_syogen_shisetsu_meisyou": "架空施設",
                        "RSDB_tenken_kiroku_hantei_kubun": "Ⅱ",
                        "RSDB_tenken_nendo": 2020,
                    },
                    "geometry": {"x": 135.5 + i * 0.001, "y": 34.99},
                }
                for i in batch
            ],
        }


class IntegrationTests(unittest.TestCase):
    def test_all_seven_two_routes(self):
        comparisons = []
        with tempfile.TemporaryDirectory() as temp:
            for kind in (ArcGIS, GraphQL):
                api = kind(FakeApi())
                with closing(connect(":memory:")) as db:
                    for ds in ALL:
                        collect(db, api, ds, page_size=2, report=lambda x: None)
                    directory = build(db, ALL, Path(temp) / api.name, 10, report=lambda x: None)
                    manifest = verify(directory)
                    self.assertEqual(manifest["totals"]["records"], 21)
                    self.assertEqual(manifest["totals"]["inspections"], 21)
                    self.assertTrue(all(s["pages"] == 2 for s in manifest["sources"]))
                    data = pq.read_table(
                        directory / "facilities.parquet",
                        columns=["uid", "dataset", "name", "inspection_year", "rating", "geometry"],
                        use_threads=False,
                    )
                    comparisons.append(data.to_pylist())
        self.assertEqual(comparisons[0], comparisons[1])
