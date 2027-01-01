import assert from 'node:assert/strict'
import test from 'node:test'
import { all, included, address, kindOrder, grades, ids } from '../src/data.ts'
import { PointIndex, DETAIL_ZOOM, PAGE_SIZE, mercatorY } from '../src/spatial.ts'

function fixture(rows) {
  const n = rows.length
  const buffer = new ArrayBuffer(n * 9)
  const view = new DataView(buffer)
  rows.forEach(([lng, lat, kind, grade], i) => {
    view.setInt32(i * 4, Math.round(lng * 1e7), true)
    view.setInt32((n + i) * 4, Math.round(lat * 1e7), true)
    view.setUint8(n * 8 + i, 5 * kind + grade)
  })
  return new PointIndex(buffer, n)
}
const bounds = [120, 20, 150, 50]

test('viewport edges, missing grades and cross-filter totals', () => {
  const points = fixture([
    [120, 20, 0, 1],
    [150, 50, 0, 0],
    [132, 32, 1, 4],
    [132, 32, 0, 4],
    [151, 29, 0, 2],
  ])
  const summary = points.query({ bounds, zoom: 12, filters: { kinds: 1, grades: 1 << 4 }, page: 0 })
  assert.equal(summary.total, 4)
  assert.equal(summary.count, 1)
  assert.deepEqual(summary.grades, [1, 1, 0, 0, 1])
  assert.deepEqual(summary.kinds, [1, 1, 0, 0, 0, 0, 0])
  assert.deepEqual(summary.rows, [3])
  assert.deepEqual(summary.groups, [])
  assert.equal(points.query({ bounds, zoom: 4, filters: { kinds: 1, grades: 1 } }).count, 1)
  assert.equal(points.query({ bounds, zoom: 4, filters: { kinds: 0, grades: 0 } }).count, 0)
})

test('a single selected category and rating each select the correct point', () => {
  const data = kindOrder.flatMap((i) => grades.map((_, g) => [140, 35, i, g]))
  const points = fixture(data)
  for (const [idx, [, , k, g]] of data.entries()) {
    const filters = { kinds: 1 << k, grades: 1 << g }
    const result = points.query({ bounds, zoom: 5, filters, page: 0 })
    assert.equal(result.count, 1)
    assert.deepEqual(result.rows, [idx])
    assert.equal(result.groups[0].n, 1)
    assert.ok(included({ dataset: ids[k], rating: g || null }, filters))
    assert.ok(!included({ dataset: ids[(k + 1) % 7], rating: g }, filters))
  }
})

test('overview bubbles have room for labels, retain totals and disappear on zoom-in', () => {
  const points = fixture(
    Array.from({ length: 2500 }, (_, i) => [
      137 + (i % 50) * 0.001,
      34 + Math.floor(i / 50) * 0.001,
      i % 7,
      i % 5,
    ]),
  )
  for (const zoom of [2.25, 4, 8.25, DETAIL_ZOOM - 0.01]) {
    const { groups, count } = points.query({ bounds, zoom, filters: all })
    assert.equal(
      groups.reduce((n, g) => n + g.n, 0),
      count,
    )
    for (let i = 0; i < groups.length; i++) {
      const a = groups[i]
      for (const b of groups.slice(i + 1)) {
        const distance =
          Math.hypot((a.lon - b.lon) / 360, mercatorY(a.lat) - mercatorY(b.lat)) * 512 * 2 ** zoom
        assert.ok(distance >= a.radius + b.radius + 5.99)
      }
    }
  }
  assert.equal(points.query({ bounds, zoom: DETAIL_ZOOM, filters: all }).groups.length, 0)
})

test('filtered paging is stable and preserves co-located features', () => {
  const points = fixture(Array.from({ length: PAGE_SIZE * 2 + 2 }, (_, i) => [130, 31, i % 2, 1]))
  const query = { bounds, zoom: 12, filters: { kinds: 2, grades: all.grades } }
  assert.equal(points.query({ ...query, page: 0 }).rows.length, PAGE_SIZE)
  assert.deepEqual(points.query({ ...query, page: 1 }).rows, [2 * PAGE_SIZE + 1])
  assert.deepEqual(points.query({ ...query, page: 2 }).rows, [])
})

test('invalid point length is rejected; empty data and prefecture codes are supported', () => {
  assert.throws(() => new PointIndex(new ArrayBuffer(1), 2))
  assert.equal(fixture([]).query({ bounds, zoom: 6, filters: all }).count, 0)
  assert.equal(address({ pref_code: '01', municipality: '札幌市' }), '北海道札幌市')
  assert.equal(address({ pref_code: '13', municipality: '東京都中央区' }), '東京都中央区')
  assert.equal(address({}), '所在地不明')
})
