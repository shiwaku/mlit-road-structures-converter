// Serve the real build at its project subpath. Offline mode uses generated
// fixtures and rejects local Python API calls. A live check is opt-in.
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { readFile, readdir, mkdir } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { fixture } from './fixture.mjs'
import { join } from 'node:path'

const prefix = '/mlit-road-structures-converter/'
const live = process.env.RSDB_LIVE === '1'
const deployed = process.env.RSDB_PAGES_URL
if (deployed) assert.equal(deployed, 'https://shiwaku.github.io' + prefix)
if (!deployed) {
  const assets = new URL('../site/assets/', import.meta.url)
  for (const name of await readdir(assets)) {
    if (!name.endsWith('.js')) continue
    const js = await readFile(new URL(name, assets), 'utf8')
    assert.ok(!/arcgis|\/api\//i.test(js), 'Unexpected data source in ' + name)
  }
}
const cached = process.env.RSDB_CATALOG_DIR
const full = !!cached || live
const catalog = 'https://catalog.shi-works.com/jp-mlit/road-structures/'
const stem = 'jp-mlit-road-structures'
const sample = live
  ? undefined
  : cached
    ? {
        doc: JSON.parse(await readFile(join(cached, 'collection.json'), 'utf8')),
        parquet: await readFile(join(cached, stem + '.parquet')),
        pmtiles: await readFile(join(cached, stem + '.pmtiles')),
      }
    : fixture()
const total = full ? '821,781' : '53'
const bridgeIII = full ? '53,619' : '1'
const server = createServer(async (req, res) => {
  const { pathname } = new URL(req.url, 'http://localhost/')
  const part = pathname.startsWith(prefix) ? pathname.slice(prefix.length) || 'index.html' : ''
  const mime = {
    html: 'text/html; charset=utf-8',
    svg: 'image/svg+xml',
    js: 'text/javascript',
    css: 'text/css',
  }
  const type = mime[part.split('.').at(-1)]
  if (!type || !/^(?:assets\/)?[\w.-]+$/.test(part)) {
    res.writeHead(404).end()
    return
  }
  try {
    const data = await readFile(new URL('../site/' + part, import.meta.url))
    res.writeHead(200, { 'content-type': type }).end(data)
  } catch {
    res.writeHead(404).end()
  }
})
const base =
  deployed ||
  (await new Promise((resolve) =>
    server.listen(0, '127.0.0.1', () => resolve('http://127.0.0.1:' + server.address().port + prefix)),
  ))
const origin = new URL(base).origin
const browser = await chromium.launch({
  executablePath: process.env.CHROMIUM_PATH,
  headless: true,
  args: ['--enable-unsafe-swiftshader', '--disable-background-networking'],
})
const errors = []
const catalogRequests = new Set()
let failRange = false
let basemap = 0
const cors = {
  'access-control-allow-origin': '*',
  'access-control-expose-headers': 'ETag, Content-Range, Accept-Ranges, Content-Length',
  'accept-ranges': 'bytes',
}
async function visit(mobile = false) {
  const page = await browser.newPage({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
    reducedMotion: 'reduce',
    hasTouch: mobile,
    isMobile: mobile,
    locale: 'ja-JP',
  })
  page.setDefaultTimeout(full ? 90000 : 24000)
  if (process.env.RSDB_DEBUG)
    page.on('console', (entry) => console.log(entry.type(), entry.text().slice(0, 120)))
  page.on('pageerror', (e) => {
    errors.push(e.message)
    console.error(e.message)
  })
  page.on('response', async (r) => {
    const u = new URL(r.url())
    if (u.origin === origin && !r.ok()) errors.push(u.pathname + ' ' + r.status())
    if (u.hostname === 'tiles.shi-works.com' && r.ok()) basemap++
    if (r.url().startsWith(catalog) && !r.url().endsWith('.json') && r.status() !== 206 && !failRange)
      errors.push('Expected Range response ' + u.pathname + ' ' + r.status())
  })
  page.on('requestfailed', (r) => {
    if (live && r.failure().errorText !== 'net::ERR_ABORTED')
      console.warn('Request failed', new URL(r.url()).hostname, r.failure().errorText)
  })
  await page.context().route('**/*', (route) => {
    const req = route.request(),
      u = new URL(req.url())
    if (!u.protocol.startsWith('http')) return route.continue()
    if (u.origin === origin) {
      if (!u.pathname.startsWith(prefix) || u.pathname.includes('/api/')) {
        errors.push('Unexpected path ' + u.pathname)
        return route.abort()
      }
      return route.continue()
    }
    if (req.url().startsWith(catalog)) {
      const name = req.url().slice(catalog.length)
      const kind = name.split('.').at(-1)
      if (
        req.method() !== 'GET' ||
        req.postData() ||
        !['collection.json', stem + '.parquet', stem + '.pmtiles'].includes(name)
      ) {
        errors.push('Unexpected catalog request ' + name)
        return route.abort()
      }
      catalogRequests.add(kind)
      if (kind === 'json')
        return live ? route.continue() : route.fulfill({ headers: cors, json: sample.doc })
      const range = /^bytes=(\d+)-(\d+)$/.exec(req.headers().range || '')
      if (!range) {
        errors.push('Unbounded download ' + name)
        return route.abort()
      }
      if (live) return route.continue()
      if (failRange && kind === 'parquet' && +range[1] !== 0) return route.abort('failed')
      const data = sample[kind]
      const start = +range[1]
      const end = Math.min(data.length - 1, +range[2])
      assert.ok(start <= end)
      return route.fulfill({
        status: 206,
        headers: {
          ...cors,
          'content-range': 'bytes ' + start + '-' + end + '/' + data.length,
          etag: '"fixture-' + kind + '"',
        },
        contentType: kind === 'pmtiles' ? 'application/vnd.pmtiles' : 'application/vnd.apache.parquet',
        body: data.subarray(start, end + 1),
      })
    }
    if (u.hostname === 'tiles.shi-works.com' && !u.search && !req.postData()) {
      if (live) return route.continue()
      return route.fulfill({ contentType: 'application/x-protobuf', body: Buffer.alloc(0) })
    }
    errors.push('Unexpected host ' + u.hostname)
    return route.abort()
  })
  const hash = mobile
    ? '#map=4.1/36/137'
    : full
      ? '#map=13.76/35.66933/139.79126'
      : '#map=13.76/35.6675/139.791'
  await page.goto(base + hash, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(
    () => !!document.querySelector('#map canvas') || !document.querySelector('#failure').hidden,
  )
  assert.equal(await page.locator('#failure').isVisible(), false)
  return page
}
async function settled(page) {
  await page.waitForFunction(
    () =>
      document.querySelector('#live-status').hidden &&
      /\d/.test(document.querySelector('#number').textContent) &&
      document.querySelector('#scope-label').textContent === '表示範囲の施設',
  )
  assert.equal(
    await page.locator('#live-status').isVisible(),
    false,
    await page.locator('#live-status').textContent(),
  )
}
async function shot(page, key) {
  if (!process.env.RSDB_SCREENSHOTS) return
  await mkdir('test-results', { recursive: true })
  // Wait for the next frame to start background tile requests.
  await page.waitForTimeout(1200)
  await page.waitForLoadState('networkidle')
  await page.screenshot({ path: 'test-results/pages-' + key + '.png' })
}
try {
  const page = await visit()
  await settled(page)
  const count = await page.locator('#number').textContent()
  console.log('Loaded', count, page.url(), [...catalogRequests], errors)
  assert.ok(Number(count.replaceAll(',', '')) > 24)
  if (!full) assert.equal(count, '43')
  await page.waitForLoadState('networkidle')
  await shot(page, 'desktop')
  console.log('R2 inputs', [...catalogRequests], 'viewport', count, 'basemap tiles', basemap)
  assert.deepEqual([...catalogRequests].sort(), ['json', 'parquet', 'pmtiles'])
  if (live) assert.ok(basemap > 0)
  await page.click('#info')
  const about = await page.locator('#about').innerText()
  assert.match(about, /Cloudflare R2/)
  assert.match(about, /外部には送信されません/)
  assert.doesNotMatch(about, /ArcGIS/i)
  assert.equal(await page.locator('#catalog-ref').getAttribute('href'), catalog + 'collection.json')
  await page.click('#close-about')
  const canvas = await page.locator('#map canvas').boundingBox()
  await page.mouse.click(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2)
  await page.locator('#details .assessment').waitFor()
  const selected = await page.locator('#details h3').textContent()
  assert.ok(selected)
  if (!full) assert.equal(selected, '試験施設0')
  await page.waitForFunction(
    (value) => document.querySelector('#details dd:last-child').textContent === value,
    full ? '35.66933, 139.79126' : '35.66750, 139.79100',
  )
  await page.click('#back-detail')
  await page.click('#show-list')
  await page.locator('#item-list .choice').first().click()
  await page.locator('#details .assessment').waitFor()
  await page.waitForFunction(() =>
    /^\d+\.\d{5}, \d+\.\d{5}$/.test(document.querySelector('#details dd:last-child').textContent),
  )
  await page.click('#back-detail')
  await page.click('#back-filter')
  await page.click('#all')
  await page.waitForFunction((n) => document.querySelector('#number').textContent === n, total)
  await shot(page, 'national')
  await page.click('[data-group=grades]')
  await page.click('#grades .filter-row:nth-child(3)')
  await page.click('[data-group=kinds]')
  await page.click('#kinds .filter-row:first-child')
  await page.waitForFunction((n) => document.querySelector('#number').textContent === n, bridgeIII)
  await page.click('#reset')
  await page.click('#show-list')
  await page.locator('#item-list .choice').first().waitFor()
  assert.equal(await page.locator('#item-list .choice').count(), 24)
  if (live) console.log('Nationwide list ready')
  await page.click('#next')
  await page.waitForFunction(() => document.querySelector('#page-label').textContent.startsWith('25 '))
  await page.click('#back-filter')
  await page.fill('#search', '東京都 中央区')
  await page.locator('#hits .choice').filter({ hasText: '位置のある施設' }).first().waitFor()
  await page.fill('#search', '検索送信禁止テスト')
  await page.keyboard.press('Enter')
  await page.fill('#search', full ? '日本橋' : '試験施設')
  if (live) console.log('Area suggestions ready')
  await page.keyboard.press('Enter')
  await page.locator('#hits .grade-badge').first().waitFor()
  if (live) console.log('First facility result ready')
  await page
    .locator('#hits .search-heading')
    .filter({ hasText: '全国の施設を検索中' })
    .waitFor({ state: 'hidden' })
  const results = await page.locator('#hits').innerText()
  assert.match(results, full ? /日本橋/ : /試験施設/)
  assert.ok(results.includes(full ? '71 件' : '53 件'))
  assert.equal(await page.locator('#hits .grade-badge').count(), 18)
  await page
    .locator('#hits .choice')
    .filter({ has: page.locator('.grade-badge') })
    .first()
    .click()
  await page.locator('#details .assessment').waitFor()
  await page.keyboard.press('Escape')
  await page.click('#layers')
  await page.click('#night')
  await page.locator('html.dark').waitFor()
  await page.click('#layers')
  console.log('R2', total, 'bridges III', bridgeIII, 'list, search, filters and details OK')
  await page.close()
  const mobile = await visit(true)
  await mobile.tap('#all')
  await mobile.waitForFunction((n) => document.querySelector('#mobile-number').textContent === n, total)
  await mobile.tap('#mobile-filter')
  await mobile.tap('[data-group=grades]')
  await mobile.tap('#show-map')
  await mobile.waitForFunction(() => document.querySelector('#mobile-number').textContent === '0')
  await mobile.tap('#clear-empty')
  await mobile.waitForFunction((n) => document.querySelector('#mobile-number').textContent === n, total)
  await shot(mobile, 'mobile')
  await mobile.close()
  if (!full) {
    failRange = true
    const retry = await visit()
    await retry.locator('#reload-area').waitFor()
    assert.equal(await retry.locator('#number').textContent(), '—')
    assert.deepEqual(await retry.locator('.field-count').allTextContents(), Array(12).fill('—'))
    failRange = false
    await retry.click('#reload-area')
    await settled(retry)
    assert.equal(await retry.locator('#number').textContent(), '43')
    await retry.close()
    console.log('Failed R2 range recovers on retry')
  }
  assert.deepEqual(errors, [])
  console.log('Project subpath, touch, no external search and no ArcGIS or local API requests OK')
} finally {
  await browser.close()
  server.close()
}
