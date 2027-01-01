import { ids, type Bounds, type Catalog, type Facility, type Region } from './data.ts'
import { PointIndex } from './spatial.ts'

export type OverviewFile = {
  version: number
  scale: number
  generated: string
  records: number
  located: number
  cells: number[][]
  places: [string, number, number, number, number, number][]
}

export function unpack(data: OverviewFile) {
  if (data.version !== 1 || data.scale !== 50) throw new Error('Unsupported mesh')
  const size = data.cells.reduce((n, cell) => n + cell.length / 2 - 1, 0)
  const weights = new Uint32Array(size)
  const grid = new PointIndex(new ArrayBuffer(9 * size), size, weights)
  let i = 0,
    total = 0
  let west = 180,
    east = -180,
    south = 90,
    north = -90
  for (const cell of data.cells) {
    const [x, y] = cell
    west = Math.min(west, x / data.scale)
    east = Math.max(east, (x + 1) / data.scale)
    south = Math.min(south, y / data.scale)
    north = Math.max(north, (y + 1) / data.scale)
    for (let j = 2; j < cell.length; j += 2) {
      grid.x[i] = ((x + 0.5) * 1e7) / data.scale
      grid.y[i] = ((y + 0.5) * 1e7) / data.scale
      grid.codes[i] = cell[j]
      weights[i] = cell[j + 1]
      total += weights[i++]
    }
  }
  if (i !== size || total !== data.located || !total) throw new Error('Invalid mesh total')
  const places: Region[] = data.places.map(([label, n, w, s, e, t]) => ({
    label,
    n,
    bounds: [w / data.scale, s / data.scale, e / data.scale, t / data.scale],
  }))
  const config: Catalog = {
    ready: true,
    live: true,
    localMap: false,
    kinds: ids,
    bounds: [west, south, east, north],
    generated: data.generated,
    records: data.records,
    located: data.located,
    source: '出典　全国道路施設点検データベース（一般財団法人日本みち研究所、国土交通省）を加工',
    notice:
      'このサービスは、国土交通データプラットフォームの API 機能を使用していますが、最新のデータを保証するものではありません。',
    channels: ['arcgis'],
  }
  return { config, grid, places }
}

export function liveIndex(items: Facility[]) {
  const points = new PointIndex(new ArrayBuffer(items.length * 9), items.length)
  items.forEach((v, i) => {
    points.x[i] = Math.round(v.lon * 1e7)
    points.y[i] = Math.round(v.lat * 1e7)
    points.codes[i] = ids.indexOf(v.dataset) * 5 + (v.rating || 0)
  })
  return points
}

export function enclose([w, s, e, n]: Bounds, [x, y, a, b]: Bounds) {
  return x >= w && a <= e && y >= s && b <= n
}
