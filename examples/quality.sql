-- DuckDB用。全国版のmanifest.jsonがあるディレクトリを作業場所にする。
-- 施設表を分母とする。点検明細は1施設に複数行あり得るため、直接結合して数えない。
SET threads = 1;

CREATE OR REPLACE TEMP VIEW rsdb_facilities AS
SELECT * FROM read_parquet('facilities.parquet');

CREATE OR REPLACE TEMP VIEW rsdb_inspections AS
SELECT * FROM read_parquet('inspections.parquet');

-- 1. 位置の有無を問わない施設レコード全体と、地図で表示される件数を比較する。
SELECT dataset, count(*) AS records, count(geometry) AS located,
       count(*) FILTER (WHERE geometry IS NULL) AS unlocated,
       count(rating) AS rated,
       count(*) FILTER (WHERE rating IN (3,4)) AS iii_iv,
       count(*) FILTER (WHERE rating IN (3,4) AND geometry IS NOT NULL) AS mapped_iii_iv,
       round(100.0 * count(*) FILTER (WHERE rating IN (3,4))
             / nullif(count(rating), 0), 1) AS iii_iv_pct
FROM rsdb_facilities
GROUP BY dataset ORDER BY dataset;

-- 2. 年度と管理者区分を混ぜない。判定保留は割合の分母から外す。
--    対象年度は施設ごとの代表点検年度であり、各年の全検査実績を示す系列ではない。
SELECT dataset, inspection_year, manager_class,
       count(*) AS records, count(rating) AS rated,
       count(*) FILTER (WHERE rating IS NULL) AS unclassified,
       count(*) FILTER (WHERE rating = 3) AS iii,
       count(*) FILTER (WHERE rating = 4) AS iv,
       round(100.0 * count(*) FILTER (WHERE rating IN (3,4))
             / nullif(count(rating), 0), 2) AS iii_iv_pct
FROM rsdb_facilities
GROUP BY dataset, inspection_year, manager_class
ORDER BY dataset, inspection_year, manager_class;

-- 3. 年度・寸法・所在地コードの要確認行。しきい値は入力点検用であり、誤りと断定しない。
--    2026 は対象版の取得年。次の取得版では変更する。
SELECT dataset, min(inspection_year) AS first_known_year, max(inspection_year) AS last_known_year,
       count(*) FILTER (WHERE inspection_year < built_year) AS inspection_before_construction,
       count(*) FILTER (WHERE built_year > 2026) AS future_construction_year,
       count(*) FILTER (WHERE width_m > 1000) AS width_over_1km,
       count(*) FILTER (WHERE rating IS NOT NULL AND inspection_year IS NULL) AS rated_no_year,
       count(*) FILTER (WHERE pref_code IS NULL) AS unknown_prefecture,
       count(municipality_jis) AS checked_municipality
FROM rsdb_facilities
GROUP BY dataset ORDER BY dataset;

-- 4. 判定保留の原値を確認する。8・9や空欄を判定Ⅰに含めない。
SELECT rating_raw, count(*) AS observations
FROM rsdb_inspections WHERE rating IS NULL
GROUP BY rating_raw ORDER BY observations DESC;

-- 5. 行政コードの検査結果。要確認行も除外せず残す。
SELECT dataset, municipality_code_status, count(*) AS records
FROM rsdb_facilities
GROUP BY dataset, municipality_code_status
ORDER BY dataset, municipality_code_status;

-- 6. 施設IDの重複。該当するIDの数と、そのIDを共有する行の数を分ける。
--    地図と施設表の照合には、1つの出力版の中で一意性を検査したuidを使う。
WITH repeated AS (
    SELECT dataset, facility_id, count(*) AS n
    FROM rsdb_facilities WHERE facility_id IS NOT NULL
    GROUP BY dataset, facility_id HAVING count(*) > 1
)
SELECT dataset, count(*) AS repeated_keys, sum(n) AS affected_rows
FROM repeated GROUP BY dataset ORDER BY dataset;

-- 7. 種別をまたいだ同じ施設IDを数える。座標の近さだけで同じ施設とは判断しない。
WITH by_kind AS (
    SELECT facility_id, dataset
    FROM rsdb_facilities WHERE facility_id IS NOT NULL
    GROUP BY facility_id, dataset
)
SELECT count(*) AS keys_in_two_or_more_datasets
FROM (SELECT facility_id FROM by_kind GROUP BY facility_id HAVING count(*) > 1);
