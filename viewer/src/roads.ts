import { ids, type Bounds, type Facility, type Region } from './data.ts'
import { PointIndex, type Query } from './spatial.ts'
import { type Columns, type Part, type Source } from './catalog.ts'

type Location = Columns<'pref_name' | 'municipality'>
type Details = Columns<'name' | 'route' | 'manager' | 'built_year' | 'inspection_year'>
type SearchText = { text: string; offsets: Uint32Array }
type Progress = (done: number, total: number) => void
const limit = 18

export function overlaps([w, s, e, n]: Bounds, [x, y, a, b]: Bounds) {
  return w <= a && s <= b && e >= x && n >= y
}

export function normalize(text: string) {
  return text
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[ぁ-ゖ]/g, (v) => String.fromCharCode(v.charCodeAt(0) + 96))
}
export function words(value: string) {
  const result = normalize(value).trim().split(/\s+/)
  if (!result[0] || value.length > 80 || result.length > 6) throw new RangeError('Invalid search')
  return result
}

function point(bytes: Uint8Array) {
  const data = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  const le = data.getUint8(0) === 1
  if (data.byteLength !== 21 || data.getUint32(1, le) !== 1) throw new Error('Expected WKB Point')
  const lon = data.getFloat64(5, le)
  const lat = data.getFloat64(13, le)
  if (!(lon >= 118 && lon <= 156 && lat >= 18 && lat <= 47)) throw new Error('Invalid location')
  return [Math.round(lon * 1e7), Math.round(lat * 1e7)]
}

// Keep a compact point index and two decoded attribute groups. Compressed ranges
// are shared across searches, but the national table is never expanded to objects.
export class Roads {
  private source: Source
  private index: PointIndex
  private loaded = new Map<Part, Promise<Location>>()
  private recent = new Map<Part, Promise<Details>>()
  private places?: Region[]
  private searchText = new Map<Part, SearchText>()

  constructor(source: Source) {
    this.source = source
    const n = source.config.records
    this.index = new PointIndex(new ArrayBuffer(n * 9), n)
    this.index.codes.fill(255)
  }

  private async load(part: Part): Promise<Location> {
    const [fields, { geometry }] = await Promise.all([
      this.source.read(part, ['row_id', 'dataset', 'rating', 'pref_name', 'municipality']),
      this.source.read(part, ['geometry']),
    ])
    const { x, y, codes } = this.index
    let missing = 0
    for (let i = 0; i < geometry.length; i++) {
      const row = i + part.start
      if (Number(fields.row_id[i]) !== row + 1) throw new Error('Inconsistent row_id')
      const wkb = geometry[i]
      if (!wkb) {
        missing++
        continue
      }
      const kind = ids.indexOf(fields.dataset[i])
      const grade = fields.rating[i] ?? 0
      if (kind < 0 || grade < 0 || grade > 4) throw new Error('Invalid category')
      const [lon, lat] = point(wkb)
      x[row] = lon
      y[row] = lat
      codes[row] = kind * 5 + grade
    }
    if (missing !== part.missing) throw new Error('Location count mismatch')
    return { pref_name: fields.pref_name, municipality: fields.municipality }
  }

  private locate(part: Part) {
    let task = this.loaded.get(part)
    if (!task) {
      task = this.load(part).catch((error) => {
        this.index.codes.fill(255, part.start, part.end)
        this.loaded.delete(part)
        throw error
      })
      this.loaded.set(part, task)
    }
    return task
  }

  private details(part: Part) {
    let task = this.recent.get(part)
    this.recent.delete(part)
    if (!task) {
      task = this.source.read(part, ['name', 'route', 'manager', 'built_year', 'inspection_year'])
      void task.catch(() => {
        if (this.recent.get(part) === task) this.recent.delete(part)
      })
    }
    this.recent.set(part, task)
    if (this.recent.size > 2) this.recent.delete(this.recent.keys().next().value!)
    return task
  }

  private async prepare(parts: Part[], signal: AbortSignal) {
    for (let i = 0; i < parts.length; i += 2) {
      signal.throwIfAborted()
      await Promise.all(parts.slice(i, i + 2).map((part) => this.locate(part)))
    }
    signal.throwIfAborted()
  }

  async query(query: Query, signal: AbortSignal) {
    const parts = this.source.groups.filter((g) => overlaps(g.bounds, query.bounds))
    await this.prepare(parts, signal)
    return this.index.query(query)
  }

  // PMTiles coordinates are quantized. Retrieve the original location by the
  // snapshot's 1-based MVT ID, checking that tile and GeoParquet still agree.
  async original(item: Facility): Promise<Facility> {
    const row = item.uid - 1
    const part = this.source.groups.find((g) => row >= g.start && row < g.end)
    if (!part || !Number.isInteger(row)) throw new Error('Missing tile id')
    await this.locate(part)
    const lon = this.index.x[row] / 1e7,
      lat = this.index.y[row] / 1e7
    const code = this.index.codes[row]
    if (
      code === 255 ||
      ids[Math.floor(code / 5)] !== item.dataset ||
      code % 5 !== (item.rating ?? 0) ||
      Math.max(Math.abs(item.lon - lon), Math.abs(item.lat - lat)) > 0.001
    )
      throw new Error('Inconsistent tile and GeoParquet')
    return { ...item, lon, lat, tiled: false }
  }

