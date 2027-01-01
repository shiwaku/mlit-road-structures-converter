// Serve the real build at its project subpath. Offline mode uses generated
// fixtures and rejects local Python API calls. A live check is opt-in.
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { readFile, mkdir } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { gunzipSync } from 'node:zlib'

const prefix = '/mlit-road-structures-converter/'
const live = process.env.RSDB_LIVE === '1'
const deployed = process.env.RSDB_PAGES_URL
if (deployed) assert.equal(deployed, 'https://shiwaku.github.io' + prefix)
const file = JSON.parse(gunzipSync(await readFile(new URL('../src/overview.json.gz', import.meta.url))))
const total = file.located.toLocaleString('ja-JP')
const bridgeIII = file.cells.reduce((n, row) => {
  for (let j = 2; j < row.length; j += 2) if (row[j] === 3) n += row[j + 1]
  return n
}, 0)
const server = createServer(async (req, res) => {
  const { pathname } = new URL(req.url, 'http://localhost/')
  const part = pathname.startsWith(prefix) ? pathname.slice(prefix.length) || 'index.html' : ''
  const mime = {
    html: 'text/html; charset=utf-8',
    svg: 'image/svg+xml',
    js: 'text/javascript',
    css: 'text/css',
    gz: 'application/gzip',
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
const layers = new Set()
let badLayer = false
let remoteQueries = 0
let basemap = 0
function fixture(params, kind) {
  const search = params.get('where').includes('LIKE')
  const count = search ? 1 : kind === 'bridge' ? 31 : 2
  const offset = Number(params.get('resultOffset'))
  const size = Number(params.get('resultRecordCount'))
  const features = []
  for (let i = offset; i < Math.min(count, offset + size); i++) {
    features.push({
      geometry: { x: 139.791 + i * 0.00035, y: 35.6675 + (kind === 'bridge' ? 0 : 0.005) },
      attributes: {
        RSDB_syogen_shisetsu_meisyou: '試験施設' + i,
        RSDB_syogen_rosen_meisyou: '架空の道路',
        RSDB_syogen_kanrisya_meisyou: '試験管理者',
        RSDB_syogen_gyousei_kuiki_todoufuken_mei: '架空県',
        RSDB_syogen_gyousei_kuiki_shikuchouson_mei: '例示市',
        RSDB_tenken_kiroku_hantei_kubun: String(i % 5),
        RSDB_tenken_nendo: 2025,
        RSDB_syogen_kasetsu_nendo: 1977,
      },
    })
  }
  return { features, spatialReference: { wkid: 4326 }, exceededTransferLimit: offset + size < count }
}
async function visit(mobile = false) {
  const page = await browser.newPage({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
    reducedMotion: 'reduce',
    hasTouch: mobile,
    isMobile: mobile,
    locale: 'ja-JP',
  })
  page.setDefaultTimeout(live ? 110000 : 24000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', async (r) => {
    const u = new URL(r.url())
    if (u.origin === origin && !r.ok()) errors.push(u.pathname + ' ' + r.status())
    if (u.hostname === 'tiles.shi-works.com' && r.ok()) basemap++
    if (live && u.hostname === 'services8.arcgis.com') {
      const data = await r.json().catch(() => null)
      if (data?.error) console.error('ArcGIS response', u.pathname, data.error.code, data.error.message)
    }
  })
  page.on('requestfailed', (r) => {
    if (live && r.failure().errorText !== 'net::ERR_ABORTED')
      console.warn('Request failed', new URL(r.url()).hostname, r.failure().errorText)
  })
  await page.route('**/*', (route) => {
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
    if (u.hostname === 'services8.arcgis.com') {
      const params = req.method() === 'POST' ? new URLSearchParams(req.postData()) : u.searchParams
      const kind = u.pathname.split('/').at(-4).slice(5)
      layers.add(kind)
      if (
        !/^RSDB_/.test(params.get('outFields')) ||
        /\*|_id\b|_code|DPF_|ObjectId/i.test(params.get('outFields'))
      )
        errors.push('Unapproved output columns')
      if (params.get('where')?.includes('LIKE')) remoteQueries++
      if (live) return route.continue()
      if (badLayer && kind === 'tunnel') return route.fulfill({ json: { error: { code: 503 } } })
      return route.fulfill({ json: fixture(params, kind) })
    }
    if (u.hostname === 'tiles.shi-works.com') {
      if (live) return route.continue()
      return route.fulfill({ contentType: 'application/x-protobuf', body: Buffer.alloc(0) })
    }
    errors.push('Unexpected host ' + u.hostname)
    return route.abort()
  })
  await page.goto(base + (mobile ? '#map=4.1/36/137' : ''), { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(
    () => !!document.querySelector('#map canvas') || !document.querySelector('#failure').hidden,
  )
  assert.equal(await page.locator('#failure').isVisible(), false)
  return page
}
async function settled(page) {
  await page.waitForFunction(
    () =>
      document.querySelector('#scope-label').textContent === '取得できた施設' ||
      (document.querySelector('#live-status').hidden &&
        /\d/.test(document.querySelector('#number').textContent) &&
        document.querySelector('#scope-label').textContent === '表示範囲の施設'),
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
  assert.ok(Number(count.replaceAll(',', '')) > 24)
  assert.equal(layers.size, 7)
  if (!live) assert.equal(count, '43')
  await shot(page, 'desktop')
  console.log('Detail layers', layers.size, 'viewport', count, 'basemap tiles', basemap)
  if (live) assert.ok(basemap > 0)
  if (!live) {
    const canvas = await page.locator('#map canvas').boundingBox()
    await page.waitForLoadState('networkidle')
    await page.mouse.click(canvas.x + canvas.width / 2, canvas.y + canvas.height / 2)
    await page.locator('#details .assessment').waitFor()
    assert.match(await page.locator('#details h3').textContent(), /試験施設/)
    await page.click('#back-detail')
  }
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
  assert.equal(await page.locator('#number').textContent(), bridgeIII.toLocaleString('ja-JP'))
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
  await page.fill('#search', live ? '日本橋' : '試験施設')
  assert.equal(remoteQueries, 0)
  if (live) console.log('Area suggestions ready')
  await page.keyboard.press('Enter')
  await page.locator('#hits .grade-badge').first().waitFor()
  if (live) console.log('First facility result ready')
  await page
    .locator('#hits .search-heading')
    .filter({ hasText: '全国の施設を検索中' })
    .waitFor({ state: 'hidden' })
  assert.equal(remoteQueries, 7)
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
  if (!live) {
    badLayer = true
    await page.evaluate(() => {
      location.hash = 'map=13/35.6675/139.77'
    })
    await page.locator('#reload-area').waitFor()
    badLayer = false
    await page.click('#reload-area')
    await settled(page)
  }
  console.log('Mesh', total, 'bridges III', bridgeIII, 'list, search, filters and details OK')
  await page.close()
  const mobile = await visit(true)
  await mobile.tap('#all')
  await mobile.waitForFunction((n) => document.querySelector('#mobile-number').textContent === n, total)
  await mobile.tap('#mobile-filter')
  await mobile.tap('[data-group=grades]')
  await mobile.tap('#show-map')
  assert.equal(await mobile.locator('#mobile-number').textContent(), '0')
  await mobile.tap('#clear-empty')
  assert.equal(await mobile.locator('#mobile-number').textContent(), total)
  await shot(mobile, 'mobile')
  assert.deepEqual(errors, [])
  console.log('Project subpath, touch and no local API requests OK')
} finally {
  await browser.close()
  server.close()
}
