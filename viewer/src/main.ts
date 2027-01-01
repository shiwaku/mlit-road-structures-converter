import 'maplibre-gl/dist/maplibre-gl.css'
import './style.css'
import {
  contains,
  fmt,
  ids,
  included,
  request,
  type Catalog,
  type Facility,
  type LngLat,
} from './data.ts'
import { mapNames, type Base } from './basemap.ts'
import { Atlas, setUpProtocol } from './map.ts'
import { Selector } from './filters.ts'
import { setupSearch } from './search.ts'
import type { PublicMap, Phase } from './pages.ts'
import { DETAIL_ZOOM, PAGE_SIZE, type Summary } from './spatial.ts'
import { icon } from './icons.ts'
import {
  click,
  coord,
  el,
  element,
  facilityRow,
  fail,
  notify,
  pagination,
  setupIcons,
  showDetails,
  text,
} from './ui.ts'

const app = el('app')
const mobile = matchMedia('(max-width: 760px)')
const about = el<HTMLDialogElement>('about')
const published = import.meta.env.MODE === 'pages'
const worker = published
  ? undefined
  : new Worker(new URL('./spatial.worker.ts', import.meta.url), { type: 'module' })
let online: PublicMap | undefined
type View = 'filter' | 'list' | 'detail'
let view: View = 'filter'
let origin: View = 'filter'
let page = 0
let selection: Facility[] = []
let index = 0
let serial = 0
let atlas: Atlas
let info: Catalog
let listRequest: AbortController | undefined
let listContext: { page: number; top: number; zoom: number; center: LngLat } | undefined
let restoreScroll = 0
let detailRequest: AbortController | undefined
let currentBase: Base = 'standard'

try {
  document.documentElement.classList.toggle('dark', localStorage.getItem('road-atlas-theme') === 'dark')
} catch {
  /* No stored theme. */
}
setupIcons()
click('retry', () => location.reload())
const filters = new Selector(() => {
  if (!atlas) return
  atlas.apply(filters.values)
  page = 0
  refresh()
})

function refresh() {
  if (!atlas?.ready) return
  const zoom = atlas.map.getZoom()
  const query = {
    bounds: atlas.bounds(),
    zoom,
    filters: { ...filters.values },
    page: view === 'list' ? page : undefined,
  }
  serial++
  if (online) online.refresh(query, present)
  else worker?.postMessage({ serial, size: info.located, query })
}

async function showPage(s: Summary) {
  const wide = !!online && atlas.map.getZoom() < DETAIL_ZOOM
  if (!wide && !s.rows.length && s.count && page !== 0) {
    page = 0
    return refresh()
  }
  const target = el('item-list')
  if (!wide) pagination(s.count, page, PAGE_SIZE)
  listRequest?.abort()
  if (!wide && !s.rows.length) {
    target.replaceChildren(
      element(
        'p',
        'message',
        'この範囲には該当する施設がありません。地図を移動するか、条件を変更してください。',
      ),
    )
    return
  }
  const current = (listRequest = new AbortController())
  const query = serial
  target.setAttribute('aria-busy', 'true')
  if (wide) {
    text('list-count', '表示範囲内')
    text('page-label', '取得中…')
    el<HTMLButtonElement>('previous').disabled = true
    el<HTMLButtonElement>('next').disabled = true
  }
  if (!target.childNodes.length) target.append(element('p', 'message', '一覧を読み込んでいます…'))
  try {
    const { items, more } = online
      ? await online.list(s, current.signal)
      : {
          items: await request<Facility[]>('/api/list?rows=' + s.rows.join(','), current.signal),
          more: false,
        }
    if (view !== 'list' || query !== serial || current.signal.aborted) return
    if (wide) {
      const start = page * PAGE_SIZE
      text(
        'page-label',
        items.length ? fmt(start + 1) + ' – ' + fmt(start + items.length) + ' 件' : '0 件',
      )
      el<HTMLButtonElement>('previous').disabled = page === 0
      el<HTMLButtonElement>('next').disabled = !more
    }
    if (!items.length)
      target.replaceChildren(element('p', 'message', 'この範囲には該当する施設がありません。'))
    else target.replaceChildren(...items.map((v) => facilityRow(v, () => select([v], true))))
    target.scrollTop = restoreScroll
    restoreScroll = 0
  } catch {
    if (!current.signal.aborted) {
      if (wide) {
        text('page-label', '取得できません')
        el<HTMLButtonElement>('previous').disabled = page === 0
      }
      const retry = document.createElement('button')
      retry.className = 'soft'
      retry.textContent = '再試行'
      retry.onclick = refresh
      target.replaceChildren(element('p', 'message', '一覧を取得できませんでした。'), retry)
    }
  } finally {
    if (listRequest === current) target.removeAttribute('aria-busy')
  }
}

