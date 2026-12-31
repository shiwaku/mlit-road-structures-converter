# mlit-road-structures-converter

[全国道路施設点検データベース](https://www.rirs.or.jp/tenken-db/)の無償基礎項目を対象に、国土交通DPFの道路施設7種を **施設点のGeoParquet、点検明細のParquet、全国をまとめたPMTiles（MVT）** に変換する。道路リンクへの割り当てや通行可否の推定は行わない。

[選定理由と既存成果との分担](https://github.com/shiwaku/mlit-dpf-catalog/issues/10) ・ [仕様](docs/spec.md) ・ [配布前の列別確認](docs/distribution.md) ・ [検証記録](docs/validation.md)

**2026年12月31日現在、全国7種の取得・検証中。** 国土交通省のArcGISで橋梁740,679件を確認し、取得を開始した。下表は過去の目録の参考値で、現在の取得結果とは区別する。地域標本2件（計1,408行）で出力を検証済み。現行GraphQLの全件取得と再配布条件は確認中。全国ファイルの公開は行っていない。

## 使い方

Python 3.12以上と [uv](https://docs.astral.sh/uv/) を使用する。PowerShellでこのディレクトリから実行する。ブラウザ、Docker、WSL、tippecanoe は不要。

```powershell
uv run --locked python -m rsdb run
```

既定は[国土交通省が公開しているArcGISサービス](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/)を利用。APIキー不要。7種を順番に取得し、形式変換、件数・全タイル検査まで行う。終了時に表示されるフォルダを開く。中断時は同じコマンドで再開。低負荷で動くよう、リクエストは逐次、既定は1.2秒以上の間隔、1ページ500件、Windowsは通常より低いプロセス優先度で動く。提供側の制限がより厳しい場合はそちらを優先する。

|種別|データセットID|2026-09-26の保存目録|
|---|---|---:|
|橋梁|`rsdb_bridge`|740,449|
|トンネル|`rsdb_tunnel`|11,864|
|大型カルバート|`rsdb_culvert`|10,073|
|シェッド|`rsdb_shed`|3,669|
|横断歩道橋|`rsdb_pedestrian_deck`|12,243|
|門型標識|`rsdb_overhead_signage`|18,769|
|特定道路土工構造物|`rsdb_earthwork`|24,430|

### 先に少量だけ確認する場合

```powershell
uv run --locked python -m rsdb probe
uv run --locked python -m rsdb run --limit 10
uv run --locked python -m rsdb run --only tunnel culvert --limit 30
```

`probe` は各種最大3行で位置・識別子・管理者などの有無を確認する。件数と属性名だけを `work/` に記録。試験取得は全件とは別の場所に保存。種別の指定は `bridge` でも `rsdb_bridge` でもよい。

### 国交DPFのGraphQLを使う場合

環境変数 `MLIT_API_KEY` を設定済みのシェルで実行する。既存の他プロジェクトからキーを自動コピーしない。ローカルの `.env` を使う場合は `.env.example` を参考にし、`uv run --env-file .env --locked ...` とする。

```powershell
uv run --locked python -m rsdb probe --source graphql
uv run --locked python -m rsdb run --source graphql
```

[公式MCP](https://github.com/MLIT-DATA-PLATFORM/mlit-dpf-mcp)と[既存の取得実装](https://github.com/shiwaku/boring-data-converter/blob/main/scripts/02_fetch_metadata.py)の方式を参照。2経路は別のキャッシュに保存し、件数を合算しない。APIキーを送るのは国交DPFの固定HTTPSエンドポイントに限る。

### 進捗確認、再検査、更新

```powershell
uv run --locked python -m rsdb status
uv run --locked python -m rsdb verify
uv run --locked python -m rsdb run --snapshot 2027-01
```

`--source`、`--snapshot`、`--limit`、`--only` は対象のコマンドと同じ指定を使う。既定の取得版名は `current`。取得完了した版を再実行するとキャッシュを再利用する。翌月の更新、件数や版の変化、GraphQLの継続トークン失効時は新しい `--snapshot` を指定。完了分を残して再取得する。実行中の並列起動は避ける。

- `fetch` は取得だけ、`build` は既存キャッシュの変換だけを行う。
- 7種の取得後に `uv run --locked python -m rsdb build --only tunnel` を実行すると、再通信せずトンネル単独のGeoParquet・PMTilesを `out/arcgis-current-full/tunnel/` 以下に作成できる。ほかの施設も同様に指定できる。
- `--page-size 250 --interval 2` でさらに負荷を抑えられる。
- `--max-zoom 12` が既定。指定範囲は9〜14。詳細はオーバーズームで利用可能。
- `--root` でキャッシュ・成果物の親ディレクトリを変更できる。

### 2026年12月31日の初回試行版だけを補完する場合

旧版で門型標識を取得した場合、設置年度の入力列 `RSDB_syogen_setti_nendo` が施設の `built_year` に反映されていない。現行版で初めて取得する場合は補完不要。旧版の既定設定で7種を取得・変換し、検査が完了した後は次を1回実行する。

```powershell
uv run --locked python -m rsdb.repair
```

門型標識1種のみを別のキャッシュに取得し、取得元の版・件数・列名、全行のID、設置年度以外の属性を照合する。差異があれば補完を中止する。照合に成功した場合のみ、全国キャッシュの門型標識の空の年度列をまとめて補い、7種の出力と検査・集計をやり直す。旧出力も残す。中断したら同じコマンドで再開する。原典の版が変わったときは別の `--snapshot` で7種を取り直す。

### 手元の入力を使う場合

```powershell
uv run --locked python -m rsdb ingest --only bridge --input raw/metadata_rsdb_bridge.ndjson --snapshot survey
uv run --locked python -m rsdb ingest --input raw/seven --snapshot imported
```

単一ファイルまたは種別ごとに `rsdb_bridge.ndjson` 等を置いたフォルダを指定する。UTF-8のNDJSON・JSONL・CSV、小規模なJSON・GeoJSONが対象。ローカル取込の検証では `verify --source local` を用いる。全国の取得確認と区別して `local_input` と表示する。

## 成果物

既定では `out/arcgis-current-full/all/latest.json` の `directory` が、同じ親フォルダにある最新の検査済み版を指す。全データセットがそろい、検査が成功するまでこの参照は更新しない。生成の途中で失敗したフォルダには `.building-` が付く。

|ファイル|内容|
|---|---|
|`facilities.parquet`|施設レコード、経度緯度、WKB Point、管理者、路線、架設・建設年度、判定など。位置不明行も残す|
|`inspections.parquet`|明示された点検情報を縦持ちで保存。年度・判定の原値も保持。施設点とは `uid` で結合|
|`facilities.pmtiles`|PMTiles v3 / MVT。z4〜8 は `summary`、z9〜指定上限は `facilities`。有効位置のみ|
|`coverage.csv`|UTF-8 BOM付き。種別・都道府県別の件数、位置・ID欠損、判定区分の内訳|
|`manifest.json`|取得先、取得時刻、件数、版、ズーム別検査、ファイルサイズとSHA-256|

### 取得後の照合と点検年度別の集計

```powershell
uv run --locked python -m rsdb.audit
```

既定の全国版を読み取り、`out/arcgis-current-full/all/audit/<版>/` に次を出力する。別の取得版は `python -m rsdb.audit out/取得版/all` のように `latest.json` のあるフォルダを指定する。

- `summary.csv` は施設種別ごとの行数、位置欠損、施設ID重複、収録都道府県数、市区町村コードの検査結果、判定内訳。全7種が取得元の件数と一致する場合だけ保存目録との差を表示する。
- `by-year.csv` は施設行に採用した点検年度別の判定内訳。Ⅲ・Ⅳの割合は判定Ⅰ〜Ⅳのある行だけを分母とし、該当行がない年は空欄とする。
- `by-manager.csv` は種別・管理者区分・管理者コード・名称別の件数と判定内訳。区分やコードが同じでも名称の異なる行は分ける。空欄も集計に含め、コード列は文字列として読む。表計算ソフトで数式と解釈され得るセルは先頭にアポストロフィを付ける。元の値は施設のParquetに残す。
- `checks.json` は上記集計の照合記録。施設と点検明細の種別・ID・連番・代表判定を1件ずつ照合し、都道府県別の件数も検査する。

各CSVはUTF-8 BOM付き。市区町村別の集計には施設点の `municipality_jis` を使用できる。未確認のコードは空欄で、元の値は `municipality_code_raw` に保持する。管理者と所在地の自治体は一致するとは限らない。[補正の規則と限界](docs/spec.md#市区町村コードを安全に結合する)も参照。

### DuckDBでの集計例

```sql
SELECT dataset, pref_code, count(*) AS records, count(geometry) AS located,
       count(rating) AS rated, count(*) FILTER (WHERE rating IN (3,4)) AS iii_iv,
       round(100.0 * count(*) FILTER (WHERE rating IN (3,4))
             / nullif(count(rating), 0), 1) AS iii_iv_pct
FROM read_parquet('facilities.parquet')
GROUP BY 1, 2 ORDER BY 1, 2;
```

分母は判定Ⅰ〜Ⅳのある行に限定する。点検年度の異なる施設を比較する場合は年度別にも分ける。施設数を数える際は点検明細との1対多結合で行が増える点に注意。

## テスト

```powershell
uv run --locked python -m unittest discover -s tests -v
```

## 出典・注意

出典　全国道路施設点検データベース（一般財団法人日本みち研究所、国土交通省）を加工。

このサービスは、国土交通データプラットフォームのAPI機能を使用していますが、最新のデータを保証するものではありません。

**公開前に対象列・提供方法別の条件を確認する。** 詳細DB、写真、署名付きURL、認証情報、入力ファイル、生成物はGitに含めない。自動公開・外部配信は行わない。
