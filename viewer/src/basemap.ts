import type {
  ExpressionSpecification as Expr,
  LayerSpecification,
  StyleSpecification,
} from 'maplibre-gl'

export const mapNames = { standard: '標準地図', pale: '淡色地図', photo: '航空写真' }
export type Base = keyof typeof mapNames

const jaName: Expr = ['coalesce', ['get', 'name:ja'], ['get', 'name'], '']
const cls: Expr = ['get', 'class']
const oneOf = (...values: string[]): Expr => ['in', cls, ['literal', values]]
const label = ['Noto Sans JP', 'Yu Gothic UI', 'sans-serif']
const scale = (...stops: number[]): Expr =>
  ['interpolate', ['exponential', 1.4], ['zoom'], ...stops] as Expr

// Draw the OpenMapTiles layers locally; no external style, glyph or sprite servers.
function streets(): LayerSpecification[] {
  const result: LayerSpecification[] = []
  const levels = [
    [oneOf('path', 'service', 'track'), 13, '#fcfcfb', '#e5e8ed', scale(13, 0.45, 15, 1.25, 19, 8)],
    [
      oneOf('minor', 'unclassified', 'residential'),
      11,
      '#fff',
      '#dde2e6',
      scale(11, 0.5, 13, 1.45, 15, 3, 19, 18),
    ],
    [oneOf('tertiary', 'secondary'), 8, '#fff', '#d4dce2', scale(8, 0.3, 12, 2.3, 15, 5, 19, 22)],
    [oneOf('primary', 'trunk'), 6, '#fffaf0', '#dedbce', scale(6, 0.35, 11, 2, 14, 5, 19, 27)],
    [oneOf('motorway'), 4, '#ffe6ac', '#e9d4ac', scale(4, 0.4, 10, 1.6, 13, 3.8, 17, 11, 20, 35)],
  ] as const
  for (const casing of [true, false]) {
    levels.forEach(([filter, minzoom, road, edge, width], i) => {
      result.push({
        id: 'road-' + i + (casing ? '-edge' : ''),
        source: 'osm',
        'source-layer': 'transportation',
        type: 'line',
        minzoom,
        filter: ['all', filter, ['==', ['geometry-type'], 'LineString']],
        layout: { 'line-cap': 'round', 'line-join': 'round' },
        paint: {
          'line-color': casing ? edge : road,
          'line-width': casing ? 0.82 : width,
          'line-gap-width': casing ? width : 0,
          'line-opacity': ['case', ['==', ['get', 'brunnel'], 'tunnel'], 0.32, casing ? 0.84 : 1],
        },
      })
    })
  }
  return result
}

const night: Record<string, string> = {
  '#f1f3f5': '#1a2739',
  '#d7e7dd': '#193735',
  '#d8eeda': '#214337',
  '#e5ebe2': '#203c3a',
  '#cfe9d6': '#1c403a',
  '#f2e4e6': '#342b40',
  '#e7e9ed': '#232d3e',
  '#e8e9e7': '#222e3d',
  '#add6ee': '#0a182a',
  '#a6a9c2': '#676688',
  '#dfe3e8': '#263548',
  '#fcfcfb': '#2d3f53',
  '#e5e8ed': '#243448',
  '#fff': '#374b62',
  '#dde2e6': '#29394d',
  '#d4dce2': '#2c3b51',
  '#fffaf0': '#53637a',
  '#dedbce': '#334154',
  '#ffe6ac': '#97745a',
  '#e9d4ac': '#443d3d',
  '#b8bdc7': '#516079',
  '#fdfdff': '#26354b',
  '#397eaa': '#7eabd0',
  '#d6effa': '#0a182a',
  '#77828e': '#9aaabe',
  '#737e8e': '#9dafc2',
  '#48876d': '#8cba9f',
  '#f0fbf4': '#16332f',
  '#516581': '#a4bdde',
  '#364357': '#e3ecfc',
  '#ffffff': '#162538',
}
export function afterDark(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(afterDark)
  return typeof value === 'string' ? (night[value] ?? value) : value
}

