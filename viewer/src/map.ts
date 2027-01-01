import maplibregl, {
  type ExpressionSpecification as Expr,
  type MapGeoJSONFeature,
  type MapMouseEvent,
} from 'maplibre-gl'
import { Protocol } from 'pmtiles'
import { afterDark, baseStyle, type Base } from './basemap.ts'
import {
  all,
  grade,
  grades,
  ids,
  included,
  kindOrder,
  gradeOrder,
  selected,
  title,
  type Bounds,
  type Catalog,
  type Facility,
  type Filters,
  type LngLat,
} from './data.ts'
import { DETAIL_ZOOM, type Group } from './spatial.ts'

const markerSize: Expr = ['interpolate', ['linear'], ['zoom'], 11, 3.4, 13, 5, 15, 7, 18, 8]
const markerColor: Expr = [
  'match',
  ['get', 'rating'],
  1,
  grades[1].color,
  2,
  grades[2].color,
  3,
  grades[3].color,
  4,
  grades[4].color,
  grades[0].color,
]
const ease = () => (window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 460)
const pin = (feature: MapGeoJSONFeature): LngLat =>
  feature.geometry.type === 'Point' ? (feature.geometry.coordinates as LngLat) : [0, 0]

export function setUpProtocol() {
  const protocol = new Protocol()
  maplibregl.addProtocol('pmtiles', protocol.tile)
}

type Callbacks = {
  refresh: () => void
  select: (items: Facility[]) => void
  clear: () => void
  error: (target: string) => void
}

export class Atlas {
  readonly map: maplibregl.Map
  ready = false
  private filters: Filters = { ...all }
  private highlight?: maplibregl.Marker
  private here?: maplibregl.Marker
  private tooltip = new maplibregl.Popup({
    closeButton: false,
    closeOnClick: false,
    offset: 12,
    className: 'hint',
  })
  private hovered: number | undefined
  private base: Base = 'standard'

  constructor(
    private info: Catalog,
    center: LngLat,
    zoom: number,
    private calls: Callbacks,
  ) {
    const map = (this.map = new maplibregl.Map({
      container: 'map',
      style: baseStyle(info.localMap),
      center,
      zoom,
      attributionControl: false,
      hash: 'map',
      renderWorldCopies: false,
      minZoom: 2.25,
      maxZoom: 19,
      dragRotate: false,
      pitchWithRotate: false,
      maxPitch: 0,
      touchPitch: false,
      keyboard: true,
      fadeDuration: 100,
      locale: {
        'Map.Title': '道路施設の地図',
        'Map.ScrollZoomBlocker.CtrlMessage': 'Ctrl キーを押しながらスクロールしてズーム',
      },
    }))
    map.touchZoomRotate.disableRotation()
    map.keyboard.disableRotation()
    map.addControl(new maplibregl.ScaleControl({ unit: 'metric', maxWidth: 90 }), 'bottom-left')
    map.on('error', (event) => {
      const e = event as { sourceId?: string; error: Error }
      console.warn(e.error.message)
      this.calls.error(e.sourceId || 'map')
    })
    map.once('style.load', () => {
      this.addData()
      this.ready = true
      this.theme(document.documentElement.classList.contains('dark'))
      this.apply(this.filters)
      if (this.base !== 'standard') this.basemap(this.base)
      this.calls.refresh()
    })
    map.on('moveend', this.calls.refresh)
    map.on('movestart', () => this.hideTip())
    map.on('click', (e) => this.pick(e))
    map.on('mousemove', (e) => this.hover(e))
    map.getCanvas().addEventListener('mouseleave', () => this.hideTip())
    new ResizeObserver(() => map.resize()).observe(map.getContainer())
  }

