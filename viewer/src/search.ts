import { fmt, request, type Bounds, type Facility, type Results } from './data.ts'
import { choice, click, el, element, facilityRow, text } from './ui.ts'
import type { PublicMap } from './pages.ts'

export function setupSearch(
  go: (b: Bounds) => void,
  choose: (item: Facility) => void,
  online?: PublicMap,
) {
  const published = import.meta.env.MODE === 'pages'
  const field = el<HTMLInputElement>('search')
  const pane = el('suggestions')
  const list = el('hits')
  let current = -1
  let timer: number | undefined
  let pending: AbortController | undefined
  let options: HTMLButtonElement[] = []
  let submitOnLoad = false
  function clear() {
    current = -1
    field.removeAttribute('aria-activedescendant')
    options = []
    list.replaceChildren()
    list.scrollTop = 0
  }
  function hide() {
    submitOnLoad = false
    window.clearTimeout(timer)
    pending?.abort()
    pane.hidden = true
    field.setAttribute('aria-expanded', 'false')
    field.removeAttribute('aria-activedescendant')
    el('erase').hidden = !field.value
  }
  function done() {
    field.value = ''
    hide()
    field.blur()
  }
  function option(button: HTMLButtonElement) {
    button.id = 'result-' + options.length
    button.setAttribute('role', 'option')
    button.setAttribute('aria-selected', 'false')
    button.tabIndex = -1
    list.append(button)
    options.push(button)
  }
  function caption(value: string) {
    list.append(element('p', 'search-heading', value))
  }
  function showResults(r: Results, prompt?: string) {
    clear()
    if (prompt) {
      option(
        choice(
          'search',
          '「' + prompt + '」を全国から検索',
          'このブラウザ内で施設名・路線名・よみがなを検索',
          () => void searchCatalog(prompt),
        ),
      )
    }
    if (r.regions.length) caption('地域')
    for (const area of r.regions) {
      option(
        choice('map', area.label, '位置のある施設 ' + fmt(area.n) + ' 件', () => {
          done()
          go(area.bounds)
        }),
      )
    }
    if (r.count)
      caption(
        (online ? '施設候補　' : '施設　') +
          fmt(r.count) +
          ' 件' +
          (r.items.length < r.count ? 'のうち上位 ' + r.items.length + ' 件' : ''),
      )
    for (const item of r.items) {
      option(
        facilityRow(item, () => {
          done()
          choose(item)
        }),
      )
    }
    text('search-alert', '地域 ' + r.regions.length + ' 件、施設 ' + r.count + ' 件')
    if (!options.length)
      list.append(
        element(
          'p',
          'message',
          '該当する施設や地域がありません。地名や路線名を短くしてお試しください。',
        ),
      )
  }
  async function searchCatalog(value: string) {
    if (!online) return
    window.clearTimeout(timer)
    clear()
    pending?.abort()
    const { signal } = (pending = new AbortController())
    if (value.length > 80 || value.normalize('NFKC').trim().split(/\s+/).length > 6) {
      list.append(element('p', 'message', '検索語は80文字・6語以内で入力してください。'))
      return
    }
    const progress = element('p', 'search-heading', '全国の施設を検索中…')
    list.append(progress)
    try {
      const { items, count } = await online.search(value, signal, (done, total) => {
        progress.textContent = '全国の施設を検索中　' + Math.round((100 * done) / total) + '%'
      })
      const regions = await online.regions(value, signal)
      if (!signal.aborted) showResults({ regions, count, items })
    } catch {
      if (signal.aborted) return
      clear()
      option(choice('search', '施設を検索できませんでした', '再試行', () => void searchCatalog(value)))
    }
  }
  async function suggest(value: string) {
    if (!online) return
    const { signal } = (pending = new AbortController())
    try {
      const regions = await online.regions(value, signal)
      if (!signal.aborted && regions.length) showResults({ regions, items: [], count: 0 }, value)
    } catch {
      // The explicit nationwide search button stays available for a retry.
    }
  }
  async function query(value: string) {
    const controller = (pending = new AbortController())
    try {
      const r = await request<Results>('/api/search?q=' + encodeURIComponent(value), controller.signal)
      if (!controller.signal.aborted) {
        showResults(r)
        if (submitOnLoad) options[0]?.click()
        submitOnLoad = false
      }
    } catch {
      if (!controller.signal.aborted)
        list.replaceChildren(
          element('p', 'message', '検索できませんでした。検索語は6語以内で入力してください。'),
        )
    }
  }
  function open() {
    submitOnLoad = false
    window.clearTimeout(timer)
    pending?.abort()
    pane.hidden = false
    field.setAttribute('aria-expanded', 'true')
    el('erase').hidden = false
    clear()
    const value = field.value.trim()
    if (!value) {
      caption('全国の施設を検索')
      list.append(
        element(
          'p',
          'example',
          online
            ? '地名の候補は入力中に表示されます。施設名・路線名・よみがなはEnterで全国から検索できます。'
            : '施設名、地名、路線名のほか、よみがなでも検索できます。',
        ),
      )
      const examples = element('div', 'examples')
      for (const example of ['日本橋', '東京都 中央区', '国道1号']) {
        const button = document.createElement('button')
        button.textContent = example
        button.onclick = () => {
          field.focus()
          field.value = example
          open()
        }
        examples.append(button)
      }
      list.append(examples)
      return
    }
    if (published) {
      showResults({ regions: [], items: [], count: 0 }, value)
      timer = window.setTimeout(() => void suggest(value), 180)
      return
    }
    list.append(element('p', 'message', '全国の施設を検索中…'))
    timer = window.setTimeout(() => query(value), 220)
  }
  field.addEventListener('input', (e) => {
    if (!(e as InputEvent).isComposing) open()
  })
  field.addEventListener('compositionend', open)
  field.addEventListener('focus', open)
  field.addEventListener('click', () => {
    if (pane.hidden) open()
  })
  click('erase', done)
  window.addEventListener('keydown', (e) => {
    if (el<HTMLDialogElement>('about').open || e.isComposing) return
    if (e.key === '/' && document.activeElement !== field && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault()
      field.focus()
    }
  })
  field.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      done()
      return
    }
    if (pane.hidden) return
    if (e.key === 'Enter') {
      e.preventDefault()
      if (options.length) options[Math.max(current, 0)].click()
      else submitOnLoad = Boolean(field.value.trim())
      return
    }
    if (!options.length) return
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    e.preventDefault()
    options[current]?.setAttribute('aria-selected', 'false')
    current =
      current < 0
        ? e.key === 'ArrowDown'
          ? 0
          : options.length - 1
        : (current + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length
    options[current].setAttribute('aria-selected', 'true')
    options[current].scrollIntoView({ block: 'nearest' })
    field.setAttribute('aria-activedescendant', options[current].id)
  })
  const outside = (e: Event) => {
    if (!pane.hidden && !el('finder').contains(e.target as Node)) hide()
  }
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
  return done
}
