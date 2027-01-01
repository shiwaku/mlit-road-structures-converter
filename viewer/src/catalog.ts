import { decompress } from 'fzstd'
import { parquetMetadataAsync, parquetRead, type AsyncBuffer, type FileMetaData } from 'hyparquet'
import { ids, type Bounds, type Catalog } from './data.ts'

const id = 'jp-mlit/road-structures'
export const collectionURL = 'https://catalog.shi-works.com/' + id + '/collection.json'
type Asset = { href: string; type: string; 'file:size': number }
type Collection = {
  id: string
  type: string
  assets: Record<string, Asset>
  'table:row_count': number
  extent: { spatial: { bbox: Bounds[] } }
}

function asset(doc: Collection, type: string, suffix: string) {
  const file = Object.values(doc.assets).find((a) => a.type === type)
  const url = new URL('./jp-mlit-road-structures.' + suffix, collectionURL).href
  if (
    !file ||
    new URL(file.href, collectionURL).href !== url ||
    !Number.isSafeInteger(file['file:size']) ||
    file['file:size'] <= 0
  )
    throw new Error('Unexpected catalog asset')
  return { url, size: file['file:size'] }
}

export function catalogFiles(doc: Collection) {
  if (doc.id !== id || doc.type !== 'Collection') throw new Error('Unexpected collection')
  const parquet = asset(doc, 'application/vnd.apache.parquet', 'parquet')
  const tiles = asset(doc, 'application/vnd.pmtiles', 'pmtiles')
  return { parquet, tiles }
}

const network = { credentials: 'omit', referrerPolicy: 'no-referrer' } as const

// All reads use bounded ranges. Keep compressed bytes for repeat searches, never failed responses.
export class Ranges implements AsyncBuffer {
  readonly byteLength: number
  private url: string
  private version?: string
  private cache = new Map<string, Promise<ArrayBuffer>>()

  constructor(file: { url: string; size: number }) {
    this.url = file.url
    this.byteLength = file.size
  }

  slice(start: number, end = this.byteLength) {
    if (start < 0 || end <= start || end > this.byteLength) throw new RangeError('Invalid range')
    const key = start + '-' + (end - 1)
    let pending = this.cache.get(key)
    if (!pending) {
      pending = this.read(key, end - start).catch((e) => {
        this.cache.delete(key)
        throw e
      })
      this.cache.set(key, pending)
    }
    return pending
  }

  private async read(range: string, length: number) {
    const response = await fetch(this.url, {
      ...network,
      headers: { Range: 'bytes=' + range },
      signal: AbortSignal.timeout(30_000),
    })
    const tag = response.headers.get('etag')
    if (
      response.status !== 206 ||
      response.headers.get('content-range') !== 'bytes ' + range + '/' + this.byteLength ||
      (this.version && tag !== this.version)
    ) {
      await response.body?.cancel()
      throw new Error('Inconsistent GeoParquet response')
    }
    if (tag) this.version = tag
    const bytes = await response.arrayBuffer()
    if (bytes.byteLength !== length) throw new Error('Truncated GeoParquet range')
    return bytes
  }
}

export type Part = { start: number; end: number; bounds: Bounds; missing: number }

export function parts(metadata: FileMetaData) {
  let end = 0
  return metadata.row_groups.map((group): Part => {
    const stats = (key: string) =>
      group.columns.find((c) => c.meta_data?.path_in_schema.join('.') === key)?.meta_data?.statistics
    const x = stats('bbox.xmin')
    const y = stats('bbox.ymin')
    const bounds: Bounds = [Number(x?.min), Number(y?.min), Number(x?.max), Number(y?.max)]
    const start = end
    end += Number(group.num_rows)
    const missing = Number(stats('geometry')?.null_count)
    if (
      !bounds.every(Number.isFinite) ||
      !Number.isSafeInteger(missing) ||
      Number(stats('row_id')?.min) !== start + 1 ||
      Number(stats('row_id')?.max) !== end
    )
      throw new Error('Unexpected row group')
    return { start, end, bounds, missing }
  })
}

type Fields = {
  row_id: bigint
  dataset: string
  rating: number | null
  geometry: Uint8Array | null
  name: string | null
  kana: string | null
  route: string | null
  manager: string | null
  pref_name: string | null
  municipality: string | null
  built_year: number | null
  inspection_year: number | null
}
type Column = keyof Fields
export type Columns<K extends Column> = { [P in K]: Fields[P][] }

export class Source {
  readonly config: Catalog
  readonly groups: Part[]
  private file: AsyncBuffer
  private metadata: FileMetaData

  constructor(doc: Collection, file: AsyncBuffer, metadata: FileMetaData) {
    const { tiles } = catalogFiles(doc)
    const records = Number(metadata.num_rows)
    const groups = parts(metadata)
    const field = (key: string) => metadata.key_value_metadata?.find((k) => k.key === key)?.value
    const date = field('snapshot')
    const bounds = doc.extent.spatial.bbox[0]
    if (
      !date ||
      !Number.isFinite(Date.parse(date)) ||
      bounds?.length !== 4 ||
      !bounds.every(Number.isFinite) ||
      records !== doc['table:row_count'] ||
      records !== groups.at(-1)?.end ||
      records < 1
    )
      throw new Error('Road catalog and GeoParquet disagree')
    this.file = file
    this.metadata = metadata
    this.groups = groups
    this.config = {
      ready: true,
      localMap: false,
      records,
      bounds,
      generated: date,
      kinds: ids,
      located: records - groups.reduce((sum, group) => sum + group.missing, 0),
      source: field('source') ?? '出典　全国道路施設点検データベースを加工',
      notice: field('notice') ?? '',
      channels: ['shi-works カタログ（Cloudflare R2）'],
      collection: collectionURL,
      tiles: tiles.url,
    }
  }

  static async open() {
    const response = await fetch(collectionURL, { ...network, signal: AbortSignal.timeout(20_000) })
    if (!response.ok) throw new Error('Road catalog unavailable')
    const doc: Collection = await response.json()
    const file = new Ranges(catalogFiles(doc).parquet)
    const metadata = await parquetMetadataAsync(file, { initialFetchSize: 32768, geoparquet: false })
    return new Source(doc, file, metadata)
  }

  async read<K extends Column>(part: Part, columns: K[]): Promise<Columns<K>> {
    const rows = part.end - part.start
    const result = Object.fromEntries(columns.map((key) => [key, new Array(rows)])) as Columns<K>
    let cells = 0
    await parquetRead({
      file: this.file,
      metadata: this.metadata,
      columns,
      rowStart: part.start,
      rowEnd: part.end,
      geoparquet: false,
      utf8: columns[0] !== 'geometry',
      compressors: { ZSTD: (data, size) => decompress(data, new Uint8Array(size)) },
      onChunk({ columnName, columnData, rowStart }) {
        // A single column can be returned as multiple independently decoded pages.
        const out = result[columnName as K]
        const offset = rowStart - part.start
        for (let i = 0; i < columnData.length; i++) out[offset + i] = columnData[i]
        cells += columnData.length
      },
    })
    if (cells !== rows * columns.length) throw new Error('Incomplete row group')
    return result
  }
}
