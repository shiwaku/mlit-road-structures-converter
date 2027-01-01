# mlit-road-structures-converter

[全国道路施設点検データベース](https://www.rirs.or.jp/tenken-db/)の無償基礎項目を対象に、国土交通DPFの道路施設7種を **施設点のGeoParquet、点検明細のParquet、全国をまとめたPMTiles（MVT）** に変換する。道路リンクへの割り当てや通行可否の推定は行わない。

[選定理由と既存成果との分担](https://github.com/shiwaku/mlit-dpf-catalog/issues/10) ・ [仕様](docs/spec.md) ・ [配布前の列別確認](docs/distribution.md) ・ [検証記録](docs/validation.md)

**2026年12月31日、国土交通省のArcGISで公開された7種を取得し、821,815行すべてを照合した。** ローカル出力の施設GeoParquetは112.1 MB、点検明細は28.6 MB。位置が有効な821,781行をPMTiles（144.5 MB）に収録した。橋梁16行とトンネル18行は、形状を空にして施設表に残した。各ズームで施設換算件数が一致した。

- [全国の検証結果](docs/validation.md)と[件数の記録](reports/national-check.json)を参照。施設IDは種別間で191種類が重複する。異なる種別をまとめるときは `dataset` と `facility_id` を組み合わせる。出力内の地図や明細との結合には `uid` を使う。
- 門型標識18,791件のうち、設置年度を16,215件で確認した。取得元で空欄の2,576件は空欄のまま残した。[補完前後の検査](docs/validation.md#設置年度の補完前後の検査)で、施設点と点検明細に意図しない変更がないことを確認した。

## 公開データ

道路施設7種の公開データは「[全国道路施設点検データベース（基礎項目・7種）](https://github.com/shiwaku/shi-works-catalog/blob/main/catalog/jp-mlit/road-structures/README.md)」として **shi-works カタログに登録済み**。[STAC コレクション](https://catalog.shi-works.com/jp-mlit/road-structures/collection.json)のIDは `jp-mlit/road-structures`。

|ダウンロード|収録範囲（2026年12月31日取得分）|サイズ|
|---|---|---:|
|[GeoParquet](https://catalog.shi-works.com/jp-mlit/road-structures/jp-mlit-road-structures.parquet)|位置のない34件を含む全821,815件|42.2 MB|
|[PMTiles](https://catalog.shi-works.com/jp-mlit/road-structures/jp-mlit-road-structures.pmtiles)|位置のある821,781件|82.8 MB|

公開版には原典の施設IDや行政コード、点検明細を含めていない。GeoParquetの行番号 `row_id` は同じ版のタイルとの対応にだけ使う。

## 道路施設マップ

**[公開版を開く](https://shiwaku.github.io/mlit-road-structures-converter/)**　インストールとAPIキーは不要。Cloudflare R2のPMTilesで個々の施設を表示し、GeoParquetから表示範囲の件数、一覧、元の座標、全国検索の結果を取得する。検索語はブラウザ内で処理する。閲覧時にArcGISへの通信は発生しない。[公開版の使い方](viewer/README.md#公開版)

**ローカル版**　変換後に [viewer/start.cmd](viewer/start.cmd) をダブルクリックすると、このPCのブラウザで施設を確認できる。施設名や地名での全国検索、健全性と施設種別による絞り込み、表示範囲の一覧と施設詳細に対応。初回ビルドには Node.js 22.12 以上と npm を使う。別の出力を開く方法や背景地図の設定は[ビューアの使い方](viewer/README.md)を参照。

## 使い方

Python 3.12以上と [uv](https://docs.astral.sh/uv/) を使用する。PowerShellでこのディレクトリから実行する。データの変換にはブラウザ、Docker、WSL、tippecanoe は不要。

```powershell
uv run --locked python -m rsdb run
```

既定は[国土交通省が公開しているArcGISサービス](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/)を利用。APIキー不要。7種を順番に取得し、形式変換、件数・全タイル検査まで行う。終了時に表示されるフォルダを開く。中断時は同じコマンドで再開。低負荷で動くよう、リクエストは逐次、既定は1.2秒以上の間隔、1ページ500件、Windowsは通常より低いプロセス優先度で動く。提供側の制限がより厳しい場合はそちらを優先する。

|施設種別|データセットID|取得行数|地図に収録|9月の目録との差|
|---|---|---:|---:|---:|
|橋梁|`rsdb_bridge`|740,679|740,663|+230|
|トンネル|`rsdb_tunnel`|11,869|11,851|+5|
|大型カルバート|`rsdb_culvert`|10,092|10,092|+19|
|シェッド|`rsdb_shed`|3,670|3,670|+1|
|横断歩道橋|`rsdb_pedestrian_deck`|12,245|12,245|+2|
|門型標識|`rsdb_overhead_signage`|18,791|18,791|+22|
|特定道路土工構造物|`rsdb_earthwork`|24,469|24,469|+39|
|**合計**|**7種**|**821,815**|**821,781**|**+318**|

差は[2026年9月26日の保存目録](config/catalog-20260926.json)と比較した行数の増減。新設・撤去の内訳は分からない。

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

### 施設種別ごとに出力する

7種統合版を作った後で、1種ずつ軽いファイルに分ける場合に使う。元のAPIにアクセスせず、各種別の検査が終わるたびに `out/arcgis-current-full/<種別>/latest.json` が更新される。統合版はそのまま残る。

```powershell
$kinds = 'bridge','tunnel','culvert','shed','pedestrian_deck','overhead_signage','earthwork'
foreach ($kind in $kinds) {
    uv run --locked python -m rsdb build --only $kind
    if ($LASTEXITCODE -ne 0) { break }
}
```

### 2026年12月31日の初回試行版だけを補完する場合

旧版で門型標識を取得した場合、設置年度の入力列 `RSDB_syogen_setti_nendo` が施設の `built_year` に反映されていない。現行版で初めて取得した場合や、既に補完が済んだ場合は再実行不要。旧版の既定設定で7種を取得・変換し、検査が完了した後は次を1回実行する。

```powershell
uv run --locked python -m rsdb.repair
```

門型標識1種のみを別のキャッシュに取得し、取得元の版・件数・列名、全行のID、設置年度以外の属性を照合する。差異があれば補完を中止する。照合に成功した場合のみ、全国キャッシュの門型標識の空の年度列をまとめて補い、7種の統合版を再作成して検査・集計する。門型標識の単独版がある場合はそれも作り直す。旧出力も残す。中断したら同じコマンドで再開する。原典の版が変わったときは別の `--snapshot` で7種を取り直す。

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
|`facilities.parquet`|施設レコード、経度緯度、WKB Point、管理者、路線、架設・建設・完成・設置年度、判定など。位置不明行も残す|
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

[品質確認用のSQL](examples/quality.sql)では、点検年度・管理者別の集計、判定の原値、年の前後関係、施設IDの重複も確認できる。実行場所は `manifest.json` のある出力フォルダ。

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

## ライセンス

本リポジトリのソースコードは [MIT License](LICENSE) で公開しています。

Copyright (c) 2026 Yohei Shiwaku

全国道路施設点検データベースの原データと、本ツールで生成したGeoParquet・Parquet・PMTilesなどのデータには、このMIT Licenseは適用されません。利用・再配布の際は、[提供元の利用規約](https://road-structures-db.mlit.go.jp/manual/etsuran_kiyaku.pdf#page=7)と[配布前の確認事項](docs/distribution.md)をご確認ください。

## 出典・注意

出典　全国道路施設点検データベース（一般財団法人日本みち研究所、国土交通省）を加工。

このサービスは、国土交通データプラットフォームのAPI機能を使用していますが、最新のデータを保証するものではありません。

**公開前に対象列・提供方法別の条件を確認する。** 詳細DB、写真、署名付きURL、認証情報、入力ファイル、施設単位の変換結果はGitに含めない。変換コマンドがデータを自動公開することはない。GitHub Pagesには画面とプログラムを配置し、[公開用の施設データ](docs/distribution.md#道路施設マップの公開版)はR2から配信する。