if (worker)
  worker.onmessage = ({ data }: MessageEvent<{ serial: number; error?: boolean; result: Summary }>) => {
    if (data.serial !== serial) return
    if (data.error) {
      notify('施設件数を取得できません。入力ファイルをご確認ください。')
      return
    }
    present(data.result)
  }
if (worker) worker.onerror = () => notify('施設の集計に失敗しました。再読み込みしてください。')

function present(summary: Summary, phase?: Phase, markers?: Facility[]) {
  if (markers) atlas.facilities(markers)
  filters.update(summary)
  if (atlas.map.getZoom() < DETAIL_ZOOM) atlas.groups(summary.groups)
  if (phase) {
    const loading = phase.kind === 'loading'
    const error = phase.kind === 'partial'
    const overview = phase.kind === 'overview'
    const label = overview
      ? '広域のメッシュ集計'
      : loading
        ? '施設を取得中'
        : error
          ? '取得できた施設'
          : '表示範囲の施設'
    text('scope-label', label)
    if (phase.kind !== 'complete') text('mobile-caption', label)
    const status = el('live-status')
    status.hidden = !error && !loading
    status.classList.toggle('loading', loading)
    el('reload-area').hidden = !error
    if (loading || error) {
      el('empty').hidden = true
      text(
        'live-text',
        loading
          ? '施設を取得中　' + phase.completed + ' / ' + ids.length
          : '施設 ' + phase.failed + ' 種を取得できません',
      )
      if (phase.completed === phase.failed) {
        text('number', '—')
        text('mobile-number', '—')
      }
    }
    if (loading && view === 'list') {
      el('item-list').replaceChildren(element('p', 'message', '表示範囲の施設を取得中…'))
      text('list-count', '')
      text('page-label', phase.completed + ' / ' + ids.length + ' 種')
      el<HTMLButtonElement>('previous').disabled = true
      el<HTMLButtonElement>('next').disabled = true
      return
    }
  }
  if (view === 'list') {
    void showPage(summary)
    if (phase?.kind === 'partial') {
      const retry = document.createElement('button')
      retry.className = 'text-action'
      retry.textContent = '一部未取得・再試行'
      retry.onclick = () => el('reload-area').click()
      el('list-count').replaceChildren(retry)
    }
  }
}

