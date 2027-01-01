// The hosted viewer queries the official, public point layers. Keep this
// list independent from the broader schema used by the local converter.
import { active, all, contains, ids, type Bounds, type Facility, type Filters } from './data.ts'
import { PAGE_SIZE } from './spatial.ts'

const root = 'https://services8.arcgis.com/7WU6MyYwq0ewt100/ArcGIS/rest/services/'
const field = {
  name: 'RSDB_syogen_shisetsu_meisyou',
  route: 'RSDB_syogen_rosen_meisyou',
  municipality: 'RSDB_syogen_gyousei_kuiki_shikuchouson_mei',
  pref: 'RSDB_syogen_gyousei_kuiki_todoufuken_mei',
  manager: 'RSDB_syogen_kanrisya_meisyou',
  inspected: 'RSDB_tenken_nendo',
  rating: 'RSDB_tenken_kiroku_hantei_kubun',
}
const furigana = 'RSDB_syogen_shisetsu_furigana'
const years = ['kasetsu', 'kensetsu', 'kansei', 'kansei', 'kasetsu', 'setti', 'kansei']
const built = (kind: number) => 'RSDB_syogen_' + years[kind] + '_nendo'
export const nationwide: Bounds = [118, 18, 156, 47]
export function fields(kind: number) {
  if (!ids[kind]) throw new Error('Unknown layer')
  return [...Object.values(field), built(kind), ...(kind < 5 ? [furigana] : [])]
}
export function gradeClause(mask: number) {
  if (mask === all.grades) return '1=1'
  const values = [1, 2, 3, 4].filter((i) => active(mask, i)).map((n) => "'" + n + "'")
  const key = field.rating
  const parts = values.length ? [key + ' IN (' + values.join(',') + ')'] : []
  if (active(mask, 0)) parts.push(key + ' IS NULL', key + " NOT IN ('1','2','3','4')")
  return parts.length ? '(' + parts.join(' OR ') + ')' : '1=0'
}

// The ArcGIS SQL endpoint accepts a fixed set of columns. Text is restricted
// to literal words before building LIKE expressions, including after NFKC.
export function terms(value: string) {
  const words = value.normalize('NFKC').trim().split(/\s+/)
  if (
    words.length > 6 ||
    value.length > 80 ||
    !words.every((w) => /^[\p{L}\p{M}\p{N}ー・().+\/-]+$/u.test(w))
  )
    throw new Error('日本語・英数字を中心に6語以内で入力してください。')
  return words
}
export function textClause(value: string, kind: number) {
  return terms(value)
    .map((word) => {
      const keys = [
        field.name,
        field.route,
        field.pref,
        field.municipality,
        ...(kind < 5 ? [furigana] : []),
      ]
      const kata = word.replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 96))
      const wide = word.replace(/[0-9A-Za-z]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 65248))
      const variants = [...new Set([word, kata, wide])]
      return '(' + keys.flatMap((k) => variants.map((w) => k + " LIKE '%" + w + "%'")).join(' OR ') + ')'
    })
    .join(' AND ')
}

type Row = { geometry?: { x: number; y: number } | null; attributes: Record<string, unknown> }
type ResponseData = {
  error?: unknown
  features?: Row[]
  exceededTransferLimit?: boolean
  spatialReference?: { wkid?: number; latestWkid?: number }
}
function clean(v: unknown) {
  if (typeof v !== 'string') return null
  const t = v.trim()
  return !t || /^(?:null|none|-|－)$/i.test(t) ? null : t
}
function year(v: unknown) {
  const n = Number(v)
  return Number.isInteger(n) && n >= 1800 && n <= new Date().getFullYear() + 1 ? n : null
}
export function feature(row: Row, kind: number, id: number): Facility | undefined {
  const a = row.attributes,
    point = row.geometry
  if (
    !point ||
    !Number.isFinite(point.x) ||
    !Number.isFinite(point.y) ||
    !contains(nationwide, [point.x, point.y])
  )
    return
  const raw = String(a[field.rating] ?? '')
    .normalize('NFKC')
    .trim()
    .toUpperCase()
  const grade = ['', 'I', 'II', 'III', 'IV'].indexOf(raw)
  return {
    uid: id,
    dataset: ids[kind],
    lon: point.x,
    lat: point.y,
    name: clean(a[field.name]),
    route: clean(a[field.route]),
    manager: clean(a[field.manager]),
    pref_name: clean(a[field.pref]),
    municipality: clean(a[field.municipality]),
    inspection_year: year(a[field.inspected]),
    built_year: year(a[built(kind)]),
    rating: /^[1-4]$/.test(raw) ? Number(raw) : grade > 0 ? grade : null,
  }
}
export function parameters(kind: number, bounds: Bounds, where: string, offset: number, size: number) {
  // For a whole-country query, avoid a redundant spatial scan. Validate
  // coordinates on each result, including rows without a geometry.
  const params = new URLSearchParams({
    f: 'json',
    where,
    outFields: fields(kind).join(','),
    orderByFields: 'ObjectId ASC',
    outSR: '4326',
    returnGeometry: 'true',
    resultOffset: String(offset),
    resultRecordCount: String(size),
  })
  if (bounds !== nationwide) {
    params.set('geometry', bounds.map((v) => v.toFixed(7)).join(','))
    params.set('geometryType', 'esriGeometryEnvelope')
    params.set('inSR', '4326')
    params.set('spatialRel', 'esriSpatialRelIntersects')
  }
  return params
}

