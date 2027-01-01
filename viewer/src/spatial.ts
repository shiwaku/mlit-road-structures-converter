import { active, grades, kinds, type Bounds, type Filters } from './data.ts'

export const DETAIL_ZOOM = 11
export const PAGE_SIZE = 24
export type Query = {
  bounds: Bounds
  zoom: number
  filters: Filters
  page?: number
}
export type Group = { n: number; lon: number; lat: number; radius: number }
type Bucket = { n: number; x: number; y: number }
function radius(n: number) {
  return [13, 15, 18, 23, 26, 30][Math.min(String(n).length, 6) - 1]
}

// Neighbouring cells can share an edge, even though their centres of mass
// are almost identical. Merge those bubbles without dropping any records.
function bubbles(cells: Iterable<Bucket>, zoom: number): Group[] {
  const world = 512 * 2 ** zoom
  const groups: Bucket[] = []
  for (const cell of cells) {
    const b = { n: cell.n, x: cell.x / cell.n / 360, y: cell.y / cell.n }
    for (let j = groups.length - 1; j >= 0; j--) {
      const prev = groups[j]
      const dx = (prev.x - b.x) * world,
        dy = (prev.y - b.y) * world
      if (Math.abs(dx) > 66 || Math.abs(dy) > 66) continue
      const gap = radius(b.n) + radius(prev.n) + 6
      if (dx * dx + dy * dy >= gap * gap) continue
      b.x = (b.x * b.n + prev.x * prev.n) / (prev.n + b.n)
      b.y = (b.y * b.n + prev.y * prev.n) / (prev.n + b.n)
      b.n += prev.n
      groups.splice(j, 1)
      j = groups.length // Re-check the new centre.
    }
    groups.push(b)
  }
  return groups.map((b) => ({ n: b.n, lon: b.x * 360, lat: latitude(b.y), radius: radius(b.n) }))
}
export type Summary = {
  total: number
  count: number
  kinds: number[]
  grades: number[]
  groups: Group[]
  rows: number[]
  page: number
}

// Normalised Mercator coordinates keep the overview grid fixed during a pan.
export function mercatorY(lat: number) {
  return (1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2
}
function latitude(y: number) {
  return (Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180) / Math.PI
}

export class PointIndex {
  readonly x: Int32Array
  readonly y: Int32Array
  readonly codes: Uint8Array
  readonly weights?: Uint32Array
  constructor(buffer: ArrayBuffer, size: number, weights?: Uint32Array) {
    if (weights && weights.length !== size) throw new Error('集計サイズが異なります。')
    this.weights = weights
    if (buffer.byteLength !== size * 9) throw new Error('位置情報の形式を確認してください。')
    this.x = new Int32Array(buffer, 0, size)
    this.y = new Int32Array(buffer, size * 4, size)
    this.codes = new Uint8Array(buffer, size * 8)
  }

  query({ bounds, filters, zoom, page }: Query): Summary {
    const [west, south, east, north] = bounds.map((deg) => deg * 1e7)
    const out: Summary = {
      total: 0,
      count: 0,
      kinds: kinds.map(() => 0),
      grades: grades.map(() => 0),
      groups: [],
      rows: [],
      page: page ?? 0,
    }
    // PMTiles summary cells have no cross tabulation by grade and kind.
    // Count original points for every zoom, including the edge of the viewport.
    const grid = Math.round(2 ** (Math.floor(zoom) + 3) * (zoom >= 7 ? 0.68 : 1))
    const buckets = new Map<number, Bucket>()
    const start = out.page * PAGE_SIZE
    const { x, y, codes } = this
    for (let i = 0; i < codes.length; i++) {
      if (x[i] < west || x[i] > east || y[i] < south || y[i] > north) continue
      const weight = this.weights?.[i] ?? 1
      out.total += weight
      const kind = Math.floor(codes[i] / grades.length)
      const grade = codes[i] % grades.length
      const byKind = active(filters.kinds, kind)
      const byGrade = active(filters.grades, grade)
      if (byKind) out.grades[grade] += weight
      if (byGrade) out.kinds[kind] += weight
      if (!byKind || !byGrade) continue
      if (!this.weights && page !== undefined && out.count >= start && out.rows.length < PAGE_SIZE)
        out.rows.push(i)
      out.count += weight
      if (zoom >= DETAIL_ZOOM) continue
      const lng = x[i] / 1e7
      const row = mercatorY(y[i] / 1e7)
      const key = Math.floor(((lng + 180) / 360) * grid) + Math.floor(row * grid) * grid
      const previous = buckets.get(key)
      if (previous) {
        previous.n += weight
        previous.x += lng * weight
        previous.y += row * weight
      } else buckets.set(key, { n: weight, x: lng * weight, y: row * weight })
    }
    out.groups = bubbles(buckets.values(), zoom)
    return out
  }
}