function sheet(open: boolean) {
  app.classList.toggle('expanded', open)
  el('handle').setAttribute('aria-expanded', String(open))
  el('handle').setAttribute('aria-label', open ? 'パネルを閉じる' : 'パネルを開く')
  el(view + '-view').inert = mobile.matches && !open
}
function switchView(next: View, expanded = true) {
  view = next
  app.dataset.view = view
  for (const page of ['filter', 'list', 'detail']) {
    el(page + '-view').hidden = view !== page
  }
  if (view !== 'detail') {
    detailRequest?.abort()
    selection = []
    atlas?.focus()
  }
  if (view !== 'list') listRequest?.abort()
  if (expanded) {
    app.classList.remove('collapsed')
    el('panel').inert = false
  }
  sheet(expanded)
  refresh()
}
function openList() {
  page = 0
  el('item-list').replaceChildren()
  switchView('list')
}
function select(items: Facility[], recenter = false) {
  if (!items.length) return
  if (view !== 'detail') {
    origin = view
    if (view === 'list') {
      listContext = {
        center: atlas.map.getCenter().toArray(),
        zoom: atlas.map.getZoom(),
        page,
        top: el('item-list').scrollTop,
      }
    }
  }
  selection = items
  index = 0
  switchView('detail')
  atlas.map.resize()
  detail(recenter)
  el('details').focus({ preventScroll: true })
}
function detail(recenter: boolean) {
  const item = selection[index]
  showDetails(item)
  el('near').hidden = selection.length < 2
  text('near-label', index + 1 + ' / ' + selection.length)
  atlas.focus(item, recenter)
  const copy = el<HTMLButtonElement>('copy-coord')
  detailRequest?.abort()
  copy.disabled = Boolean(item.tiled)
  if (!item.tiled) return
  const current = (detailRequest = new AbortController())
  request<Facility>('/api/facility?uid=' + item.uid, current.signal)
    .then((original) => {
      if (current.signal.aborted) return
      selection[index] = original
      atlas.focus(original, false, true)
      showDetails(original)
      copy.disabled = false
    })
    .catch(() => {
      if (current.signal.aborted) return
      el('details').querySelector('dd:last-child')!.textContent = '取得できません'
    })
}
function backDetail() {
  switchView(origin, !mobile.matches || origin === 'list')
  if (origin !== 'list' || !listContext) return
  atlas.map.resize()
  atlas.map.jumpTo({ center: listContext.center, zoom: listContext.zoom })
  page = listContext.page
  restoreScroll = listContext.top
  listContext = undefined
  refresh()
}
function dismiss() {
  if (mobile.matches || view === 'detail') switchView('filter', false)
}

function closeMenu() {
  el('bases').hidden = true
  el('layers').setAttribute('aria-expanded', 'false')
}
function background(which: Base) {
  const target = el('attribution')
  currentBase = which
  for (const button of el('bases').querySelectorAll<HTMLButtonElement>('button[data-which]')) {
    button.setAttribute('aria-pressed', String(button.dataset.which === which))
  }
  if (which === 'standard') {
    target.innerHTML =
      '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap</a> · <a href="https://openmaptiles.org/" target="_blank" rel="noopener">OpenMapTiles</a>'
  } else {
    target.innerHTML =
      '<a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル（' +
      (which === 'photo' ? '写真' : '淡色地図') +
      '）</a>'
  }
  closeMenu()
  atlas?.basemap(which)
}

