// Run against a locally served full snapshot. No requests leave this PC.
import { strict as assert } from 'node:assert'
import { mkdir } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const url = new URL(process.env.RSDB_VIEWER_URL || 'http://127.0.0.1:8785/')
assert.equal(url.protocol, 'http:')
assert.ok(['127.0.0.1', 'localhost'].includes(url.hostname))
const config = await (await fetch(new URL('/api/config', url))).json()
assert.ok(config.ready && config.located > 24, 'Use a verified nationwide output')
const points = Buffer.from(await (await fetch(new URL('/api/points', url))).arrayBuffer())
assert.equal(points.length, config.located * 9)
const bridgeIII = points.subarray(8 * config.located).reduce((n, code) => n + Number(code === 3), 0)
const fmt = (n) => n.toLocaleString('ja-JP')
const errors = []
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROMIUM_PATH,
  args: ['--enable-unsafe-swiftshader', '--disable-background-networking'],
})
await mkdir('test-results', { recursive: true })

async function visit(mobile = false) {
  const page = await browser.newPage({
    viewport: mobile ? { width: 390, height: 844 } : { width: 1440, height: 900 },
    isMobile: mobile,
    hasTouch: mobile,
    locale: 'ja-JP',
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(15000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('response', (r) => {
    if (r.url().startsWith(url.origin + '/api/') && r.status() >= 400)
      errors.push(r.status() + ' ' + new URL(r.url()).pathname)
  })
  await page.route('**/*', (route) => {
    const u = new URL(route.request().url())
    if (u.origin === url.origin || !u.protocol.startsWith('http')) return route.continue()
    return route.abort()
  })
  await page.goto(url.href)
  await ready(page)
  return page
}
async function ready(page) {
  await page.locator('#map canvas').waitFor()
  await page.waitForFunction(() => /[0-9]/.test(document.querySelector('#number').textContent))
  assert.equal(await page.locator('#failure').isVisible(), false)
}
async function snap(page, name) {
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => document.fonts.ready.then(() => true))
  await page.waitForFunction(() => document.documentElement.scrollWidth <= innerWidth)
  await page.screenshot({ path: 'test-results/' + name + '.png', animations: 'disabled' })
}
async function count(page, n) {
  await page.waitForFunction((label) => document.querySelector('#number').textContent === label, fmt(n))
  assert.equal(await page.locator('#mobile-number').textContent(), fmt(n))
}
async function desktop() {
  const page = await visit()
  const click = (selector) => page.locator(selector).first().click()
  await snap(page, 'desktop')
  await click('#collapse')
  await click('#restore')
  await click('#all')
  await count(page, config.located)
  for (const id of ['grades', 'kinds']) {
    const values = await page.locator('#' + id + ' .field-count').allTextContents()
    assert.equal(
      values.reduce((s, t) => s + Number(t.replaceAll(',', '')), 0),
      config.located,
    )
  }
  await snap(page, 'nationwide')
  await click('[data-group=grades]')
  await count(page, 0)
  await page.locator('#empty').waitFor()
  await click('#grades .filter-row:nth-child(3)')
  await click('[data-group=kinds]')
  await click('#kinds .filter-row:first-child')
  await count(page, bridgeIII)
  console.log('Full extent', config.located, 'bridges III', bridgeIII)
  await click('#reset')
  await count(page, config.located)
  await click('#show-list')
  const rows = page.locator('#item-list .choice')
  await rows.first().waitFor()
  assert.equal(await rows.count(), 24)
  const nextResponse = page.waitForResponse((r) => r.url().includes('/api/list?rows='))
  await click('#next')
  const data = await (await nextResponse).json()
  const wanted = data.find((item) => item.name)
  assert.ok(wanted)
  const row = rows.nth(data.indexOf(wanted))
  await row.getByText(wanted.name, { exact: true }).waitFor()
  await row.click()
  await page.locator('#details .assessment').waitFor()
  assert.equal(await page.locator('#details h3').textContent(), wanted.name)
  await click('#back-detail')
  await page.waitForFunction(() => document.querySelector('#page-label').textContent.startsWith('25 '))
  await row.getByText(wanted.name, { exact: true }).waitFor()
  await click('#previous')
  await page.waitForFunction(() => document.querySelector('#page-label').textContent.startsWith('1 '))
  await click('#back-filter')
  await page.keyboard.press('/')
  await page.locator('#search:focus').waitFor()
  await page.keyboard.type('xyz-q-not-present-901472')
  await page.locator('#hits .message').filter({ hasText: '該当する施設' }).waitFor()
  await page.fill('#search', wanted.name)
  await page.locator('#hits .grade-badge').first().waitFor()
  await page.keyboard.press('ArrowUp')
  await page.locator('#hits [aria-selected=true]').waitFor()
  await page.keyboard.press('Enter')
  await page.locator('#details .assessment').waitFor()
  await click('#center')
  await page.keyboard.press('Escape')
  await page.locator('#filter-view').waitFor()
  await page.waitForLoadState('networkidle')
  // The centre is an actual MVT feature chosen in the search. The app
  // should ask the Parquet index for its original coordinates on click.
  const canvas = page.locator('#map canvas')
  const rect = await canvas.boundingBox()
  const original = page.waitForResponse((r) => r.url().includes('/api/facility?uid='))
  await page.mouse.click(rect.x + rect.width / 2, rect.y + rect.height / 2)
  const feature = await (await original).json()
  await page.locator('#copy-coord:enabled').waitFor()
  assert.equal(
    await page.locator('#details dd').last().textContent(),
    [feature.lat, feature.lon].map((v) => v.toFixed(5)).join(', '),
  )
  await click('#back-detail')
  await page.fill('#search', wanted.name)
  await page.keyboard.press('Enter')
  await page.locator('#details .assessment').waitFor()
  await page.keyboard.press('Escape')
  console.log('List, paging, keyboard search and map selection OK')
  await click('#info')
  await page.locator('#about[open]').waitFor()
  await click('#close-about')
  await click('#layers')
  await click('#night')
  await page.reload()
  await ready(page)
  await page.locator('html.dark').waitFor()
  await page.goto(url.href)
  await ready(page)
  await snap(page, 'dark')
  if (config.localMap) {
    for (const key of ['photo', 'pale']) {
      await click('#layers')
      await click('[data-which=' + key + ']')
      await page.locator('[data-which=standard][aria-pressed=true]').waitFor({ state: 'attached' })
      await page.locator('#notice').filter({ hasText: '標準地図に戻し' }).waitFor()
    }
  }
  await page.route('**/api/config', (route) => route.fulfill({ json: { ready: false } }))
  await page.reload()
  await page.locator('#failure').waitFor()
  assert.match(await page.locator('#problem').textContent(), /施設データ/)
  await page.close()
  console.log('Theme, help, offline fallback and missing files OK')
}

async function mobile() {
  const page = await visit(true)
  await snap(page, 'mobile')
  await page.tap('#mobile-filter')
  await page.tap('[data-group=grades]')
  await count(page, 0)
  await page.tap('#show-map')
  await page.tap('#clear-empty')
  await page.tap('#all')
  await count(page, config.located)
  await page.tap('#mobile-list')
  await page.locator('#item-list .choice').first().tap()
  await page.locator('#details .assessment').waitFor()
  await page.tap('#back-detail')
  await page.locator('#item-list .choice').first().waitFor()
  await page.tap('#handle')
  await page.setViewportSize({ width: 320, height: 640 })
  await page.tap('#mobile-filter')
  await page.tap('#kinds .filter-row:last-child')
  await page.tap('#show-map')
  await page.locator('#mobile-list').waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await page.close()
  console.log('Touch, bottom sheet and narrow viewport OK')
}
try {
  await desktop()
  await mobile()
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
