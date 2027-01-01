import http.client
import json
import struct
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalog import ATTRS, KINDS, Catalog, coordinates, dataset_directory
from serve import byte_range, create_server, matching_server


class RangeTests(TestCase):
    def test_ranges(self):
        for raw, pair in [
            ("bytes=0-0", (0, 0)),
            ("bytes=1-6", (1, 6)),
            ("bytes=8-50", (8, 9)),
            ("bytes=2-", (2, 9)),
            ("bytes=-3", (7, 9)),
            ("bytes=-23", (0, 9)),
        ]:
            self.assertEqual(byte_range(raw, 10), pair)
        for bad in ["bytes=0-1,3-4", "bytes=12-", "bytes=-", "bytes=-0", "items=0-1", "bytes=3-1"]:
            with self.assertRaises(ValueError):
                byte_range(bad, 10)

    def test_bounds(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for invalid in ("../other", "version/folder", ".", ".building-a"):
                (root / "latest.json").write_text(json.dumps({"directory": invalid}))
                with self.assertRaises(ValueError):
                    dataset_directory(root)

    def test_mismatched_snapshot(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            catalog = fixture(root)
            latest = root / "latest.json"
            latest.write_text(json.dumps({"directory": "version", "manifest_sha256": "incorrect"}))
            with self.assertRaises(ValueError):
                Catalog(root, None)
            record = catalog.directory / "manifest.json"
            info = json.loads(record.read_bytes())
            info["files"]["facilities.pmtiles"]["sha256"] = "incorrect"
            record.write_text(json.dumps(info), encoding="utf-8")
            with self.assertRaises(ValueError):
                Catalog(catalog.directory, None)

    def test_bad_codes(self):
        table = pa.table({"lon": [137.0], "lat": [36.0], "dataset": ["bad"], "rating": [1]})
        with self.assertRaises(ValueError):
            coordinates(table)


def fixture(root):
    (root / "latest.json").write_text('{"directory":"version"}')
    data = root / "version"
    data.mkdir()
    tile = data / "facilities.pmtiles"
    tile.write_bytes(b"0123456789")
    parquet = data / "facilities.parquet"
    rows = []
    for i in range(4):
        row = dict.fromkeys(ATTRS)
        row.update(
            uid=2**51 + i,
            lon=None if i == 1 else 130.5 + i,
            lat=None if i == 1 else 34 + i,
            dataset=KINDS[i],
            name=["架空橋", "位置欠落", "試験設備", "試験設備二号"][i],
            kana="カクウバシ" if i == 0 else None,
            route="調査Ａ１",
            pref_name="架空県",
            municipality="例示市",
            rating=None if i == 2 else i + 1,
        )
        rows.append(row)
    table = pa.Table.from_pylist(rows)
    pq.write_table(table, parquet)
    record = {
        "generated": "2026-01-01T00:00:00Z",
        "source_notice": "test",
        "api_notice": "test",
        "sources": [{"source": "sample"}],
        "totals": {"records": 4, "located": 3, "bbox": [130.5, 34, 133.5, 37]},
        "files": {f.name: {"bytes": f.stat().st_size} for f in (tile, parquet)},
    }
    (data / "manifest.json").write_text(json.dumps(record), encoding="utf-8")
    return Catalog(root, tile)


class LocalViewer(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = fixture(Path(temp.name))
        self.server = create_server(self.catalog, 0)
        worker = Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.server.shutdown)

    def get(self, path, headers=None, status=200, method="GET"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            conn.request(method, path, headers=headers or {})
            result = conn.getresponse()
            self.assertEqual(result.status, status)
            return dict(result.getheaders()), result.read()
        finally:
            conn.close()

    def test_visual_index(self):
        config = json.loads(self.get("/api/config")[1])
        self.assertEqual(config["records"], 4)
        self.assertEqual(config["located"], 3)
        body = self.get("/api/points")[1]
        xs, ys = struct.unpack_from("<iii", body), struct.unpack_from("<iii", body, 12)
        self.assertEqual(xs, (1305000000, 1325000000, 1335000000))
        self.assertEqual(ys, (340000000, 360000000, 370000000))
        self.assertEqual(body[24:], bytes([1, 10, 19]))

    def test_lookup(self):
        items = json.loads(self.get("/api/list?rows=2,0,1")[1])
        self.assertEqual([i["uid"] for i in items], [2**51 + 3, 2**51, 2**51 + 2])
        item = json.loads(self.get("/api/facility?uid=" + str(2**51 + 2))[1])
        self.assertEqual(item, items[-1])
        self.get("/api/facility?uid=0", status=404)
        self.get("/api/list?rows=3", status=400)
        self.get("/api/list?rows=1,-1", status=400)
        self.get("/api/list?rows=", status=400)

    def test_search(self):
        def find(q):
            return json.loads(self.get("/api/search?" + urlencode({"q": q}))[1])

        self.assertEqual(find("架空県 例示市")["count"], 3)
        self.assertEqual(find("例示市")["regions"][0]["bounds"], [130.5, 34, 133.5, 37])
        self.assertEqual(find("位置欠落")["count"], 0)
        self.assertEqual(find("かくうばし")["items"][0]["name"], "架空橋")
        self.assertEqual(find("A1")["count"], 3)
        self.assertEqual(find("試験設備")["items"][0]["name"], "試験設備")
        self.get("/api/search?q=" + "x" * 81, status=400)

    def test_reuse_viewer(self):
        self.assertTrue(matching_server(self.server.server_port, self.catalog))
        alternative = Catalog(self.catalog.directory, None)
        self.assertFalse(matching_server(self.server.server_port, alternative))

    def test_http(self):
        for source in ("roads", "base"):
            route = f"/api/{source}.pmtiles"
            headers, body = self.get(route, {"Range": "bytes=2-5"}, status=206)
            self.assertEqual(body, b"2345")
            self.assertEqual(headers["Content-Range"], "bytes 2-5/10")
            self.assertEqual(headers["Accept-Ranges"], "bytes")
            self.assertEqual(self.get(route, method="HEAD")[1], b"")
            self.get(route, {"Range": "bytes=10-"}, status=416)
        self.get("/api/config", {"Host": "other.invalid"}, status=403)
        self.get("/api/points", {"Sec-Fetch-Site": "cross-site"}, status=403)
        for path in (
            "/api/../catalog.py",
            "/api/version/manifest.json",
            "/assets/..%2flatest.json",
            "/.env",
        ):
            self.get(path, status=404)