function setupControls() {
  click('collapse', () => {
    app.classList.add('collapsed')
    el('panel').inert = true
    el('restore').focus()
  })
  click('restore', () => {
    app.classList.remove('collapsed')
    el('panel').inert = false
    el('collapse').focus()
  })
  click('reload-area', () => {
    online?.clear()
    refresh()
  })
  click('show-list', openList)
  click('mobile-list', openList)
  click('mobile-filter', () => switchView('filter'))
  click('mobile-close', () => switchView('filter', false))
  click('show-map', () => sheet(false))
  let wasDragged = false
  click('handle', () => {
    if (wasDragged) {
      wasDragged = false
      return
    }
    switchView('filter', !app.classList.contains('expanded'))
  })
  let dragY = 0
  const handle = el('handle')
  handle.onpointerdown = (e) => {
    wasDragged = false
    dragY = e.clientY
    handle.setPointerCapture(e.pointerId)
  }
  handle.onpointerup = (e) => {
    const dy = e.clientY - dragY
    if (Math.abs(dy) < 18) return
    wasDragged = true
    switchView('filter', dy < 0)
  }
  click('back-filter', () => switchView('filter'))
  click('back-detail', backDetail)
  click('prev-pin', () => {
    index = (index + selection.length - 1) % selection.length
    detail(false)
  })
  click('next-pin', () => {
    index = (index + 1) % selection.length
    detail(false)
  })
  click('center', () => {
    const item = selection[index]
    if (mobile.matches) {
      switchView('filter', false)
      atlas.map.resize()
    }
    atlas.go([item.lon, item.lat], Math.max(atlas.map.getZoom(), 16))
  })
  click('copy-coord', async () => {
    try {
      await navigator.clipboard.writeText(coord(selection[index]))
      notify('緯度・経度をコピーしました')
    } catch {
      notify('座標欄からコピーしてください')
    }
  })
  click('previous', () => {
    page = Math.max(0, page - 1)
    refresh()
  })
  click('next', () => {
    page++
    refresh()
  })
  mobile.addEventListener('change', () => {
    app.classList.remove('collapsed')
    el('panel').inert = false
    switchView('filter', false)
  })
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || about.open || e.isComposing) return
    if (!el('bases').hidden) {
      closeMenu()
      el('layers').focus()
    } else if (view === 'detail') el('back-detail').click()
    else if (view === 'list' || mobile.matches) switchView('filter', false)
  })
  el('search').addEventListener('focus', () => {
    if (mobile.matches && app.classList.contains('expanded')) dismiss()
  })
  setupSearch(
    (bounds) => {
      switchView('filter', false)
      atlas.fit(bounds)
    },
    (item) => {
      if (!included(item, filters.values)) {
        filters.reset()
        notify('選択した施設を表示するため絞り込みを解除しました')
      }
      select([item], true)
    },
    online,
  )
  for (const key of Object.keys(mapNames) as Base[]) {
    const row = document.createElement('button')
    row.dataset.which = key
    row.innerHTML = '<span class="swatch"></span>' + mapNames[key] + icon('check', 18)
    row.onclick = () => background(key)
    el('bases').append(row)
  }
  const theme = document.createElement('button')
  theme.id = 'night'
  theme.setAttribute('role', 'switch')
  theme.setAttribute('aria-checked', String(document.documentElement.classList.contains('dark')))
  theme.innerHTML = icon('moon', 18) + 'ダークモード<span class="toggle"></span>'
  theme.onclick = () => {
    const dark = document.documentElement.classList.toggle('dark')
    atlas.theme(dark)
    theme.setAttribute('aria-checked', String(dark))
    try {
      localStorage.setItem('road-atlas-theme', dark ? 'dark' : 'light')
    } catch {
      /* Private mode may block storage; keep the live setting. */
    }
  }
  el('bases').append(theme)
  background('standard')
  click('layers', () => {
    if (!el('bases').hidden) return closeMenu()
    if (mobile.matches && app.classList.contains('expanded')) dismiss()
    el('bases').hidden = false
    el('layers').setAttribute('aria-expanded', 'true')
  })
  document.addEventListener('pointerdown', (e) => {
    if (!el('tools').contains(e.target as Node)) closeMenu()
  })
  click('zoom-in', () => atlas.map.zoomIn())
  click('zoom-out', () => atlas.map.zoomOut())
  click('all', () => {
    dismiss()
    atlas.fit()
  })
  click('locate', () => {
    if (!navigator.geolocation) return notify('このブラウザでは現在地を取得できません')
    const btn = el<HTMLButtonElement>('locate')
    btn.disabled = true
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        btn.disabled = false
        dismiss()
        atlas.locate([coords.longitude, coords.latitude])
      },
      () => {
        btn.disabled = false
        notify('現在地を取得できません。位置情報の設定をご確認ください。')
      },
      { timeout: 8000, maximumAge: 60000 },
    )
  })
  for (const name of ['info', 'grade-help', 'info-source']) click(name, () => about.showModal())
  click('close-about', () => about.close())
  about.addEventListener('click', (e) => {
    if (e.target === about) about.close()
  })
}

