# 検証記録（2026年12月31日）

## 結論

7種の取得と変換を実装し、CLIの出力を公開された橋梁の地域標本で検査した。国土交通省のArcGISから全国7種の実データの取得を開始した。現行GraphQLの応答と利用枠、全国の対象範囲と配布条件は未確認。

|検証の対象|観測・処理した件数|解釈|
|---|---:|---|
|保存した国交DPFのカタログ|7データセット、821,497件|2026年9月26日時点の[目録の抜粋](../config/catalog-20260926.json)|
|ArcGIS公開サービス|7サービス|名称を確認。トンネルの点レイヤーで施設ID、位置、点検年度、判定区分などの定義を確認|
|別環境で実施中のArcGIS取得|橋梁740,679件を照会|初回500件で施設ID・位置を確認。処理中の件数は完了時の件数と区別する|
|開発環境での初回接続試験|GraphQL・ArcGIS各1回|トンネルを入口に接続を試みた。[通信記録](../reports/network.json)。認証可否は不明。7種類すべてで別々に失敗したという意味ではない|
|全国版の処理|7種を指定|取得・照合が完了した時点で集計する|
|八潮市の橋梁|182件|公開されたxROADの保存標本。国交DPFから直接取得した件数と分けた|
|東京23区の橋梁|1,226件|国交DPFに由来する、別プロジェクトで抽出・加工された標本|
|自動テスト|24件|外部接続を伴わない。7種すべての処理は架空データで確認|

## 1. 八潮市

[公開されたJSON](https://github.com/tsubasa0000957/xroad-bridge-data/blob/051d89e80f056b90059661365227a938f7f1a058/data/raw/112348.json) の `result` 182件を使用した。施設IDは182個、位置あり182件、判定Ⅰは82、Ⅱは92、Ⅲは6、Ⅳは0、分類保留は2。分類保留2件の点検年度は0、判定区分は8で、正規化列を空欄とし原値を保存した。施設IDを座標とみなした場合、位置項目との差がいずれかの軸で0.001度を超える例が1件あった。

```powershell
uv run --locked python -m rsdb ingest --input raw/yashio-bridge.json --only bridge --snapshot yashio
uv run --locked python -m rsdb verify --source local --only bridge --snapshot yashio
```

手元の入力は上記JSONから `result` だけを残したもの。元のJSONも読み込める。異なる入力ファイルハッシュを同一取得版に混ぜないため、元のJSONから取り直す場合には別の `--snapshot` を使う。

## 2. 東京23区

[公開された分析用GeoPackage](https://github.com/nobishun/bridge-risk-analysis/blob/7874307d679ec73908a5d091058c54ba939e75eb/data/processed/final_analysis_gdf.gpkg) から施設点、橋梁名、架設年度、橋長、幅員を選択。1,226件の位置をEPSG:6677から経緯度へ変換した。玉野橋と矢澤橋は[元の分析ノート](https://github.com/nobishun/bridge-risk-analysis/blob/7874307d679ec73908a5d091058c54ba939e75eb/notebooks/01_data_preparation.ipynb)の表示と小数第5位まで一致。幅員は1,224件で正の値。施設ID・診断結果は加工済み入力にないため、分析データの行番号を施設IDに転用しなかった。点検明細は0行。この入力には選定条件があるため地域全体の件数には使えない。

```powershell
uv run --no-project --python 3.12 --with pyproj==3.7.0 python scripts/prepare_tokyo_sample.py raw/tokyo23.gpkg raw/tokyo23.ndjson
uv run --locked python -m rsdb ingest --input raw/tokyo23.ndjson --only bridge --snapshot tokyo23
uv run --locked python -m rsdb verify --source local --only bridge --snapshot tokyo23
```

## 3. 入出力の照合

[地域別検査結果](../reports/region-check.json) にファイル容量、取得元ファイルのハッシュ、各ズームの施設換算件数を記録した。標本はローカルだけに置き、公開リポジトリに同梱しない。

- 両方の出力で点のWKBを経度・緯度列と照合。z4〜8は集計点の合計、z9〜12は施設点の総数を突合した。
- 別実装のmapbox-vector-tileとShapelyでもすべてのタイルを読んだ。各詳細ズームでフィーチャID、名称、施設ID、年度、判定、投影・量子化後の位置に差異はなかった。
- テスト環境はPython 3.15.1（uv.lock）およびPython 3.12.4（pyarrow 18.1.0、pmtiles 3.8.1）。追加検証のみpyproj、Shapely、mapbox-vector-tileを使用した。

```powershell
uv run --locked python -m unittest discover -s tests -v
$check = @('run','--no-project','--python','3.12','--with','pyarrow==18.1.0','--with','pmtiles==3.8.1','--with','shapely==2.0.6','--with','mapbox-vector-tile==2.2.0','python','scripts/check_sample.py')
uv @check out/local-yashio-full/bridge
uv @check out/local-tokyo23-full/bridge
```

## 4. 全国版で残る確認

- 7種の `probe` 結果で識別子と位置の有無を確認し、特に特定道路土工構造物の代表位置、管理者の収録範囲、固有の寸法属性を調べる。
- `coverage.csv` の都道府県別件数と元の管理者別統計を比較する。未収録・非該当・真のゼロを分ける。重複した施設ID、欠測、入力位置間の不一致を点検する。
- ArcGISとGraphQLで、同じ版のDPF ID・施設ID・位置・点検時点が対応するか照合する。更新時点が異なる場合は差分を欠落とみなさない。
- [国交省の道路メンテナンス年報](https://www.mlit.go.jp/road/sisaku/yobohozen/yobohozen_maint_r07.html)は対象範囲や集計日が異なるため、6分類の個別点検表との比較は対象をそろえて行う。土工構造物の一致をこの6分類だけから判断しない。