export function baseStyle(local: boolean): StyleSpecification {
  const osm =
    import.meta.env.MODE !== 'pages' && local
      ? { url: 'pmtiles://' + new URL('/api/base.pmtiles', location.href).href }
      : { tiles: ['https://tiles.shi-works.com/osm/openmaptiles-japan/{z}/{x}/{y}.pbf'], maxzoom: 14 }
  const text = { 'text-field': jaName, 'text-font': label }
  const ink = { 'text-color': '#525f6e', 'text-halo-color': '#ffffff', 'text-halo-width': 1.7 }
  return {
    version: 8,
    sources: {
      osm: { type: 'vector', ...osm },
      pale: {
        type: 'raster',
        tileSize: 256,
        minzoom: 2,
        maxzoom: 18,
        tiles: ['https://cyberjapandata.gsi.go.jp/xyz/pale/{z}/{x}/{y}.png'],
      },
      photo: {
        type: 'raster',
        tileSize: 256,
        minzoom: 2,
        maxzoom: 18,
        tiles: ['https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{z}/{x}/{y}.jpg'],
      },
    },
    layers: [
      { id: 'land', type: 'background', paint: { 'background-color': '#f1f3f5' } },
      {
        id: 'vegetation',
        source: 'osm',
        'source-layer': 'landcover',
        type: 'fill',
        paint: { 'fill-color': ['match', cls, 'wood', '#d7e7dd', 'grass', '#d8eeda', '#e5ebe2'] },
      },
      {
        id: 'green',
        source: 'osm',
        'source-layer': 'landuse',
        type: 'fill',
        filter: oneOf(
          'park',
          'pitch',
          'cemetery',
          'stadium',
          'garden',
          'recreation_ground',
          'forest',
          'playground',
        ),
        paint: { 'fill-color': '#cfe9d6' },
      },
      {
        id: 'grounds',
        source: 'osm',
        'source-layer': 'landuse',
        type: 'fill',
        filter: oneOf('industrial', 'railway', 'hospital', 'school', 'university', 'college'),
        paint: { 'fill-color': ['match', cls, 'hospital', '#f2e4e6', 'railway', '#e7e9ed', '#e8e9e7'] },
      },
      {
        id: 'water',
        source: 'osm',
        'source-layer': 'water',
        type: 'fill',
        paint: { 'fill-color': '#add6ee', 'fill-antialias': true },
      },
      {
        id: 'streams',
        source: 'osm',
        'source-layer': 'waterway',
        type: 'line',
        paint: { 'line-color': '#add6ee', 'line-width': scale(7, 0.3, 11, 1.6, 15, 4, 18, 9) },
      },
      {
        id: 'boundaries',
        type: 'line',
        source: 'osm',
        'source-layer': 'boundary',
        filter: ['all', ['>=', ['get', 'admin_level'], 3], ['!=', ['get', 'maritime'], 1]],
        paint: {
          'line-color': '#a6a9c2',
          'line-width': 1.35,
          'line-dasharray': [3, 2],
          'line-opacity': 0.64,
        },
      },
      {
        id: 'buildings',
        source: 'osm',
        'source-layer': 'building',
        type: 'fill',
        minzoom: 13,
        paint: {
          'fill-color': '#dfe3e8',
          'fill-opacity': scale(13, 0.35, 16, 0.85),
          'fill-outline-color': '#d4dce2',
        },
      },
      ...streets(),
      {
        id: 'rail',
        type: 'line',
        source: 'osm',
        'source-layer': 'transportation',
        filter: oneOf('rail', 'transit'),
        minzoom: 10,
        paint: {
          'line-color': '#b8bdc7',
          'line-width': scale(10, 0.6, 13, 1.8, 16, 3.4),
          'line-opacity': ['case', ['==', ['get', 'brunnel'], 'tunnel'], 0.2, 0.92],
        },
      },
      {
        id: 'rail-dash',
        type: 'line',
        source: 'osm',
        'source-layer': 'transportation',
        filter: oneOf('rail', 'transit'),
        minzoom: 12,
        paint: {
          'line-color': '#fdfdff',
          'line-width': scale(10, 0.18, 13, 0.9, 16, 1.6),
          'line-dasharray': [5, 4],
        },
      },
      {
        id: 'river-names',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'waterway',
        minzoom: 11,
        filter: oneOf('river', 'canal'),
        layout: {
          ...text,
          'symbol-placement': 'line',
          'symbol-spacing': 450,
          'text-size': 12,
          'text-letter-spacing': 0.22,
        },
        paint: { ...ink, 'text-color': '#397eaa', 'text-halo-color': '#d6effa', 'text-halo-width': 1.2 },
      },
      {
        id: 'road-names',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'transportation_name',
        minzoom: 12,
        filter: oneOf('trunk', 'primary', 'secondary', 'tertiary', 'motorway'),
        layout: {
          ...text,
          'symbol-placement': 'line',
          'text-size': scale(12, 10, 16, 13),
          'text-max-angle': 24,
          'symbol-spacing': 390,
        },
        paint: { ...ink, 'text-color': '#77828e', 'text-halo-width': 1.3 },
      },
      {
        id: 'districts',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'place',
        minzoom: 13,
        filter: oneOf('quarter', 'neighbourhood', 'suburb'),
        layout: {
          ...text,
          'text-size': scale(12, 11, 16, 14),
          'text-padding': 19,
          'text-letter-spacing': 0.08,
        },
        paint: { ...ink, 'text-color': '#737e8e' },
      },
      {
        id: 'parks',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'poi',
        minzoom: 13,
        filter: oneOf('park', 'attraction', 'garden', 'stadium'),
        layout: { ...text, 'text-size': 11, 'text-padding': 16, 'text-max-width': 7 },
        paint: { ...ink, 'text-color': '#48876d', 'text-halo-color': '#f0fbf4' },
      },
      {
        id: 'stations',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'poi',
        minzoom: 11,
        filter: ['all', oneOf('railway'), ['!=', ['get', 'subclass'], 'subway_entrance']],
        layout: {
          ...text,
          'text-size': scale(11, 10, 14, 13, 17, 15),
          'text-padding': 12,
          'text-max-width': 10,
        },
        paint: { ...ink, 'text-color': '#516581' },
      },
      {
        id: 'cities',
        type: 'symbol',
        source: 'osm',
        'source-layer': 'place',
        filter: oneOf('town', 'city', 'village', 'state'),
        layout: {
          ...text,
          'text-size': scale(4, 11, 8, 14, 12, 17, 16, 21),
          'text-letter-spacing': 0.09,
          'text-padding': 15,
          'symbol-sort-key': ['coalesce', ['get', 'rank'], 100],
        },
        paint: { ...ink, 'text-color': '#364357', 'text-halo-width': 2.2 },
      },
      ...(['pale', 'photo'] as const).map((id) => ({
        id,
        type: 'raster' as const,
        source: id,
        layout: { visibility: 'none' as const },
        paint: { 'raster-fade-duration': 120 },
      })),
    ],
  }
}