function mapError(target: string) {
  if ((target === 'pale' || target === 'photo') && currentBase === target) {
    background('standard')
    notify('地理院タイルを読み込めないため標準地図に戻しました')
  } else if (target === 'rsdb') {
    notify(
      online
        ? '施設を描画できません。再読み込みしてください。'
        : '施設タイルを取得できません。ローカルのデータをご確認ください。',
    )
  } else if (target === 'osm' && currentBase === 'standard') {
    notify('背景地図を取得できません。別の背景地図をお試しください。')
  }
}

async function init() {
  try {
    if (published) {
      online = await (await import('./pages.ts')).openPages()
      info = online.overview.config
    } else info = await request<Catalog>('/api/config')
  } catch {
    if (published)
      return fail('地図を読み込めません', '通信状態を確認し、ページを再読み込みしてください。')
    fail(
      '地図サーバーに接続できません',
      'リポジトリのルートでローカルサーバーを起動してください。',
      'uv run --locked python viewer/serve.py',
    )
    return
  }
  if (!info.ready) {
    fail(
      '施設データが見つかりません',
      '取得済みの出力フォルダを --output で指定してください。初めて取得するときはリポジトリのルートで次のコマンドを実行し、完了後に地図サーバーを再起動してください。',
      'uv run --locked python -m rsdb run',
    )
    return
  }
  if (info.kinds.join() !== ids.join()) {
    fail('データの種類が一致しません', 'サーバーとビューアを同じ版に更新してください。')
    return
  }
  const date = new Date(info.generated).toLocaleDateString('ja-JP', {
    dateStyle: 'long',
    timeZone: 'Asia/Tokyo',
  })
  text(
    'date',
    date +
      ' 作成。位置のある ' +
      fmt(info.located) +
      ' 件を表示します。位置情報のない ' +
      fmt(info.records - info.located) +
      ' 件は地図と検索の対象外です。',
  )
  if (online) {
    text(
      'date',
      date +
        ' の全国集計は位置のある ' +
        fmt(info.located) +
        ' 件が対象です。位置のない ' +
        fmt(info.records - info.located) +
        ' 件は除外しました。',
    )
    el('pages-note').hidden = false
    text(
      'pages-note',
      '広域では約2km四方の区画の中心を基準に集計します。拡大時の施設点・一覧・全国検索は国土交通省のArcGIS公開サービスから直接取得します。表示範囲や更新時期により広域の件数と異なることがあります。地図の表示範囲と、全国検索を実行したときの検索語がArcGISに送信されます。',
    )
  }
  const channels = info.channels.map(
    (v) => ({ arcgis: 'ArcGIS', graphql: 'GraphQL', local: 'ローカル入力' })[v] || v,
  )
  text('credit', info.source + '。取得経路は ' + channels.join('、') + '。')
  text('api-note', info.notice)
  text(
    'base-note',
    '標準地図は OpenStreetMap と OpenMapTiles を使用します。' +
      (info.localMap
        ? 'このPCの背景地図を読み込みます。'
        : '標準地図は tiles.shi-works.com から取得します。') +
      '淡色地図と航空写真を選んだときは国土地理院から背景タイルを取得します。',
  )
  const tokyo: LngLat = [139.791, 35.6675]
  const home = contains(info.bounds, tokyo) && info.located > 100_000
  const [w, s, e, n] = info.bounds
  try {
    setUpProtocol()
    atlas = new Atlas(info, home ? tokyo : [(w + e) / 2, (s + n) / 2], home ? 13.76 : 10, {
      select: (items) => select(items),
      clear: dismiss,
      refresh,
      error: mapError,
    })
    if (!home && !location.hash.includes('map=')) atlas.fit()
    atlas.map.on('movestart', () => {
      page = 0
    })
  } catch (err) {
    console.error(err)
    fail('地図を表示できません', 'WebGL 2 が有効なブラウザで開いてください。')
    return
  }
  setupControls()
  sheet(false)
}
void init()