  private addData() {
    const m = this.map
    if (this.info.live) {
      m.addSource('rsdb', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } })
    } else
      m.addSource('rsdb', {
        type: 'vector',
        bounds: this.info.bounds,
        minzoom: 9,
        url: 'pmtiles://' + new URL('/api/roads.pmtiles', location.href).href,
      })
    m.addSource('bins', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } })
    m.addLayer({
      id: 'bubbles',
      source: 'bins',
      type: 'circle',
      maxzoom: DETAIL_ZOOM,
      paint: {
        'circle-color': '#1f60df',
        'circle-opacity': 0.93,
        'circle-stroke-width': 2,
        'circle-stroke-color': '#ffffff',
        'circle-radius': ['get', 'r'],
      },
    })
    m.addLayer({
      id: 'totals',
      type: 'symbol',
      source: 'bins',
      maxzoom: DETAIL_ZOOM,
      layout: {
        'text-field': ['get', 'label'],
        'text-font': ['Arial Bold', 'sans-serif'],
        'text-size': 11.5,
        'text-allow-overlap': true,
        'text-ignore-placement': true,
      },
      paint: { 'text-color': '#ffffff' },
    })
    m.addLayer({
      id: 'dots',
      type: 'circle',
      source: 'rsdb',
      ...(this.info.live ? {} : { 'source-layer': 'facilities' }),
      minzoom: DETAIL_ZOOM,
      layout: { 'circle-sort-key': ['coalesce', ['get', 'rating'], 0] },
      paint: {
        'circle-color': markerColor,
        'circle-radius': markerSize,
        'circle-stroke-color': '#fff',
        'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 9, 0.6, 12, 1.6, 15, 2.15],
      },
    })
  }

  apply(filters: Filters) {
    this.filters = { ...filters }
    if (!this.ready) return
    this.hideTip()
    this.map.setFilter('dots', [
      'all',
      ['in', ['get', 'dataset'], ['literal', selected(kindOrder, filters.kinds).map((i) => ids[i])]],
      ['in', ['coalesce', ['get', 'rating'], 0], ['literal', selected(gradeOrder, filters.grades)]],
    ])
  }

  private visible = new Map<number, Facility>()
  facilities(items: Facility[]) {
    const source = this.map.getSource<maplibregl.GeoJSONSource>('rsdb')
    this.visible = new Map(items.map((v) => [v.uid, v]))
    source?.setData({
      type: 'FeatureCollection',
      features: items.map((v) => ({
        type: 'Feature',
        id: v.uid,
        properties: { dataset: v.dataset, rating: v.rating ?? 0 },
        geometry: { type: 'Point', coordinates: [v.lon, v.lat] },
      })),
    })
  }
  groups(groups: Group[]) {
    const source = this.map.getSource<maplibregl.GeoJSONSource>('bins')
    source?.setData({
      type: 'FeatureCollection',
      features: groups.map((g) => ({
        type: 'Feature',
        properties: { n: g.n, r: g.radius, label: g.n.toLocaleString('ja-JP') },
        geometry: { type: 'Point', coordinates: [g.lon, g.lat] },
      })),
    })
  }

  theme(dark: boolean) {
    if (!this.ready) return
    for (const layer of baseStyle(this.info.localMap).layers) {
      if (!('paint' in layer)) continue
      for (const [key, value] of Object.entries(layer.paint ?? {})) {
        if (key.endsWith('-color'))
          this.map.setPaintProperty(layer.id, key, dark ? afterDark(value) : value)
      }
    }
    this.map.setPaintProperty('dots', 'circle-stroke-color', dark ? '#152030' : '#fff')
    this.map.setPaintProperty('bubbles', 'circle-stroke-color', dark ? '#94b9ff' : '#fff')
  }

  basemap(which: Base) {
    this.base = which
    if (!this.ready) return
    const map = this.map
    for (const layer of map.getStyle().layers) {
      if (!('source' in layer)) continue
      const key = layer.source === 'osm' ? 'standard' : layer.source
      if (key !== 'standard' && key !== 'pale' && key !== 'photo') continue
      map.setLayoutProperty(layer.id, 'visibility', key === which ? 'visible' : 'none')
    }
  }

  bounds(): Bounds {
    const b = this.map.getBounds()
    return [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()]
  }

  fit(bounds = this.info.bounds) {
    const tiny = this.map.getContainer().clientWidth < 620
    this.map.fitBounds(bounds, {
      padding: { top: 86, left: tiny ? 24 : 72, right: tiny ? 44 : 72, bottom: tiny ? 32 : 54 },
      maxZoom: 15.5,
      duration: ease(),
    })
  }

  go(center: LngLat, zoom: number) {
    this.map.easeTo({ center, zoom, duration: ease() })
  }

  focus(v?: Facility, recenter = false, keepCamera = false) {
    this.highlight?.remove()
    this.hideTip()
    if (!v) return
    const el = document.createElement('div')
    el.className = 'selected-pin'
    el.style.setProperty('--pin', grade(v).color)
    const where: LngLat = [v.lon, v.lat]
    this.highlight = new maplibregl.Marker({ element: el }).setLngLat(where).addTo(this.map)
    if (!keepCamera && (recenter || this.map.getZoom() < DETAIL_ZOOM || window.innerWidth <= 760)) {
      this.go(where, Math.max(recenter ? 15 : 12.5, this.map.getZoom()))
    }
  }

  locate(center: LngLat) {
    this.here?.remove()
    const el = document.createElement('div')
    el.className = 'here'
    this.here = new maplibregl.Marker({ element: el }).setLngLat(center).addTo(this.map)
    this.go(center, 15)
  }

  private hit(e: MapMouseEvent, radius: number) {
    if (!this.ready) return []
    const { x, y } = e.point
    const key = this.map.getZoom() < DETAIL_ZOOM ? 'bubbles' : 'dots'
    const features = this.map.queryRenderedFeatures(
      [
        [x - radius, y - radius],
        [x + radius, y + radius],
      ],
      { layers: [key] },
    )
    return features.sort(
      (a, b) => this.map.project(pin(a)).dist(e.point) - this.map.project(pin(b)).dist(e.point),
    )
  }

  private items(features: MapGeoJSONFeature[]) {
    const values = new Map<number, Facility>()
    for (const f of features) {
      if (this.info.live) {
        const item = this.visible.get(Number(f.id))
        if (item && included(item, this.filters)) values.set(item.uid, item)
        continue
      }
      const [lon, lat] = pin(f)
      const v = { ...f.properties, uid: Number(f.id), lon, lat, tiled: true } as Facility
      if (included(v, this.filters)) values.set(v.uid, v)
    }
    return Array.from(values.values())
  }

  private pick(e: MapMouseEvent) {
    this.hideTip()
    const features = this.hit(e, window.matchMedia('(pointer:coarse)').matches ? 9 : 3)
    if (features.length === 0) return this.calls.clear()
    if (this.map.getZoom() < DETAIL_ZOOM) {
      this.calls.clear()
      this.go(pin(features[0]), Math.min(DETAIL_ZOOM + 0.25, this.map.getZoom() + 2))
      return
    }
    const items = this.items(features)
    if (items.length) this.calls.select(items)
  }

  private hover(e: MapMouseEvent) {
    if (this.map.isMoving()) return
    const features = this.hit(e, 0)
    if (!features.length) return this.hideTip()
    this.map.getCanvas().style.cursor = 'pointer'
    if (this.map.getZoom() < DETAIL_ZOOM) return
    const v = this.items(features)[0]
    if (!v || this.hovered === v.uid) return
    this.hovered = v.uid
    const content = document.createElement('div')
    const mark = document.createElement('i')
    mark.style.backgroundColor = grade(v).color
    content.append(mark, title(v))
    this.tooltip.setLngLat(pin(features[0])).setDOMContent(content).addTo(this.map)
  }

  private hideTip() {
    this.hovered = undefined
    this.map.getCanvas().style.cursor = ''
    this.tooltip.remove()
  }
}
