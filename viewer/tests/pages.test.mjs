import assert from 'node:assert/strict'
import { test } from 'node:test'
import { all } from '../src/data.ts'
import { catalogFiles, collectionURL, Ranges, Source } from '../src/catalog.ts'
import { normalize, Roads, words } from '../src/roads.ts'
import { fixture } from './fixture.mjs'

const { doc, parquet } = fixture()
const national = [120, 20, 150, 47]
const tokyo = [139, 35, 140, 36]
const signal = new AbortController().signal

function response(bytes, start, end, tag = '"fixture"') {
  return new Response(bytes.subarray(start, end + 1), {
    status: 206,
    headers: { 'content-range': 'bytes ' + start + '-' + end + '/' + bytes.length, etag: tag },
  })
}

test('STAC assets are restricted to the two road files on the public catalog', () => {
  const files = catalogFiles(doc)
  assert.equal(files.parquet.url, new URL('jp-mlit-road-structures.parquet', collectionURL).href)
  assert.equal(files.tiles.url, new URL('jp-mlit-road-structures.pmtiles', collectionURL).href)
  assert.throws(() => catalogFiles({ ...doc, id: 'other' }))
  for (const href of ['https://example.org/data.parquet', 'http://127.0.0.1/a', '../other.parquet']) {
    const wrong = structuredClone(doc)
    Object.values(wrong.assets)[0].href = href
    assert.throws(() => catalogFiles(wrong))
  }
})

test('coalesces identical ranges, retries failures and rejects mixed revisions', async (t) => {
  const data = new Ranges(catalogFiles(doc).parquet)
  let count = 0
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    count++
    if (count === 1) return new Response(parquet)
    if (count === 2) return response(parquet, 20, 22)
    if (count === 3) return response(parquet, 20, 23)
    return response(parquet, 24, 27, '"changed"')
  })
  await assert.rejects(data.slice(20, 24))
  await assert.rejects(data.slice(20, 24))
  const [a, b] = await Promise.all([data.slice(20, 24), data.slice(20, 24)])
  assert.equal(a, b)
  assert.equal(count, 3)
  await assert.rejects(data.slice(24, 28))
  assert.throws(() => data.slice(-1))
})

test('query, list, tiles and private search use the same seven types and 1-based IDs', async (t) => {
  const files = catalogFiles(doc)
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(options.credentials, 'omit')
    if (url === collectionURL) return Response.json(doc)
    assert.equal(url, files.parquet.url)
    const [, lo, hi] = /^bytes=(\d+)-(\d+)$/.exec(options.headers.Range)
    requests.push(options.headers.Range)
    return response(parquet, Number(lo), Number(hi))
  })
  const source = await Source.open()
  assert.equal(source.config.located, 53)
  assert.equal(source.config.records, 55)
  const data = new Roads(source)
  const query = { bounds: tokyo, filters: all, zoom: 13, page: 0 }
  const local = await data.query(query, signal)
  assert.equal(local.count, 43)
  const nRequests = requests.length
  const next = await data.query({ ...query, page: 1 }, signal)
  assert.equal(nRequests, requests.length)
  assert.equal(local.rows.length, 24)
  assert.equal(next.rows.length, 19)
  const global = { ...query, bounds: national, zoom: 4 }
  const wide = await data.query(global, signal)
  assert.ok(requests.length > nRequests)
  assert.equal(wide.count, 53)
  assert.equal(
    wide.groups.reduce((sum, g) => g.n + sum, 0),
    53,
  )
  assert.equal((await data.query({ ...global, filters: { kinds: 1, grades: 8 } }, signal)).count, 1)
  const allRows = []
  for (let page = 0; page < 3; page++) {
    const summary = await data.query({ ...global, page }, signal)
    allRows.push(...(await data.list(summary.rows, signal)))
  }
  assert.equal(new Set(allRows.map((item) => item.uid)).size, 53)
  assert.equal(allRows.at(-1).uid, 54)
  assert.equal(allRows[43].uid, 45)
  assert.equal(allRows[0].rating, null)
  assert.equal(allRows[0].built_year, 1977)
  const item = allRows[0]
  const exact = await data.original({ ...item, lon: item.lon + 0.00001, tiled: true })
  assert.equal(exact.lon, item.lon)
  assert.equal(exact.tiled, false)
  await assert.rejects(data.original({ ...item, uid: 44 }))
  await assert.rejects(data.original({ ...item, uid: 0 }))
  await assert.rejects(data.original({ ...item, lon: 138 }))
  const places = await data.regions(signal)
  assert.equal(places.find((p) => p.label === '東京都中央区').n, 43)
  const hits = await data.search('試験施設1', signal, () => {})
  assert.equal(hits.items[0].uid, 2)
  assert.equal(hits.count, 11)
  const kana = await data.search('しけんしせつ４４', signal, () => {})
  assert.equal(kana.items[0].uid, 45)
  const text = await data.search('東京都 中央区 テスト道路1号', signal, () => {})
  assert.equal(text.count, 43)
  assert.equal(text.items.length, 18)
  assert.deepEqual(await data.search('試験施設1', signal, () => {}), hits)
  assert.equal((await data.search('施設0シケン', signal, () => {})).count, 0)
  assert.equal((await data.search('中央区試験施設', signal, () => {})).count, 0)
  assert.equal((await data.search('試験施設43', signal, () => {})).count, 0)
  assert.equal(new Set(requests).size, requests.length)
  const canceller = new AbortController()
  await assert.rejects(
    data.search('東京', canceller.signal, () => canceller.abort()),
    { name: 'AbortError' },
  )
})

test('Japanese spelling and search limits', () => {
  assert.equal(normalize('ｶﾅかなＡ１'), 'カナカナa1')
  assert.deepEqual(words('　東京都  日本橋 '), ['東京都', '日本橋'])
  for (const value of ['', ' ', 'a b c d e f g', 'あ'.repeat(81)]) assert.throws(() => words(value))
})