  private facility(part: Part, region: Location, fields: Details, i: number): Facility {
    const row = part.start + i
    const code = this.index.codes[row]
    if (code === 255) throw new Error('Missing point')
    return {
      uid: row + 1,
      lon: this.index.x[row] / 1e7,
      lat: this.index.y[row] / 1e7,
      dataset: ids[Math.floor(code / 5)],
      rating: code % 5 || null,
      name: fields.name[i],
      route: fields.route[i],
      manager: fields.manager[i],
      pref_name: region.pref_name[i],
      municipality: region.municipality[i],
      built_year: fields.built_year[i],
      inspection_year: fields.inspection_year[i],
    }
  }

  async list(rows: number[], signal: AbortSignal) {
    const items: Facility[] = []
    // PointIndex emits rows in file order, including at group boundaries.
    for (const part of this.source.groups) {
      const selected = rows.filter((i) => i >= part.start && i < part.end)
      if (!selected.length) continue
      signal.throwIfAborted()
      const [region, fields] = await Promise.all([this.locate(part), this.details(part)])
      for (const row of selected) items.push(this.facility(part, region, fields, row - part.start))
    }
    return items
  }

  async regions(signal: AbortSignal) {
    if (this.places) return this.places
    await this.prepare(this.source.groups, signal)
    const areas = new Map<string, Region>()
    function add(label: string, x: number, y: number) {
      const prev = areas.get(label)
      if (!prev) {
        areas.set(label, { label, n: 1, bounds: [x, y, x, y] })
        return
      }
      prev.n++
      const b = prev.bounds
      b[0] = Math.min(x, b[0])
      b[1] = Math.min(y, b[1])
      b[2] = Math.max(x, b[2])
      b[3] = Math.max(y, b[3])
    }
    for (const part of this.source.groups) {
      const region = await this.locate(part)
      for (let row = part.start; row < part.end; row++) {
        if (this.index.codes[row] === 255) continue
        const pref = region.pref_name[row - part.start]
        const city = region.municipality[row - part.start]
        if (!pref || !/^[一-鿿]{2,3}[都道府県]$/u.test(pref)) continue
        const x = this.index.x[row] / 1e7,
          y = this.index.y[row] / 1e7
        add(pref, x, y)
        if (city && /^[一-鿿々ヶケぁ-んァ-ヶ]{1,14}[市区町村]$/u.test(city)) add(pref + city, x, y)
      }
    }
    this.places = [...areas.values()].filter((r) => r.n >= 10)
    return this.places
  }

  // Cache one string per group with row offsets. Whitespace separates terms,
  // so a term cannot match across fields. Keep full details only for top hits.
  private async searchable(
    part: Part,
    signal: AbortSignal,
  ): Promise<SearchText & { details?: (i: number) => Facility }> {
    const saved = this.searchText.get(part)
    if (saved) return saved
    const [region, fields, { kana }] = await Promise.all([
      this.locate(part),
      this.details(part),
      this.source.read(part, ['kana']),
    ])
    signal.throwIfAborted()
    const rows = part.end - part.start
    const offsets = new Uint32Array(rows + 1)
    const lines = new Array<string>(rows)
    const cell = (s: string | null) => s?.replaceAll('\t', ' ') ?? ''
    for (let i = 0; i < rows; i++) {
      const address = (region.pref_name[i] ?? '') + (region.municipality[i] ?? '')
      lines[i] = normalize(
        [cell(fields.name[i]), cell(kana[i]), cell(fields.route[i]), address].join('\t'),
      )
      offsets[i + 1] = offsets[i] + lines[i].length
    }
    const index = { text: lines.join(''), offsets }
    this.searchText.set(part, index)
    return { ...index, details: (i) => this.facility(part, region, fields, i) }
  }

  async search(value: string, signal: AbortSignal, progress: Progress) {
    const terms = words(value)
    const query = terms.join(' ')
    let count = 0,
      completed = 0
    const hits: { score: number; row: number; item?: Facility }[] = []
    const groups = this.source.groups
    for (const part of groups) {
      signal.throwIfAborted()
      const { text, offsets, details } = await this.searchable(part, signal)
      for (let i = 0; i < part.end - part.start; i++) {
        const row = part.start + i
        if (this.index.codes[row] === 255) continue
        const line = text.slice(offsets[i], offsets[i + 1])
        if (!terms.every((word) => line.includes(word))) continue
        count++
        if (hits.length === limit && !hits[limit - 1].score) continue
        const [name, reading, route] = line.split('\t', 3)
        const score =
          name === query || reading === query
            ? 0
            : terms.includes(name) || terms.includes(reading)
              ? 1
              : name.startsWith(query) || reading.startsWith(query) || route === query
                ? 2
                : 3
        if (hits.length === limit && hits[limit - 1].score <= score) continue
        hits.push({ score, row, item: details?.(i) })
        hits.sort((a, b) => a.score - b.score)
        if (hits.length > limit) hits.pop()
      }
      progress(++completed, groups.length)
      // Give cancellation, a new viewport, or a newer query a turn between groups.
      await new Promise((resolve) => setTimeout(resolve, 0))
    }
    signal.throwIfAborted()
    const missing = hits.filter((hit) => !hit.item).map((hit) => hit.row)
    const items = await this.list(missing, signal)
    const byId = new Map(items.map((item) => [item.uid, item]))
    return { count, items: hits.map(({ row, item }) => item ?? byId.get(row + 1)!) }
  }
}
