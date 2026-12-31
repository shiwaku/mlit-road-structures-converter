"""施設の点と点検明細を別テーブルに出力する。"""

import csv
import json
import struct
from collections import Counter, defaultdict

import pyarrow as pa
import pyarrow.parquet as pq

from . import CREDIT, NOTICE, Problem, encode
from .regions import enrich, verify_keys

pa.set_cpu_count(1)
pa.set_io_thread_count(1)

TEXT = "record_key dataset category dpf_id facility_id facility_type_code name kana route manager manager_code manager_class office pref_code pref_name municipality_code municipality municipality_code_raw municipality_raw municipality_jis municipality_code6 municipality_code_status built_year_raw updated_raw position_source action_code"
FACILITIES = pa.schema(
    [("uid", pa.int64())]
    + [(key, pa.string()) for key in TEXT.split()]
    + [(key, pa.float64()) for key in ("length_m", "width_m", "lon", "lat")]
    + [
        ("built_year", pa.int16()),
        ("inspection_year", pa.int16()),
        ("rating", pa.int8()),
        ("inspection_count", pa.int32()),
        ("coordinate_disagreement", pa.bool_()),
        ("geometry", pa.binary()),
    ]
)
OBS = pa.schema(
    [
        ("uid", pa.int64()),
        ("dataset", pa.string()),
        ("record_key", pa.string()),
        ("seq", pa.int32()),
        ("inspection_year", pa.int16()),
        ("inspection_year_raw", pa.string()),
        ("rating", pa.int8()),
        ("rating_raw", pa.string()),
        ("action_code", pa.string()),
    ]
)


def source_meta(sources):
    return {
        "source": CREDIT,
        "notice": NOTICE,
        "data_sources": encode(
            [{k: v[k] for k in ("ds", "source", "url", "version", "updated")} for v in sources]
        ),
        "distribution": "ローカル検証用。原典・版・出力列ごとの再配布条件を別途確認",
    }


def export(db, folder, sources):
    datasets = [s["ds"] for s in sources]
    marks = ",".join("?" for _ in datasets)
    bbox = db.execute(
        f"SELECT min(x),min(y),max(x),max(y) FROM item WHERE ds IN ({marks})", datasets
    ).fetchone()
    if bbox[0] is None:
        raise Problem("有効位置が0件です。座標の項目名を確認してください。")
    meta = source_meta(sources)
    # GeoParquet 1.1 では crs を省略すると OGC:CRS84（経度、緯度）。null は指定しない。
    geo = {
        "version": "1.1.0",
        "primary_column": "geometry",
        "columns": {
            "geometry": {"encoding": "WKB", "geometry_types": ["Point"], "bbox": list(bbox)}
        },
    }
    f_schema = FACILITIES.with_metadata({**meta, "geo": encode(geo)})
    i_schema = OBS.with_metadata(meta)
    point = struct.Struct("<BIdd")
    totals = Counter()
    region = defaultdict(Counter)
    with (
        pq.ParquetWriter(
            folder / "facilities.parquet", f_schema, compression="zstd", compression_level=3
        ) as facilities,
        pq.ParquetWriter(
            folder / "inspections.parquet", i_schema, compression="zstd", compression_level=3
        ) as inspections,
    ):
        for source in sources:
            ds = source["ds"]
            unreadable = 0
            cur = db.execute("SELECT payload FROM item WHERE ds=? ORDER BY pref,uid", (ds,))
            while chunk := cur.fetchmany(4096):
                frows = []
                irows = []
                for (raw,) in chunk:
                    item = json.loads(raw)
                    enrich(item)
                    reports = item.pop("observations")
                    present = item["lon"] is not None
                    if not present:
                        unreadable += 1
                    item["geometry"] = (
                        point.pack(1, 1, item["lon"], item["lat"]) if present else None
                    )
                    frows.append(item)
                    for seq, obs in enumerate(reports, 1):
                        irows.append(
                            dict(
                                uid=item["uid"],
                                dataset=ds,
                                record_key=item["record_key"],
                                seq=seq,
                                **obs,
                            )
                        )
                    stats = region[ds, item["pref_code"] or "未確認"]
                    stats["records"] += 1
                    stats["located"] += int(present)
                    stats["no_location"] += int(not present)
                    stats["missing_facility_id"] += int(item["facility_id"] is None)
                    stats["coordinate_disagreement"] += int(item["coordinate_disagreement"])
                    stats["municipality_verified"] += int(item["municipality_jis"] is not None)
                    stats["municipality_zero_padded"] += int(
                        item["municipality_code_status"] == "padded"
                    )
                    stats["municipality_missing"] += int(
                        item["municipality_code_status"] == "missing"
                    )
                    stats["municipality_unverified"] += int(
                        item["municipality_code_status"] not in {"valid", "missing", "padded"}
                    )
                    stats["inspections"] += len(reports)
                    stats["rating_" + str(item["rating"] or "unknown")] += 1
                facilities.write_table(pa.Table.from_pylist(frows, schema=f_schema))
                if irows:
                    inspections.write_table(pa.Table.from_pylist(irows, schema=i_schema))
            if unreadable == source["n"]:
                raise Problem(f"{ds} の全件で位置が無効です。出力を中止します。")
    cols = [
        "records",
        "located",
        "no_location",
        "missing_facility_id",
        "coordinate_disagreement",
        "inspections",
        "rating_1",
        "rating_2",
        "rating_3",
        "rating_4",
        "rating_unknown",
        "municipality_verified",
        "municipality_zero_padded",
        "municipality_missing",
        "municipality_unverified",
    ]
    with (folder / "coverage.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["dataset", "pref_code", *cols])
        for (ds, pref), values in sorted(region.items()):
            writer.writerow([ds, pref, *[values[col] for col in cols]])
            totals.update(values)
    return {"bbox": list(bbox), **{k: totals[k] for k in cols}}


def verify_parquet(folder, totals):
    f = pq.ParquetFile(folder / "facilities.parquet")
    i = pq.ParquetFile(folder / "inspections.parquet")
    geo = json.loads(f.schema_arrow.metadata[b"geo"])
    if (
        f.metadata.num_rows != totals["records"]
        or i.metadata.num_rows != totals["inspections"]
        or geo["columns"]["geometry"]["bbox"] != totals["bbox"]
    ):
        raise Problem("Parquetの件数または範囲が一致しません。")
    verify_keys(f, totals)
    count = 0
    obs = 0
    low = [180, 90, -180, -90]
    for chunk in f.iter_batches(
        columns=["lon", "lat", "geometry", "inspection_count"], batch_size=8192, use_threads=False
    ):
        for x, y, g, n in zip(*(v.to_pylist() for v in chunk.columns), strict=True):
            obs += n
            if g is None:
                if x is not None or y is not None:
                    raise Problem("座標と空ジオメトリの不整合です。")
                continue
            if struct.unpack("<BIdd", g) != (1, 1, x, y):
                raise Problem("WKBが座標と一致しません。")
            low = [min(low[0], x), min(low[1], y), max(low[2], x), max(low[3], y)]
            count += 1
    if count != totals["located"] or obs != totals["inspections"] or low != totals["bbox"]:
        raise Problem("GeoParquetの有効点・点検数・範囲の再検査に失敗しました。")
