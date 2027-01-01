import { address, fmt, grade, ids, kinds, title, type Facility } from './data.ts'
import { icon, type Icon } from './icons.ts'

export function el<T extends HTMLElement = HTMLElement>(id: string): T {
  const found = document.getElementById(id)
  if (!found) throw new Error(id)
  return found as T
}
export function text(id: string, value: string) {
  const node = el(id)
  if (node.textContent !== value) node.textContent = value
}
export function click(id: string, action: () => void) {
  el(id).addEventListener('click', action)
}

export function setupIcons() {
  for (const item of document.querySelectorAll<HTMLElement>('[data-icon]')) {
    item.insertAdjacentHTML('afterbegin', icon(item.dataset.icon as Icon))
  }
}
let timer: number | undefined
export function notify(message: string) {
  window.clearTimeout(timer)
  text('notice', message)
  el('notice').hidden = false
  timer = window.setTimeout(() => {
    el('notice').hidden = true
  }, 4200)
}

export function fail(heading: string, description: string, command = '') {
  text('problem', heading)
  text('guide', description)
  text('command', command)
  el('command').hidden = !command
  el('failure').hidden = false
  el('app').inert = true
  el('retry').focus()
}

export function element(tag: string, className: string, value?: string) {
  const item = document.createElement(tag)
  item.className = className
  if (value !== undefined) item.textContent = value
  return item
}

export function choice(symbol: Icon, heading: string, caption: string, select: () => void) {
  const button = document.createElement('button')
  button.className = 'choice'
  const lead = element('span', 'choice-icon')
  lead.innerHTML = icon(symbol)
  const description = element('span', 'choice-caption')
  description.append(element('strong', '', heading), element('small', '', caption))
  button.append(lead, description)
  button.onclick = select
  return button
}

export function facilityRow(item: Facility, select: () => void) {
  const kind = kinds[ids.indexOf(item.dataset)]
  const g = grade(item)
  const line = choice(
    kind[0],
    title(item),
    [address(item), item.route].filter(Boolean).join(' ・ '),
    select,
  )
  const badge = element('span', 'grade-badge', g.mark)
  badge.style.setProperty('--grade', g.color)
  badge.setAttribute('aria-label', g.label)
  line.append(badge)
  return line
}

export function showDetails(v: Facility) {
  const target = el('details')
  const kind = kinds[ids.indexOf(v.dataset)]
  const tag = element('span', 'kind-badge', kind[1])
  tag.insertAdjacentHTML('afterbegin', icon(kind[0]))
  const g = grade(v)
  const assessment = element('div', 'assessment')
  const year = (value?: number | null) => (value ? value + '年度' : '不明')
  assessment.style.setProperty('--grade', g.color)
  const summary = element('div', '')
  summary.append(element('small', '', '健全性の判定'), element('strong', '', g.label))
  assessment.append(element('b', '', g.mark), summary)
  const table = element('dl', '')
  for (const [key, value] of [
    ['点検年度', year(v.inspection_year)],
    [kind[2], year(v.built_year)],
    ['路線名', v.route],
    ['管理者', v.manager],
    ['所在地', address(v)],
    ['緯度・経度', v.tiled ? '元の座標を確認中…' : coord(v)],
  ]) {
    table.append(element('dt', '', key || ''), element('dd', '', value || '不明'))
  }
  target.replaceChildren(
    tag,
    element('h3', '', title(v)),
    assessment,
    table,
    element('p', 'detail-note', '判定は点検時の記録です。現在の通行可否は示していません。'),
  )
  target.scrollTop = 0
}

export function coord(v: Facility) {
  return v.lat.toFixed(5) + ', ' + v.lon.toFixed(5)
}

export function pagination(total: number, page: number, perPage: number) {
  const end = (page + 1) * perPage
  el<HTMLButtonElement>('previous').disabled = page === 0
  el<HTMLButtonElement>('next').disabled = end >= total
  text('list-count', fmt(total) + ' 件')
  text(
    'page-label',
    total ? fmt(page * perPage + 1) + ' – ' + fmt(Math.min(total, end)) + ' / ' + fmt(total) : '0 件',
  )
}
