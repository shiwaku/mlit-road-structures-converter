"""Localhost-only static files, viewport index, search and PMTiles byte ranges."""

from __future__ import annotations

import argparse
import errno
import http.client
import json
import mimetypes
import re
import threading
import webbrowser
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import pyarrow as pa
from catalog import DEFAULT_OUTPUT, LOCAL_MAP, Catalog

DIST = Path(__file__).resolve().parent / "dist"


def byte_range(value: str, size: int) -> tuple[int, int]:
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
    if not match or size < 1:
        raise ValueError
    first, last = match.groups()
    if not first:
        if not last or int(last) == 0:
            raise ValueError
        return max(0, size - int(last)), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start > end:
        raise ValueError
    return start, end


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, catalog, **kwargs):
        self.catalog = catalog
        super().__init__(*args, **kwargs)

    def log_message(self, *_):
        # Keep search terms out of logs.
        pass

    def respond(self, code, size, mime, extra=None):
        self.send_response(code)
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()

    def send(self, value, mime="application/json; charset=utf-8", code=200):
        data = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        self.respond(code, len(data), mime)
        if self.command != "HEAD":
            self.wfile.write(data)

    def file(self, path: Path, mime: str, *, archive=False):
        length = path.stat().st_size
        start, end = 0, length - 1
        status = 200
        headers = {}
        if archive:
            headers["Accept-Ranges"] = "bytes"
            if "Range" in self.headers:
                try:
                    start, end = byte_range(self.headers["Range"], length)
                except ValueError:
                    return self.respond(416, 0, mime, {"Content-Range": f"bytes */{length}"})
                status = 206
                headers["Content-Range"] = f"bytes {start}-{end}/{length}"
        size = end - start + 1
        self.respond(status, size, mime, headers)
        if self.command == "HEAD":
            return
        with path.open("rb") as source:
            source.seek(start)
            while size:
                block = source.read(min(256 * 1024, size))
                if not block:
                    break
                self.wfile.write(block)
                size -= len(block)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A pan cancels in-flight range requests.
            pass
        except (OSError, ValueError, pa.ArrowException) as exc:
            print("データを読み込めませんでした。", type(exc).__name__, flush=True)
            self.send({"error": "データを読み込めませんでした。"}, code=500)

    def route(self):
        port = self.server.server_port
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.send({}, code=403)
        url = urlsplit(self.path)
        path = unquote(url.path)
        if path.startswith("/api/"):
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return self.send({}, code=403)
            cat = self.catalog
            if path == "/api/config":
                return self.send(cat.config())
            if cat.ready:
                if path == "/api/points":
                    return self.send(cat.points(), "application/octet-stream")
                if path == "/api/list":
                    value = parse_qs(url.query, max_num_fields=2).get("rows", [""])[0]
                    if not re.fullmatch(r"\d{1,9}(,\d{1,9}){0,49}", value):
                        return self.send({}, code=400)
                    rows = [int(i) for i in value.split(",")]
                    if max(rows) >= cat.info["located"]:
                        return self.send({}, code=400)
                    return self.send(cat.page(rows))
                if path == "/api/facility":
                    value = parse_qs(url.query, max_num_fields=2).get("uid", [""])[0]
                    if not re.fullmatch(r"[0-9]{1,16}", value):
                        return self.send({}, code=400)
                    item = cat.by_id(int(value))
                    return self.send(item, code=200 if item else 404)
                if path == "/api/search":
                    q = parse_qs(url.query, max_num_fields=2).get("q", [""])[0].strip()
                    if not q or len(q) > 80 or len(q.split()) > 6:
                        return self.send({"error": "検索語は80文字、6語までです。"}, code=400)
                    return self.send(cat.search(q))
                if path == "/api/roads.pmtiles":
                    return self.file(cat.tiles, "application/vnd.pmtiles", archive=True)
                if path == "/api/base.pmtiles" and cat.basemap:
                    return self.file(cat.basemap, "application/vnd.pmtiles", archive=True)
            return self.send({}, code=404)
        if path == "/":
            path = "/index.html"
        if not re.fullmatch(
            r"/(?:assets/)?[a-zA-Z0-9_-][a-zA-Z0-9_.-]*\.(?:html|js|css|svg|woff2|png)", path
        ):
            return self.send({}, code=404)
        asset = (DIST / path[1:]).resolve()
        if not asset.is_relative_to(DIST) or not asset.is_file():
            return self.send(b"Run npm ci and npm run build in viewer/.", "text/plain", 404)
        mime = {".js": "text/javascript", ".css": "text/css"}.get(asset.suffix)
        return self.file(
            asset, mime or mimetypes.guess_type(asset)[0] or "application/octet-stream"
        )


class MapServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets two running processes share the same port.
    allow_reuse_address = False


def create_server(catalog, port):
    return MapServer(("127.0.0.1", port), partial(Handler, catalog=catalog))


def matching_server(port, catalog):
    """A second launch can reuse a viewer serving the same output."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/api/config")
        response = connection.getresponse()
        return (
            response.status == 200
            and catalog.ready
            and json.loads(response.read(65_536)) == catalog.config()
        )
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description="道路施設マップのローカルサーバー")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="latest.json のあるフォルダ、または検証済みの出力版",
    )
    parser.add_argument("--basemap", type=Path, help="OpenMapTiles 形式の背景 PMTiles")
    parser.add_argument("--port", type=int, default=8785)
    parser.add_argument("--open", action="store_true", help="既定のブラウザで開く")
    opts = parser.parse_args()
    pa.set_cpu_count(2)
    pa.set_io_thread_count(2)
    if opts.basemap and not opts.basemap.is_file():
        parser.error("背景地図のファイルが見つかりません。")
    if not 0 <= opts.port <= 65_535:
        parser.error("ポート番号は0から65535までで指定してください。")
    try:
        cat = Catalog(opts.output, opts.basemap or LOCAL_MAP)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"検査済みの出力を確認してください。{exc}")
    if not cat.ready:
        print("地図の入力が見つかりません。--output の指定を確認してください。")
    if not (DIST / "index.html").is_file():
        print("viewer/ で npm ci と npm run build を実行してください。")
    try:
        listener = create_server(cat, opts.port)
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE:
            raise
        if opts.open and matching_server(opts.port, cat):
            webbrowser.open(f"http://127.0.0.1:{opts.port}/")
            return
        parser.error(f"ポート {opts.port} は使用中です。--port で別の番号を指定してください。")
    with listener as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"道路施設マップ  {url}  （Ctrl+C で終了）", flush=True)
        if opts.open:
            threading.Timer(0.4, webbrowser.open, [url]).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
