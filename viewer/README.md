# 道路施設マップ

**[GitHub Pages で地図を開く](https://shiwaku.github.io/mlit-road-structures-converter/)**　道路施設7種の分布、点検年度、健全性の判定などを地図と一覧で確認できます。

## 公開版

インストール、APIキー、ローカルサーバーは不要です。拡大した範囲の施設点、一覧、全国検索は国土交通省のArcGIS公開サービスから直接取得します。地図の操作で表示範囲が、全国検索を実行したときに検索語が同サービスに送信されます。画面下の「全国道路施設点検データベース」から出典を確認できます。

- 広域では、位置のある施設を緯度・経度各0.02度の区画にまとめて表示します。区画の中心で集計するため、表示範囲の端や提供元の更新に伴い、拡大後の施設点や一覧と数が異なる場合があります。
- 検索欄に地名を入れると地域の候補を表示します。候補は10件以上あり、地名の表記が条件に合った地域に限ります。
- 施設名・路線名・よみがななどを入力し、「全国から検索」を選ぶか Enter を押します。7種を順に照会し、候補を最大18件表示します。地名候補の表示だけでは外部に検索語を送りません。
- 通信に失敗した場合は「再試行」を選びます。標準地図は tiles.shi-works.com、淡色地図と航空写真は国土地理院から読み込みます。

[公開版のデータの扱い](../docs/distribution.md#道路施設マップの公開版)に、集計方法と問い合わせる項目を記載しています。

## ローカル版の起動

[変換処理](../README.md)の出力をこのPCのブラウザで確認できます。MapLibre GL JS で PMTiles を描き、GeoParquet で全国検索と表示範囲の集計を行います。

Windows では **[start.cmd](start.cmd) をダブルクリック**します。地図を開いている間は起動したウィンドウを残してください。終了はウィンドウで Ctrl+C です。初回のビルドには Node.js 22.12 以上と npm、Python 環境の準備には [uv](https://docs.astral.sh/uv/) を使います。画面の表示には WebGL 2 が必要です。

コマンドで初めて起動するときは、リポジトリのルートから次を実行します。PowerShell で npm.ps1 が制限されている場合は `npm.cmd` を使えます。

```powershell
cd viewer
npm ci
npm start
```

ビルド済みであれば、リポジトリのルートから次のコマンドだけで [道路施設マップ](http://127.0.0.1:8785/) を開けます。ブラウザを自動で開かずに使う場合は `--open` を省きます。

```powershell
uv run --locked python viewer/serve.py --open
```

## 入力の選択

- 既定では `out/arcgis-current-full/all/latest.json` から最新の検証済み出力を選びます。取得が済んでいない場合は先に[変換の手順](../README.md#使い方)を実行してください。
- `--output` には `latest.json` のあるディレクトリか、同一版の `manifest.json`、`facilities.pmtiles`、`facilities.parquet` が揃ったディレクトリを指定できます。起動時に検査記録と照合します。起動後に変換したデータを読むにはサーバーを再起動します。
- 試験取得を表示する例です。ポートが使用中なら `--port` で変更できます。

```powershell
uv run --locked python -m rsdb run --limit 10
uv run --locked python viewer/serve.py --output out/arcgis-current-limit10/all --port 8766 --open
```

## 地図の使い方

- **全域**　全国版は東京都中央区と江東区付近から開きます。右下の四隅のボタンで全域に移動します。広域の青い円を選ぶとその周辺を拡大します。ズーム11以上では健全性の判定ごとに色分けされた施設点が表示されます。
- **絞り込み**　健全性の判定と施設種別を組み合わせられます。どちらかの「すべて解除」を押してから、見たい項目だけを選べます。各項目の右側には、もう一方の条件を適用した件数を表示します。上部の合計は両方の条件に一致した表示範囲内の件数です。
- **全国検索**　施設名、よみがな、都道府県、市区町村、路線名に対応します。例として「東京都 中央区」のように空白で区切ると、すべての語を含む結果に絞れます。地域を選ぶと該当施設の分布範囲へ移動します。現在の絞り込みから外れる施設を選ぶと、絞り込みを解除して詳細を表示します。
- **施設一覧と詳細**　地図上の点または一覧から点検年度や管理者などを確認できます。点が重なる場合は矢印で選択を切り替えます。座標は施設表の値を緯度、経度の順に小数点以下5桁で表示・コピーします。点検時の判定から現在の通行可否は判断できません。
- **操作**　`/` で検索欄に移動し、上下キーと Enter で選択、Esc で閉じます。狭い画面では下部パネルのつまみをタップ、または上下にスワイプできます。背景地図メニューでダークモードを切り替えられます。URL の `#map=` にはズームと中心座標が入ります。

## ローカル版の表示範囲と通信

座標のないレコードは件数・一覧・検索の対象外です。件数は Web Worker が元の座標から集計します。全国版の初回読込では1件9バイトの集計用データを約7.4 MB読み込みます。施設タイルは範囲リクエストで読み込み、検索時には候補のみをブラウザへ返します。

サーバーは `127.0.0.1` のみで待ち受けます。検索語はローカルサーバーで処理し、アクセスログには残しません。現在地の取得は現在地ボタンを押したときだけ行います。

標準地図は [OpenStreetMap](https://www.openstreetmap.org/copyright) と [OpenMapTiles](https://openmaptiles.org/) を使用します。次の順に背景地図を選びます。

1. `--basemap` に指定した OpenMapTiles 形式の PMTiles
2. リポジトリと同じ親フォルダにある `japan-basemap-tile-pipeline/work/osm/openmaptiles-japan.pmtiles`
3. `tiles.shi-works.com` の日本のベクトルタイル

淡色地図と航空写真は[国土地理院のタイル](https://maps.gsi.go.jp/development/ichiran.html)を使います。外部の背景地図を使うと、表示範囲に対応するタイル番号が配信先に送られます。オフラインで使う場合はローカルの標準地図を用意してください。

施設の出典は[全国道路施設点検データベース](https://www.rirs.or.jp/tenken-db/)（一般財団法人日本みち研究所、国土交通省）です。施設データや個別の画面を外部に出す場合は[配布前の確認事項](../docs/distribution.md)を参照してください。

## 公開版のビルドと確認

次のコマンドを `viewer/` で実行し、[ローカルの確認用リンク](http://127.0.0.1:8786/)を開きます。

```powershell
npm ci
npm run build:pages
uv run --project .. --locked python -m http.server 8786 --bind 127.0.0.1 --directory site
```

`npm run test:pages` はテスト専用のサーバーを一時的に起動し、GitHub Pagesと同じパスで画面を検査します。Chromiumの準備は下記と同じです。通常のテストは架空の応答を使います。`RSDB_LIVE=1` を指定したときだけ国土交通省のArcGISと外部の背景地図を使います。

広域集計を更新するときは、先に全国7種の検査を終え、同じ版の検証記録を更新します。リポジトリのルートで `uv run --locked python viewer/build_overview.py` を実行し、`viewer/src/overview.json.gz` の件数・形式をテストで確認します。地図の公開時に施設データの一括取得は行いません。

[Pagesワークフロー](../.github/workflows/pages.yml)はPRでローカル版と公開版の検査を行い、main への反映後に `viewer/site/` のみを公開します。

## 開発とテスト

以下は `viewer/` で実行します。開発時は上記の Python サーバーをポート8785で起動し、別の端末で `npm run dev` を実行します。Vite が `/api/` をローカルサーバーに中継します。

```powershell
npm run build
npm test
uv run --project .. --locked python -m unittest discover -s tests
```

ブラウザテストは全国版を表示しているサーバーに対して実行します。Playwright 用 Chromium がなければ、初回に `npx playwright-core install chromium --only-shell` を実行するか、環境変数 `CHROMIUM_PATH` に Chromium の実行ファイルを指定してください。

```powershell
npm run test:browser
```

`RSDB_VIEWER_URL` でテスト対象のローカル URL を変更できます。ブラウザテストでは外部への通信を遮断します。画面の記録は Git の管理対象外の `test-results/` に保存します。
