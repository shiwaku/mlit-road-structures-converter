import overviewUrl from './overview.json.gz?url'
import { ids, type Bounds, type Facility, type Region } from './data.ts'
import { ArcGIS, nationwide, pause, type Cursor } from './arcgis.ts'
import { enclose, liveIndex, unpack, type OverviewFile } from './overview.ts'
import { DETAIL_ZOOM, type PointIndex, type Query, type Summary } from './spatial.ts'

export type Phase = {
  kind: 'overview' | 'complete' | 'loading' | 'partial'
  completed: number
  failed: number
}
type Update = (summary: Summary, phase: Phase, markers?: Facility[]) => void
type Area = {
  bounds: Bounds
  items: Facility[]
  index: PointIndex
  completed: number
  failed: number
  controller: AbortController
}
type Page = { items: Facility[]; next?: Cursor }

function expand([w, s, e, n]: Bounds): Bounds {
  const dx = Math.max(0.005, (e - w) * 0.18),
    dy = Math.max(0.005, (n - s) * 0.18)
  return [w - dx, s - dy, e + dx, n + dy]
}
const outside = ([w, s, e, n]: Bounds) =>
  e < nationwide[0] || n < nationwide[1] || w > nationwide[2] || s > nationwide[3]

export async function openPages() {
  const response = await fetch(overviewUrl)
  if (!response.ok) throw new Error('Mesh unavailable')
  const bytes = await response.arrayBuffer()
  // Static servers differ in whether they set Content-Encoding for a .gz file.
  const compressed = new Uint8Array(bytes, 0, 2)[0] === 31
  const stream = new Blob([bytes]).stream()
  const input = compressed ? stream.pipeThrough(new DecompressionStream('gzip')) : stream
  const file: OverviewFile = await new Response(input).json()
  return new PublicMap(unpack(file))
}

export class PublicMap {
  private service = new ArcGIS()
  private area?: Area
  private query?: Query
  private update?: Update
  private pages = { key: '', items: [] as Page[] }
  constructor(readonly overview: ReturnType<typeof unpack>) {}

  regions(value: string): Region[] {
    const terms = value.normalize('NFKC').trim().split(/\s+/)
    const exact = terms.join('')
    return this.overview.places
      .filter((r) => terms.every((t) => r.label.includes(t)))
      .sort((a, b) => Number(b.label === exact) - Number(a.label === exact) || b.n - a.n)
      .slice(0, 4)
  }
  search(
    value: string,
    signal: AbortSignal,
    onProgress: (items: Facility[], completed: number) => void,
  ) {
    return this.service.search(value, signal, onProgress)
  }

  refresh(query: Query, update: Update) {
    this.update = update
    this.query = query
    if (query.zoom < DETAIL_ZOOM) {
      if (this.area && this.area.completed < ids.length) this.clear()
      update(this.overview.grid.query(query), { kind: 'overview', completed: 0, failed: 0 })
      return
    }
    const area = this.area
    if (area && enclose(area.bounds, query.bounds)) {
      this.emit(area, false)
      return
    }
    this.clear()
    const next: Area = {
      bounds: expand(query.bounds),
      controller: new AbortController(),
      items: [],
      index: liveIndex([]),
      completed: 0,
      failed: 0,
    }
    this.area = next
    if (outside(next.bounds)) next.completed = ids.length
    this.emit(next, true)
    if (!next.completed) void this.load(next)
  }
  clear() {
    this.area?.controller.abort()
    this.area = undefined
  }
  private emit(area: Area, changed: boolean) {
    if (this.area !== area || !this.query || this.query.zoom < DETAIL_ZOOM) return
    const { completed, failed } = area
    const kind = completed !== ids.length ? 'loading' : failed ? 'partial' : 'complete'
    this.update?.(
      area.index.query(this.query),
      { kind, completed, failed },
      changed ? area.items : undefined,
    )
  }
  private async load(area: Area) {
    const signal = area.controller.signal
    try {
      await pause(200, signal)
    } catch {
      return
    }
    for (let kind = 0; kind < ids.length; kind++) {
      let offset = 0
      const chunk: Facility[] = []
      try {
        while (true) {
          const batch = await this.service.query(kind, area.bounds, '1=1', offset, 1000, signal)
          signal.throwIfAborted()
          chunk.push(...batch.items)
          if (!batch.more) break
          if (batch.next <= offset || batch.next >= 50000) throw new Error('Zoom in for a smaller area')
          offset = batch.next
        }
        area.items.push(...chunk)
        if (chunk.length) area.index = liveIndex(area.items)
      } catch {
        if (signal.aborted) return
        area.failed++
      }
      area.completed++
      this.emit(area, chunk.length > 0)
    }
  }

  async list(summary: Summary, signal: AbortSignal) {
    const q = this.query
    if (!q) throw new Error('No viewport')
    if (q.zoom >= DETAIL_ZOOM) {
      const items = this.area?.items ?? []
      return { items: summary.rows.map((i) => items[i]), wide: false, more: false }
    }
    const key = JSON.stringify([q.bounds.map((v) => v.toFixed(6)), q.filters])
    if (this.pages.key !== key) this.pages = { key, items: [] }
    const pages = this.pages.items
    while (pages.length <= summary.page) {
      const last = pages.at(-1)
      if (last && !last.next) return { items: [], wide: true, more: false }
      const extent = enclose(q.bounds, this.overview.config.bounds) ? nationwide : q.bounds
      const next = await this.service.list(extent, q.filters, signal, last?.next)
      signal.throwIfAborted()
      pages.push(next)
    }
    const current = pages[summary.page]
    return { items: current.items, wide: true, more: !!current.next }
  }
}
