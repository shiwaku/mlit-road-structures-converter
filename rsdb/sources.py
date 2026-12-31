"""匿名の国交省ArcGISと、認証付き国交DPF GraphQLの読み取り専用アダプター。"""

import gzip
import http.client
import json
import os
import re
import time
import urllib.request
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from urllib.parse import urlencode

from . import ALL, ARCGIS, DPF, Problem, encode

MAX_BYTES = 32 * 1024**2
RETRYABLE = {408, 425, 429, 500, 502, 503, 504}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def wait_time(value, attempt):
    delay = 2**attempt
    if value is not None:
        try:
            delay = max(
                delay,
                int(value)
                if value.isdigit()
                else parsedate_to_datetime(value).timestamp() - time.time(),
            )
        except (TypeError, ValueError, OverflowError):
            delay = max(60, delay)
    if delay > 300:
        raise Problem("待機指定が5分を超えたため中断。指定時間後に再開してください。")
    return delay


class Http:
    def __init__(self, interval=1.2, retries=3):
        self.open = urllib.request.build_opener(NoRedirect()).open
        self.last = None
        self.interval = max(1.1, interval)
        self.retries = retries
        self.calls = 0

    def read(self, url, query=None):
        headers = {
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
            "User-Agent": "mlit-road-structures-converter/0.1",
        }
        key = ""
        data = None
        if query is not None:
            if url != DPF:
                raise Problem("GraphQLの接続先が不正です。")
            key = os.getenv("MLIT_API_KEY", "").strip()
            if not key or not key.isascii() or not key.isprintable():
                raise Problem("GraphQLには環境変数 MLIT_API_KEY が必要です。")
            headers["apikey"] = key
            headers["Content-Type"] = "application/json"
            data = encode({"query": query}).encode("utf8")
        elif not url.startswith(ARCGIS):
            raise Problem("ArcGISの参照先が不正です。")
        req = urllib.request.Request(url, data=data, headers=headers)
        for attempt in range(self.retries + 1):
            retry_after = None
            if self.last is not None:
                time.sleep(max(0, self.interval - (time.monotonic() - self.last)))
            self.last = time.monotonic()
            self.calls += 1
            try:
                with self.open(req, timeout=60) as response:
                    stream = response
                    if response.headers.get("Content-Encoding", "").lower() == "gzip":
                        stream = gzip.GzipFile(fileobj=response)
                    raw = stream.read(MAX_BYTES + 1)
                    if len(raw) > MAX_BYTES:
                        raise Problem(
                            "1ページが32 MiBを超えました。--page-size を下げて再開してください。"
                        )
                if key and key.encode() in raw:
                    raise Problem("認証情報の混入を検知したため破棄しました。")
                obj = json.loads(raw)
                if not isinstance(obj, dict):
                    raise Problem("JSONオブジェクトが必要です。")
                if obj.get("errors"):
                    raise Problem("GraphQL エラー。クエリ・認証・継続トークンを確認してください。")
                if not obj.get("error"):
                    return obj
                code = obj["error"].get("code") if isinstance(obj["error"], dict) else None
                if code not in RETRYABLE:
                    raise Problem(
                        "ArcGISが処理を拒否しました。レイヤー定義と公開状態を確認してください。"
                    )
                reason = "ArcGIS 一時エラー"
            except HTTPError as e:
                reason = f"HTTP {e.code}"
                retry_after = e.headers.get("Retry-After") if e.headers else None
                e.close()
                if e.code not in RETRYABLE:
                    raise Problem(
                        reason + "。認証、規約または提供状況を確認してください。"
                    ) from None
            except (OSError, http.client.HTTPException, EOFError) as e:
                err = getattr(e, "reason", e)
                if isinstance(err, PermissionError):
                    raise Problem(
                        "ネットワークへの接続がOSに拒否されました。認証前の失敗です。"
                    ) from None
                reason = "ネットワーク接続に失敗"
            except (ValueError, UnicodeError):
                reason = "不完全なJSON応答"
            if attempt < self.retries:
                time.sleep(wait_time(retry_after, attempt))
        raise Problem(reason + "。同じコマンドで再開できます。")


def stable(info):
    return tuple(
        info.get(k)
        for k in ("dataset", "source", "count", "version", "url", "item", "oid", "fields")
    )


def check_dataset(ds):
    if ds not in ALL:
        raise Problem("対象外のデータセットです。")


