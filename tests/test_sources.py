"""外部HTTP通信を一切行わず取得条件、エラー処理と再開位置を検証する。"""

import gzip
import io
import json
import os
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

from rsdb import ALL, ARCGIS, DPF, Problem
from rsdb.sources import ArcGIS, GraphQL, Http, wait_time
from rsdb.storage import collect, connect, status

DS = "rsdb_tunnel"


def sample(i):
    return dict(
        id=str(i),
        metadata={
            "RSDB:syogen_ichi_ido": 35.65,
            "RSDB:syogen_ichi_keido": 139.7,
            "DPF:dataset_id": DS,
        },
    )


class Stub:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.called = []

    def read(self, url, query=None):
        self.called.append((url, query))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response


class ApiTests(unittest.TestCase):
    def test_arcgis_keyset(self):
        fields = [
            {"name": "ObjectId", "type": "esriFieldTypeOID"},
            {"name": "RSDB_shisetsu_id", "type": "esriFieldTypeString"},
            {"name": "DPF_downloadURLs", "type": "esriFieldTypeString"},
        ]
        fake = Stub(
            {"layers": [{"id": 2, "name": DS + "_points"}]},
            dict(
                fields=fields,
                geometryType="esriGeometryPoint",
                editingInfo=dict(lastEditDate=123),
                maxRecordCount=600,
            ),
            {"count": 2052},
            {
                "spatialReference": {"wkid": 4326},
                "features": [{"attributes": {"ObjectId": 62}}, {"attributes": {"ObjectId": 78}}],
            },
            {"features": [{"attributes": {"ObjectId": 79}}]},
        )
        api = ArcGIS(fake)
        info = api.info(DS)
        self.assertEqual(info["url"], ARCGIS + DS + "/FeatureServer/2")
        self.assertEqual(info["count"], 2052)
        self.assertEqual(info["version"], 123)
        self.assertNotIn("DPF_downloadURLs", info["fields"])
        _, token = api.page(info, None, 1000)
        self.assertEqual(token, "78")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(fake.called[-1][0]).query)
        self.assertEqual(query["resultRecordCount"], ["600"])
        self.assertEqual(query["outSR"], ["4326"])
        api.page(info, token, 300)
        self.assertIn("ObjectId%3E78", fake.called[-1][0])

    def test_wrong_layer_or_sr(self):
        api = ArcGIS(
            Stub({"layers": [{"id": 0, "name": "other"}]}, {"geometryType": "esriGeometryPolyline"})
        )
        with self.assertRaises(Problem):
            api.info(DS)
        api = ArcGIS(Stub({"features": [], "spatialReference": {"wkid": 3857}}))
        with self.assertRaises(Problem):
            api.page(
                {"url": ARCGIS, "oid": "ObjectId", "limit": 500, "fields": ["ObjectId"]}, None, 5
            )

    def test_gql_continuation(self):
        token = 'quoted"\\NEXT'
        fake = Stub(
            {
                "data": {
                    "dataCatalog": [{"id": "rsdb", "datasets": [{"id": DS, "data_count": "2"}]}]
                }
            },
            {"data": {"getAllData": {"data": [sample(1)], "nextDataRequestToken": token}}},
            {"data": {"getAllData": {"data": [sample(2)], "nextDataRequestToken": None}}},
        )
        api = GraphQL(fake)
        info = api.info(DS)
        self.assertEqual(info["count"], 2)
        _, cursor = api.page(info, None, 1000)
        api.page(info, cursor, 1)
        self.assertIn("size:500", fake.called[1][1])
        self.assertIn('"DPF:dataset_id"', fake.called[1][1])
        self.assertNotIn("attributeFilter", fake.called[2][1])
        self.assertIn(json.dumps(token), fake.called[2][1])

    def test_no_credential_in_url_output_or_redirect(self):
        http = Http(retries=0)
        marker = "mock-never-send"
        with patch.dict(os.environ, {"MLIT_API_KEY": marker}):
            with self.assertRaises(Problem):
                http.read(ARCGIS, "test")

            def respond(req, timeout):
                self.assertNotIn(marker, req.full_url)
                self.assertEqual(req.get_header("Apikey"), marker)
                f = io.BytesIO(json.dumps({"errors": [{"message": marker}]}).encode())
                f.headers = {}
                return f

            http.open = respond
            with self.assertRaises(Problem) as err:
                http.read(DPF, "test")
            self.assertNotIn(marker, str(err.exception))

            def redirect(req, timeout):
                raise urllib.error.HTTPError(DPF, 302, "private", {}, None)

            http.open = redirect
            with self.assertRaisesRegex(Problem, "302"):
                http.read(DPF, "test")

    def test_ratelimit_and_gzip(self):
        self.assertEqual(wait_time("12", 0), 12)
        with self.assertRaises(Problem):
            wait_time("600", 1)
        http = Http()

        def respond(req, timeout):
            self.assertFalse(req.has_header("Apikey"))
            if http.calls == 1:
                raise urllib.error.HTTPError(ARCGIS, 429, "", {"Retry-After": "8"}, None)
            f = io.BytesIO(gzip.compress(b'{"count":111}'))
            f.headers = {"Content-Encoding": "gzip"}
            return f

        http.open = respond
        with patch("rsdb.sources.time.sleep") as sleep:
            self.assertEqual(http.read(ARCGIS)["count"], 111)
            sleep.assert_any_call(8)
            self.assertEqual(http.calls, 2)


