"""旧版の門型標識から欠けた設置年度だけを、同一のArcGIS版から補う。"""

import json
import sys
from contextlib import closing

from . import ALL, ROOT, Problem, encode, quiet, timestamp
from .audit import audit
from .pipeline import build, last
from .sources import ArcGIS, Http, stable
from .storage import collect, connect, start, status

DS = "rsdb_overhead_signage"
TAG = "arcgis-current-full"


def supplement(db, temp):
    """同じ原典、同じ施設、同じ他属性を確認してから設置年度だけを反映する。"""
    before = status(db, DS)
    after = status(temp, DS)
    if not before or not after or not before["done"] or not after["done"]:
        raise Problem("門型標識の取得が完了していません。")
    base = json.loads(before["info"])
    other = json.loads(after["info"])
    if (
        base.get("source") != "arcgis"
        or "RSDB_syogen_setti_nendo" not in base.get("fields", [])
        or not base.get("version")
        or stable(base) != stable(other)
        or before["n"] != after["n"]
        or before["n"] != base["count"]
    ):
        raise Problem("原典の更新版・項目・件数が一致しません。別版の情報を混ぜずに中止します。")
    sql = "SELECT uid,payload FROM item WHERE ds=? ORDER BY uid"
    # 入替対象は年度列だけ。ID、位置、管理者、点検の差異があれば全体をロールバック。
    count = restored = present = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        if status(db, DS)["info"] != before["info"]:
            raise Problem("処理中にキャッシュが更新されました。")
        rows = db.execute(sql, (DS,))
        replacement = temp.execute(sql, (DS,))
        for original, new in zip(rows, replacement, strict=True):
            uid, payload = original
            item = json.loads(payload)
            corrected = json.loads(new["payload"])
            if uid != new["uid"] or corrected["uid"] != uid or item["dataset"] != DS:
                raise Problem("施設の識別子が一致しません。")
            count += 1
            changed = False
            for k in ("built_year", "built_year_raw"):
                if item[k] == corrected[k]:
                    continue
                if item[k] is not None:
                    raise Problem("既存の年度と原典が異なります。上書きしません。")
                item[k] = corrected[k]
                changed = True
            if item != corrected:
                raise Problem("設置年度以外の属性が一致しません。")
            present += item["built_year"] is not None
            if changed:
                db.execute(
                    "UPDATE item SET payload=? WHERE uid=? AND ds=?", (encode(item), uid, DS)
                )
                restored += 1
        if count != base["count"] or not present:
            raise Problem("設置年度を復元できません。件数と原典を確認してください。")
        if restored:
            base["installation_year_check"] = {
                "started": after["started"],
                "completed": after["updated"],
                "matched": count,
                "changed": restored,
                "valid_years": present,
            }
            db.execute(
                "UPDATE state SET info=?,updated=? WHERE ds=?", (encode(base), timestamp(), DS)
            )
    return count, restored, present


def repair(root=ROOT):
    work = root / "work" / TAG
    out = root / "out" / TAG / "all"
    old = last(out)
    manifest = json.loads((old / "manifest.json").read_text(encoding="utf8"))
    if (
        manifest["extent"] != "all_seven_source_counts_matched"
        or len(manifest["sources"]) != len(ALL)
        or {row["ds"] for row in manifest["sources"]} != set(ALL)
        or not (work / "cache.sqlite").exists()
    ):
        raise Problem("既定の全国7種を取得し、変換を完了してから実行してください。")
    with closing(connect(work / "cache.sqlite")) as db:
        for s in manifest["sources"]:
            st = status(db, s["ds"])
            if (
                not st
                or not st["done"]
                or st["n"] != s["n"]
                or json.loads(st["info"])["version"] != s["version"]
            ):
                raise Problem("検査済み出力とキャッシュが対応しません。")
        info = json.loads(status(db, DS)["info"])
        if "RSDB_syogen_setti_nendo" not in info["fields"] or not info.get("version"):
            raise Problem("原典に設置年度の列または版の情報がありません。")
        if not info.get("installation_year_check"):
            with closing(connect(work / "signage-installation.sqlite")) as temp:
                api = ArcGIS(Http(interval=1.2))
                # 最初に既存の版を登録し、collect側で通信前後の版・件数・項目を照合。
                start(temp, info, 0)
                collect(temp, api, DS)
                matched, restored, valid = supplement(db, temp)
                print(
                    f"門型標識 {matched:,}行一致、補完 {restored:,}行、有効な設置年度 {valid:,}行"
                )
                if not restored:
                    print("補完対象なし。既存の出力を維持します。")
                    return
        if not any(s.get("installation_year_check") for s in manifest["sources"]):
            new = build(db, ALL, out, max(map(int, manifest["tiles"])))
            print("検査済みの新しい出力", new)
        separate = out.parent / DS[5:]
        if (separate / "latest.json").is_file():
            prior = json.loads((last(separate) / "manifest.json").read_text(encoding="utf8"))
            if len(prior["sources"]) != 1 or prior["sources"][0]["ds"] != DS:
                raise Problem("門型標識の個別出力の種別を確認してください。")
            if not prior["sources"][0].get("installation_year_check"):
                one = build(db, (DS,), separate, max(map(int, prior["tiles"])))
                print("門型標識の個別出力", one)
    print("集計先", audit(out))


def main():
    quiet()
    try:
        repair()
    except Problem as exc:
        print("補完中断", exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("停止しました。同じコマンドで再開できます。", file=sys.stderr)
        return 130
    except Exception as exc:
        print("補完中断。入力版と取得状況をご確認ください。", type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