class ArcGIS:
    name = "arcgis"

    def __init__(self, http):
        self.http = http

    def call(self, url, **params):
        return self.http.read(url + "?" + urlencode({"f": "json", **params}))

    def info(self, ds):
        check_dataset(ds)
        service = ARCGIS + ds + "/FeatureServer"
        meta = self.call(service)
        opts = meta.get("layers") or []
        layers = [entry for entry in opts if entry.get("name", "").lower() == ds + "_points"]
        if not layers and len(opts) == 1:
            layers = opts
        if len(layers) != 1 or not isinstance(layers[0].get("id"), int):
            raise Problem("点レイヤーを一意に選べません。")
        url = service + "/" + str(layers[0]["id"])
        layer = self.call(url)
        if layer.get("geometryType") != "esriGeometryPoint":
            raise Problem("点レイヤーではありません。")
        fields = {x["name"]: x["type"] for x in layer.get("fields", [])}
        oid = layer.get("objectIdField") or next(
            (k for k, v in fields.items() if v == "esriFieldTypeOID"), None
        )
        if not oid or not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", oid):
            raise Problem("ObjectID列を特定できません。")
        names = [
            k
            for k in fields
            if k.lower().startswith("rsdb_")
            or k.lower()
            in {
                "latitude",
                "longitude",
                "dpf_id",
                "dpf_ori_id",
                "dpf_dataset_id",
                "dpf_catalog_id",
                "dpf_title",
                "dpf_prefecture_code",
                "dpf_prefecture_name",
                "dpf_municipality_code",
                "dpf_municipality_name",
                "dpf_route_name",
                "dpf_last_update_datetime",
                "dpf_dpf_update_date",
            }
        ]
        if not any(k.lower().startswith("rsdb_") for k in names):
            raise Problem("RSDBの属性を確認できません。対応表を確認してください。")
        if not all(re.fullmatch(r"\w+", k) for k in names):
            raise Problem("異常な属性名です。")
        edit = layer.get("editingInfo") or {}
        stamp = (
            edit.get("dataLastEditDate")
            or edit.get("lastEditDate")
            or (meta.get("editingInfo") or {}).get("lastEditDate")
        )
        total = int(self.call(url + "/query", where="1=1", returnCountOnly="true")["count"])
        return dict(
            source=self.name,
            dataset=ds,
            count=total,
            url=url,
            oid=oid,
            fields=[oid, *names],
            item=meta.get("serviceItemId"),
            version=stamp,
            limit=min(1000, int(layer.get("maxRecordCount") or 500)),
        )

    def page(self, info, cursor, size):
        oid = info["oid"]
        last = int(cursor) if cursor is not None else None
        params = {
            "where": f"{oid}>{last}" if last is not None else "1=1",
            "outFields": ",".join(info["fields"]),
            "orderByFields": oid + " ASC",
            "outSR": "4326",
            "resultRecordCount": min(size, info["limit"]),
            "returnGeometry": "true",
        }
        res = self.call(info["url"] + "/query", **params)
        sr = res.get("spatialReference") or {}
        if sr and (sr.get("latestWkid") or sr.get("wkid")) != 4326:
            raise Problem("ArcGISが指定した座標系を返しませんでした。")
        rows = res.get("features")
        if not isinstance(rows, list):
            raise Problem("ArcGISのfeaturesがありません。")
        for row in rows:
            v = int(row["attributes"][oid])
            if last is not None and v <= last:
                raise Problem("ObjectIDが昇順でないため停止しました。")
            last = v
            row["_oid"] = str(v)
        return rows, (str(last) if rows else None)


class GraphQL:
    name = "graphql"

    def __init__(self, http):
        self.http = http

    def call(self, query):
        obj = self.http.read(DPF, query=query)
        if not isinstance(obj.get("data"), dict):
            raise Problem("GraphQLのdataを確認できません。")
        return obj["data"]

    def info(self, ds):
        check_dataset(ds)
        catalogs = self.call("query {dataCatalog(IDs:null){id datasets{id data_count}}}")[
            "dataCatalog"
        ]
        counts = [
            int(d["data_count"])
            for c in catalogs
            if c["id"] == "rsdb"
            for d in c["datasets"]
            if d["id"] == ds
        ]
        if len(counts) != 1:
            raise Problem("国交DPFの対象データセットを特定できません。")
        return dict(source=self.name, dataset=ds, count=counts[0], url=DPF, version=None, limit=500)

    def page(self, info, cursor, size):
        ds = info["dataset"]
        check_dataset(ds)
        args = (
            f"nextDataRequestToken:{encode(cursor)}"
            if cursor
            else 'term:"",attributeFilter:{attributeName:"DPF:dataset_id",is:' + encode(ds) + "}"
        )
        query = (
            "query {getAllData(size:"
            + str(min(size, 500))
            + ","
            + args
            + "){nextDataRequestToken data{id title metadata}}}"
        )
        node = self.call(query)["getAllData"]
        rows = node["data"]
        token = node.get("nextDataRequestToken") or None
        if token is not None and not isinstance(token, str):
            raise Problem("不明な継続トークンです。")
        if not isinstance(rows, list):
            raise Problem("GraphQLのdataが配列ではありません。")
        return rows, token
