import { strict as assert } from 'node:assert'
import { readFileSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'
import test from 'node:test'
import { all, ids } from '../src/data.ts'
import {
  ArcGIS,
  feature,
  fields,
  gradeClause,
  nationwide,
  parameters,
  terms,
  textClause,
} from '../src/arcgis.ts'
import { enclose, liveIndex, unpack } from '../src/overview.ts'
import { PAGE_SIZE } from '../src/spatial.ts'

const counts = JSON.parse(gunzipSync(readFileSync(new URL('../src/overview.json.gz', import.meta.url))))

test('only a dated, counted mesh and administrative search suggestions are included', () => {
  assert.deepEqual(Object.keys(counts).sort(), [
    'cells',
    'generated',
    'located',
    'places',
    'records',
    'scale',
    'version',
  ])
  assert.equal(counts.scale, 50)
  assert.ok(Number.isFinite(Date.parse(counts.generated)))
  assert.ok(counts.records >= counts.located)
  let previous = -1
  for (const cell of counts.cells) {
    const [x, y] = cell
    assert.ok(cell.every(Number.isSafeInteger) && cell.length >= 4 && cell.length % 2 === 0)
    assert.ok(x >= 118 * 50 && x <= 156 * 50 && y >= 18 * 50 && y <= 47 * 50)
    const key = x * 4096 + y
    assert.ok(key > previous)
    previous = key
    let code = -1
    for (let j = 2; j < cell.length; j += 2) {
      assert.ok(cell[j] > code && cell[j] < 35 && cell[j + 1] > 0)
      code = cell[j]
    }
  }
  for (const [name, count, ...xy] of counts.places) {
    assert.match(name, /^[一-鿿]{2,3}[都道府県](?:[一-鿿々ヶケぁ-んァ-ヶ]{1,14}[市区町村])?$/u)
    assert.ok(Number.isInteger(count) && count >= 10)
    assert.ok(xy.length === 4 && xy.every(Number.isInteger))
    assert.ok(xy[0] < xy[2] && xy[1] < xy[3])
  }
})
test('mesh weights preserve every category and grade, including at full extent', () => {
  const { config, grid, places } = unpack(counts)
  assert.ok(enclose(nationwide, config.bounds))
  assert.ok(places.some((p) => p.label === '東京都中央区'))
  const result = grid.query({ bounds: config.bounds, filters: all, zoom: 4 })
  assert.equal(result.count, counts.located)
  assert.equal(
    result.groups.reduce((n, g) => n + g.n, 0),
    counts.located,
  )
  const matrix = new Array(35).fill(0)
  for (const row of counts.cells) for (let j = 2; j < row.length; j += 2) matrix[row[j]] += row[j + 1]
  for (let i = 0; i < 35; i++) {
    const filters = { grades: 1 << (i % 5), kinds: 1 << Math.floor(i / 5) }
    const s = grid.query({ bounds: config.bounds, filters, zoom: 4, page: 0 })
    assert.equal(s.count, matrix[i])
    assert.equal(s.rows.length, 0)
    assert.equal(
      s.groups.reduce((n, g) => n + g.n, 0),
      s.count,
    )
  }
})

test('public queries use an explicit set of attributes, including the correct construction year', () => {
  for (let k = 0; k < ids.length; k++) {
    const p = parameters(k, nationwide, '1=1', 0, 1000)
    assert.equal(p.get('outFields'), fields(k).join(','))
    assert.doesNotMatch(p.get('outFields'), /DPF_|_id\b|_code|ObjectId|\*/i)
    assert.equal(
      fields(k).some((f) => f.includes('furigana')),
      k < 5,
    )
    assert.equal(p.get('outSR'), '4326')
  }
  assert.ok(fields(5).includes('RSDB_syogen_setti_nendo'))
  assert.throws(() => fields(7))
  assert.match(gradeClause(1), /IS NULL/)
  assert.doesNotMatch(gradeClause(8), /NULL/)
  assert.equal(gradeClause(0), '1=0')
})
test('search terms are literal, bounded and kana / full-width variants are supported', () => {
  assert.deepEqual(terms('　東京  Ａ１ '), ['東京', 'A1'])
  assert.match(textClause('にほんばし', 0), /ニホンバシ/)
  assert.match(textClause('国道1号', 0), /国道１号/)
  assert.doesNotMatch(textClause('東京', 6), /furigana/)
  assert.match(textClause('東京都 中央区', 0), / AND /)
  for (const v of ['abc%', 'x_y', "a'bc", '＇', 'a b c d e f g', 'x'.repeat(81), ''])
    assert.throws(() => terms(v))
})

test('live markers preserve coordinates, do not carry source identifiers or unknown ratings', () => {
  const p = {
    geometry: { x: 139.81, y: 35.63 },
    attributes: {
      ObjectId: 987,
      DPF_id: 'private',
      RSDB_shisetsu_id: 'secret',
      RSDB_tenken_kiroku_hantei_kubun: '8',
      RSDB_syogen_setti_nendo: 2022,
    },
  }
  const item = feature(p, 5, 41)
  assert.equal(item.uid, 41)
  assert.equal(item.rating, null)
  assert.equal(item.built_year, 2022)
  assert.doesNotMatch(JSON.stringify(item), /private|secret|987/)
  assert.equal(feature({ ...p, geometry: { x: 0, y: 0 } }, 0, 1), undefined)
  assert.equal(feature({ ...p, geometry: null }, 0, 1), undefined)
  const s = liveIndex([item, item]).query({
    bounds: nationwide,
    filters: { grades: 1, kinds: 1 << 5 },
    zoom: 14,
    page: 0,
  })
  assert.deepEqual(s.rows, [0, 1])
})
test('public pagination works across layers, with no duplicates or unbounded download', async () => {
  const api = new ArcGIS()
  api.query = async (k, b, w, offset, size) => {
    assert.ok(size <= PAGE_SIZE + 1)
    const length = k === 1 ? 9 : 23
    const items = Array.from({ length: Math.min(length - offset, size) }, (_, i) => ({
      uid: k * 100 + offset + i,
    }))
    return { items, more: offset + items.length < length, next: offset + items.length }
  }
  let cursor
  const seen = []
  do {
    const p = await api.list(
      nationwide,
      { grades: all.grades, kinds: 7 },
      new AbortController().signal,
      cursor,
    )
    seen.push(...p.items.map((i) => i.uid))
    cursor = p.next
  } while (cursor)
  assert.equal(seen.length, 55)
  assert.equal(new Set(seen).size, 55)
  assert.equal(seen.at(-1), 222)
})
