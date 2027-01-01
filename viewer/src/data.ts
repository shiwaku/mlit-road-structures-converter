export type LngLat = [number, number]
export type Bounds = [number, number, number, number]
export type Catalog = {
  ready: boolean
  localMap: boolean
  tiles: string
  collection?: string
  generated: string
  records: number
  located: number
  kinds: string[]
  bounds: Bounds
  source: string
  notice: string
  channels: string[]
}

export const kinds = [
  ['bridge', '橋梁', '架設年度'],
  ['tunnel', 'トンネル', '建設年度'],
  ['culvert', '大型カルバート', '完成年度'],
  ['shed', 'シェッド', '完成年度'],
  ['pedestrian_deck', '横断歩道橋', '架設年度'],
  ['overhead_signage', '門型標識', '設置年度'],
  ['earthwork', '特定道路土工構造物', '完成年度'],
] as const
export const grades = [
  { mark: '–', label: '判定不明', color: '#8996ab' },
  { mark: 'Ⅰ', label: '健全', color: '#0aac85' },
  { mark: 'Ⅱ', label: '予防保全段階', color: '#3985ef' },
  { mark: 'Ⅲ', label: '早期措置段階', color: '#f8961e' },
  { mark: 'Ⅳ', label: '緊急措置段階', color: '#ea4562' },
] as const
export const gradeOrder = [1, 2, 3, 4, 0]
export const kindOrder = kinds.map((_, i) => i)
export const ids = kinds.map(([key]) => 'rsdb_' + key)
export const prefs =
  '北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県'.split(
    ' ',
  )
export const fmt = (v: number) => v.toLocaleString('ja-JP')
export type Facility = {
  uid: number
  tiled?: boolean
  lon: number
  lat: number
  dataset: string
  name?: string | null
  route?: string | null
  manager?: string | null
  municipality?: string | null
  pref_code?: string | null
  pref_name?: string | null
  inspection_year?: number | null
  built_year?: number | null
  rating?: number | null
}
export function address(item: Facility): string {
  const pref = item.pref_name || prefs[Number(item.pref_code) - 1] || ''
  const city = item.municipality || ''
  return (city.startsWith(pref) ? city : pref + city) || '所在地不明'
}
export const grade = (v: Facility) => grades[v.rating ?? 0] ?? grades[0]
export const title = (v: Facility) => v.name || kinds[ids.indexOf(v.dataset)]?.[1] + '（名称不明）'
export type Region = { label: string; n: number; bounds: Bounds }
export type Results = { regions: Region[]; items: Facility[]; count: number }
export type Filters = { kinds: number; grades: number }
export const all = { kinds: (1 << kinds.length) - 1, grades: (1 << grades.length) - 1 }
export const active = (mask: number, index: number) => (mask & (1 << index)) !== 0
export const selected = (values: number[], mask: number) => values.filter((index) => active(mask, index))
export function included(item: Facility, filters: Filters): boolean {
  return active(filters.kinds, ids.indexOf(item.dataset)) && active(filters.grades, item.rating || 0)
}
export function contains([west, south, east, north]: Bounds, [lon, lat]: LngLat): boolean {
  return west <= lon && lon <= east && south <= lat && lat <= north
}

export async function request<T>(url: string, signal?: AbortSignal): Promise<T> {
  const r = await fetch(url, { signal })
  if (!r.ok) throw new Error('HTTP ' + r.status)
  return r.json()
}
