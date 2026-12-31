# データ仕様と配布前の確認

## 取得経路

1. **国土交通省のArcGIS**　[公開ディレクトリ](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/)で7サービスを確認した。2026年12月31日に確認した[トンネルのアイテム詳細](https://www.arcgis.com/home/item.html?id=c736938138d44d448114af01a4ed941c)では、所有者は国土交通省、提供範囲は全国、頻度は月1回、最終連携日は2026年12月7日。公開内容は無償基礎項目で、利用条件は独自利用規約と表示された。全7種で点レイヤーの件数・属性・編集時刻を取得した。ArcGISの編集時刻は7種とも2026年12月8日（日本時間）。各サービスへの照会先は[検証記録](../reports/national-check.json)に残した。トンネル以外の6種の最終連携日と更新周期は未確認。
2. **国交DPF GraphQL**　[リファレンス](https://data-platform.mlit.go.jp/api_docs/)と[公式MCPの実装](https://github.com/MLIT-DATA-PLATFORM/mlit-dpf-mcp/blob/6ff7f1004b63b4076905f08469ab6c6f1da84db3/src/client.py)を参照。POST先は `https://data-platform.mlit.go.jp/api/v1/`。環境変数からキーを取得し、HTTPヘッダー `apikey` にのみ付ける。第三者のホストへ転送しない。

両方の収録範囲が同じかは未確認。ある経路で失敗したときに別の経路のデータを混ぜて欠落を埋める機能はない。

|種別|公開サービス|
|---|---|
|橋梁|[rsdb_bridge](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_bridge/FeatureServer)|
|トンネル|[rsdb_tunnel](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_tunnel/FeatureServer)|
|シェッド|[rsdb_shed](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_shed/FeatureServer)|
|大型カルバート|[rsdb_culvert](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_culvert/FeatureServer)|
|横断歩道橋|[rsdb_pedestrian_deck](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_pedestrian_deck/FeatureServer)|
|門型標識|[rsdb_overhead_signage](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_overhead_signage/FeatureServer)|
|特定道路土工構造物|[rsdb_earthwork](https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/rsdb_earthwork/FeatureServer)|

### ページの取得と検査

ArcGISでは各サービスの `layers` から点レイヤーを特定し、列名・ObjectID・上限・更新版を確認する。[Query](https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/) の `returnCountOnly` で件数を取得し、ObjectIDの昇順で前ページの最後のIDより大きい行を選択する。欠番を許容し、順序逆転は拒否する。`outSR=4326` を指定。登録された緯度経度をWebメルカトルとして誤って再変換しないようにする。

GraphQLの初回例は次の通り。継続時は同じ `size` の上限内で残り件数を指定し、`nextDataRequestToken` を使う。

```graphql
query {
  getAllData(size: 500, term: "", attributeFilter: {
    attributeName: "DPF:dataset_id", is: "rsdb_bridge"
  }) {
    nextDataRequestToken
    data { id title metadata }
  }
}
```

- SQLiteに正規化済みの行と継続位置を同時に保存する。1ページ内の重複、ページの二重取込、循環トークン、早期終端、原典の件数・版の変化を検出すると停止。取り込まなかった属性は後からこのキャッシュだけで復元できないため、列を追加するときは取得版を変える。
- 全件取得の最後に件数・取得元と、提供元が返す場合は更新時刻を再照合。GraphQLには安定したスナップショットがあると仮定しない。件数が同じまま差し替わる可能性が残る。各種の取得日時は別々に記録する。
- HTTP 429、一時的な5xx等は最大3回再試行。`Retry-After` を優先し、長い待機指定ならその場で停止する。1.2秒は実装上の既定間隔。契約上のリクエスト上限や日次枠は未確認。
- 継続トークンは非公開の `work/` にのみ保存。認証情報、APIのエラー本文、署名付きURL、元の追加属性は公開用ファイルに転記しない。APIキーはプロセス環境以外から読み込まない。
- `all_seven_source_counts_matched` は7種それぞれで選択した経路の件数に一致したことを意味する。実在施設の全国網羅性、同一施設の年度間の同一性、再配布権は別に確認する。

## 変換仕様

GeoParquet 1.1 の WKB Point。CRS省略時の [OGC:CRS84](https://geoparquet.org/releases/v1.1.0/) を使う。順序は経度、緯度。ArcGISは出力空間参照を指定し、GraphQLの緯度経度とローカル入力は十進度の経緯度として扱う。元の測地系・測量精度が未確定なデータを精密測量や道路台帳の位置確定に使わない。

|出力列|原典と扱い|
|---|---|
|`record_key`, `uid`|データセットとDPF IDを結合。DPF IDがなければ施設ID、次いで入力の行IDを使う。uidはこのキーから作る52ビットの地図用整数で衝突を検査。入力行IDに頼る場合、版をまたぐ安定性は保証しない|
|`dpf_id`, `facility_id`, `facility_type_code`|DPFの識別子とRSDBの施設ID・施設区分を分離。施設IDを緯度経度として分解しない|
|`name`, `kana`, `route`|施設名称、フリガナ、路線名。施設名等でのあいまいな統合はしない|
|`manager`, `manager_code`, `manager_class`, `office`|管理者名、コード、区分、管理事務所。数値コードを根拠なく名称に置き換えない|
|`pref_code`, `pref_name`, `municipality_code`, `municipality`|都道府県コードを2桁にする。市区町村コードは受信値の桁を保持。文字列で渡された単一要素の配列を展開し、空配列・複数候補は空欄。別に原値と検査結果を保存|
|`built_year`, `built_year_raw`|施設種別ごとに架設年度・建設年度・完成年度・設置年度を整数化。変換不能な値は原値列で確認|
|`length_m`, `width_m`|橋長または延長、幅員。正の数値のみ。異なる施設の長さを単純合算しない。特に土工構造物の測定定義と単位は要確認|
|`lon`, `lat`, `geometry`|経緯度のPoint、RSDB施設位置、DPF緯度経度の順で確認。日本周辺の簡易範囲外、未記録、(0,0)を除外。元行はnull形状で残す|
|`position_source`, `coordinate_disagreement`|採用項目。有効な複数の位置の差がいずれかの軸で0.001度を超えたらフラグを付ける。このしきい値は異常の手掛かり|
|`inspection_year`, `rating`, `action_code`|点検年度、判定Ⅰ〜Ⅳを1〜4に正規化した値、措置コード。複数点検時は最も新しい有効年度が一意の場合にその値を使う。同率なら代表値は空欄|
|`inspection_count`, `updated_raw`|提供された点検情報の行数と原典の日付文字列。原典が最新1回しか提供しない場合、全履歴は復元できない|

`inspections.parquet` には `uid`、`dataset`、`record_key` と明細連番 `seq`、点検年度、判定、原値2列、措置コードを収録。判定区分8などの解釈を保留し、未確認と判定Ⅰを区別する。報告のない年の点検を推定しない。異なるDPF IDに同じ施設IDがある場合は別行に保ち、重複した施設IDの種類数を集計する。

### 市区町村コードを安全に結合する

ArcGISの数値列では県コード01〜09の先頭ゼロが消える場合がある。さらにDPF側の補助項目には空配列や候補が配列で入る。例えば宮城県の `42153` は、先頭にゼロを補った `042153` の検査数字と都道府県が一致し、統計用の5桁コードは `04215` となる。

- `municipality_code_raw` と `municipality_raw` は変換キャッシュの原値。元の数値列で欠けたゼロはこの列には追加しない。
- `municipality_code6` と `municipality_jis` は [J-LISの検査数字の定義（総務省提供）](https://www.j-lis.go.jp/spd/code-address/cms_1750514.html) と都道府県が一致した行だけに設定する。ゼロ補正は5桁の数値文字列にのみ適用し、当初から都道府県と先頭2桁が一致する5桁値には検査数字を付け足さない。名称、座標、管理者からの推定補完は行わない。
- `municipality_code_status` は valid（検査合格）、padded（ゼロ補正後合格）、missing（欠損）、multiple（複数候補）、unchecked5（検査数字なしの5桁）、invalid / no_prefecture / prefecture_mismatch / invalid_check_digit（要確認）。検査合格でも該当時点でその自治体が存在することまでは保証しない。
- `coverage.csv` の municipality_verified はゼロ補正済みの件数を含む。municipality_zero_padded はその内数。municipality_verified、municipality_missing、municipality_unverified の和は records に一致する。結合には名称や原値に優先して `municipality_jis` を検討する。結合先の基準年は別途確認する。

## タイル利用

- z4〜8の `summary` はタイル内16×16区画の中心。属性 `n` は位置あり件数、`rated` は判定Ⅰ〜Ⅳの件数、`iii` と `iv` は該当数。種別ごとの件数は `bridge`、`tunnel` など接頭辞を外した列を使う。
- z9以降の `facilities` は実際の位置を投影・量子化した点。MVTの整数フィーチャIDがGeoParquetの `uid` に対応する。施設名、路線、管理者、点検年度、判定区分、検査済みの市区町村コード（municipality_jis）などを収録。経路探索用の線や車道別の通行規制は含まない。
- MVTの点数を省略せず、全ズームでGeoParquetの位置あり件数と一致するか検算。判定Ⅲ・Ⅳだけから通行止めや危険性を断定しない。

## 公開可否

[全国道路施設点検DBの閲覧・取得規約第11条と別紙1](https://road-structures-db.mlit.go.jp/manual/etsuran_kiyaku.pdf#page=7) では無料項目を二次利用するときの出典表記を規定している。[利用申請の案内](https://www.rirs.or.jp/tenken-db/)および各DPFアイテムの条件も確認する。無償基礎項目を中心に、原典との照合用IDとコードをローカルの出力に保持した。[配布前の列別確認](distribution.md)を参照。点検DB本体の閲覧画面の自動操作や詳細DB、写真の取得は行わない。

公開時は次を確認する。

1. 施設種別・版ごとに選択した列が無料の対象であること。独自利用規約の表示だけでは再配布可とは判定しない。
2. GeoParquetのダウンロード提供、PMTilesの配信、ソフトウェアを通じた提供の区別と、必要な承認・出典表示。原データに一律のオープンライセンスを付けない。
3. 取得元、取得日、加工内容と「全国道路施設点検データベース」の出典を併記する。APIの利用表示を守る。第三者が公開した検証用の標本は含めない。