export function pause(ms: number, signal: AbortSignal) {
  signal.throwIfAborted()
  return new Promise<void>((resolve, reject) => {
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel)
      resolve()
    }, ms)
    function cancel() {
      clearTimeout(timer)
      reject(signal.reason)
    }
    signal.addEventListener('abort', cancel, { once: true })
  })
}
type Batch = { items: Facility[]; more: boolean; next: number }
export class ArcGIS {
  private sequence = 0
  private available = new Map<number, number>()
  private tail: Promise<void> = Promise.resolve()

  // Serialise map/list/search requests. Never send two pages for the same
  // service back-to-back, even if a new pan cancels the previous request.
  query(
    kind: number,
    bounds: Bounds,
    where: string,
    offset: number,
    size: number,
    signal: AbortSignal,
  ): Promise<Batch> {
    const run = async () => {
      signal.throwIfAborted()
      const delay = (this.available.get(kind) ?? 0) - Date.now()
      if (delay > 0) await pause(delay, signal)
      signal.throwIfAborted()
      const endpoint = root + ids[kind] + '/FeatureServer/0/query'
      const body = parameters(kind, bounds, where, offset, size)
      const text = body.toString()
      const post = text.length > 1800
      const controller = new AbortController()
      const cancel = () => controller.abort()
      signal.addEventListener('abort', cancel, { once: true })
      const timeout = setTimeout(cancel, 18000)
      this.available.set(kind, Date.now() + 1200)
      try {
        const response = await fetch(post ? endpoint : endpoint + '?' + text, {
          method: post ? 'POST' : 'GET',
          body: post ? body : undefined,
          credentials: 'omit',
          signal: controller.signal,
          referrerPolicy: 'no-referrer',
        })
        if (response.status === 429) {
          this.available.set(
            kind,
            Date.now() + Math.max(60, Number(response.headers.get('Retry-After')) || 0) * 1000,
          )
        }
        if (!response.ok) throw new Error('ArcGIS ' + response.status)
        const data: ResponseData = await response.json()
        const sr = data.spatialReference
        if (data.error || !Array.isArray(data.features) || (sr && (sr.latestWkid ?? sr.wkid) !== 4326))
          throw new Error('ArcGIS の応答形式を確認してください。')
        if (data.exceededTransferLimit && !data.features.length) throw new Error('Empty ArcGIS page')
        const items: Facility[] = []
        for (const row of data.features) {
          const item = feature(row, kind, ++this.sequence)
          if (item && contains(bounds, [item.lon, item.lat])) items.push(item)
        }
        return { items, more: !!data.exceededTransferLimit, next: offset + data.features.length }
      } finally {
        clearTimeout(timeout)
        signal.removeEventListener('abort', cancel)
      }
    }
    const result = this.tail.then(run)
    this.tail = result.then(
      () => {},
      () => {},
    )
    return result
  }

  async search(
    value: string,
    signal: AbortSignal,
    onProgress: (items: Facility[], completed: number) => void,
  ) {
    const wanted = terms(value).join(' ')
    const hits: Facility[] = []
    let failed = 0
    for (let k = 0; k < ids.length; k++) {
      try {
        const result = await this.query(k, nationwide, textClause(value, k), 0, 18, signal)
        hits.push(...result.items)
      } catch {
        signal.throwIfAborted()
        failed++
      }
      hits.sort(
        (a, b) =>
          Number(b.name?.normalize('NFKC') === wanted) - Number(a.name?.normalize('NFKC') === wanted),
      )
      if (k + 1 < ids.length) onProgress(hits.slice(0, 18), k + 1)
    }
    return { items: hits.slice(0, 18), failed }
  }

  // For nationwide lists, keep a cursor per layer and ask for only the
  // next page. No download of the entire point set is needed.
  async list(bounds: Bounds, filters: Filters, signal: AbortSignal, cursor?: Cursor) {
    let kind = cursor?.kind ?? 0,
      offset = cursor?.offset ?? 0
    const rows: Facility[] = cursor?.extra ? [cursor.extra] : []
    const where = gradeClause(filters.grades)
    while (kind < ids.length && rows.length <= PAGE_SIZE && filters.grades) {
      if (!active(filters.kinds, kind)) {
        kind++
        continue
      }
      const result = await this.query(kind, bounds, where, offset, PAGE_SIZE + 1 - rows.length, signal)
      rows.push(...result.items)
      if (!result.more) {
        kind++
        offset = 0
      } else offset = result.next
    }
    const next = rows.length > PAGE_SIZE ? { kind, offset, extra: rows[PAGE_SIZE] } : undefined
    return { items: rows.slice(0, PAGE_SIZE), next }
  }
}
export type Cursor = { kind: number; offset: number; extra: Facility }