class Recorder:
    name = "graphql"

    def __init__(self, steps, count=4, version=1):
        self.steps = iter(steps)
        self.requests = []
        self.count = count
        self.version = version

    def info(self, ds):
        return dict(dataset=ds, count=self.count, source=self.name, version=self.version, url=DPF)

    def page(self, info, cursor, size):
        self.requests.append((cursor, size))
        s = next(self.steps)
        if isinstance(s, Exception):
            raise s
        return [sample(i) for i in s[0]], s[1]


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)

    def collect(self, api, cap=0):
        collect(self.db, api, DS, cap=cap, page_size=2, report=lambda _: None)

    def test_resume_and_completed_skip(self):
        with self.assertRaises(Problem):
            self.collect(Recorder([([1, 2], "page2"), Problem("切断")]))
        self.assertEqual(status(self.db, DS)["n"], 2)
        api = Recorder([([3, 4], None)])
        self.collect(api)
        self.collect(api)
        self.assertEqual(api.requests, [("page2", 2)])
        self.assertEqual(status(self.db, DS)["done"], 1)
        self.assertIsNone(status(self.db, DS)["cursor"])

    def test_duplicate_page_rolls_back(self):
        with self.assertRaises(Problem):
            self.collect(Recorder([([1, 2], "cursor"), ([3, 1], None)]))
        cur = status(self.db, DS)
        self.assertEqual((cur["cursor"], cur["n"], cur["done"]), ("cursor", 2, 0))
        self.assertEqual(self.db.execute("SELECT count(*) FROM item").fetchone()[0], 2)
        with self.assertRaises(Problem):
            self.collect(Recorder([], version=2))

    def test_missing_and_repeated_tokens(self):
        with self.assertRaises(Problem):
            self.collect(Recorder([([1, 2], None)]))
        with self.assertRaises(Problem):
            self.collect(Recorder([([1, 2], "a"), ([3, 4], "a")]))
        self.assertEqual(status(self.db, DS)["n"], 2)

    def test_cap_and_extra_records(self):
        api = Recorder([([1], "next")])
        self.collect(api, 1)
        self.assertEqual(api.requests, [(None, 1)])
        self.assertEqual(status(self.db, DS)["n"], 1)
        with self.assertRaises(Problem):
            self.collect(api)

    def test_catalog_changed_after_last_page(self):
        class Changed(Recorder):
            def page(self, *a):
                self.version += 1
                return super().page(*a)

        with self.assertRaises(Problem):
            self.collect(Changed([([1, 2], None)], count=2))
        self.assertEqual(status(self.db, DS)["done"], 0)

    def test_only_seven(self):
        self.assertEqual(len(ALL), 7)
        with self.assertRaises(Problem):
            ArcGIS(Stub()).info("unknown")
