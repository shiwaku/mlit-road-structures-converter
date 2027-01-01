// All icons share the same 24 px grid and stroke; facility pictograms follow the data keys.
const paths = {
  search: '<circle cx="10.5" cy="10.5" r="6.9"/><path d="m15.6 15.6 5 5"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  panel: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M9 4v16m7-10-2 2 2 2"/>',
  back: '<path d="M20 12H4m7-7-7 7 7 7"/>',
  left: '<path d="m14 6-6 6 6 6"/>',
  right: '<path d="m10 6 6 6-6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  check: '<path d="m4.5 12.3 4.9 4.8 10.1-10.2"/>',
  reset: '<path d="M3 10a9 9 0 1 1 1.6 7.4M3 4.5V10h5.5"/>',
  moon: '<path d="M20.7 14.1A9.1 9.1 0 0 1 9.9 3.3a9.1 9.1 0 1 0 10.8 10.8Z"/>',
  filter:
    '<path d="M3 7h3m4 0h11M3 17h11m4 0h3"/><circle cx="8" cy="7" r="2.2"/><circle cx="16" cy="17" r="2.2"/>',
  list: '<path d="M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1"/>',
  layers: '<path d="m12 3 9.5 5-9.5 5-9.5-5L12 3Zm-9.5 9 9.5 5 9.5-5m-19 4 9.5 5 9.5-5"/>',
  info: '<circle cx="12" cy="12" r="9.2"/><path d="M11 11.2h1v5m-1 0h2M12 7.7v.1"/>',
  expand:
    '<path d="M3.5 9V5a1.5 1.5 0 0 1 1.5-1.5h4m6 0h4A1.5 1.5 0 0 1 20.5 5v4m0 6v4a1.5 1.5 0 0 1-1.5 1.5h-4m-6 0H5A1.5 1.5 0 0 1 3.5 19v-4"/>',
  plus: '<path d="M5 12h14M12 5v14"/>',
  minus: '<path d="M5 12h14"/>',
  locate:
    '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2" fill="currentColor"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>',
  pin: '<path d="M20 10c0 5-8 12-8 12S4 15 4 10a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="2.7"/>',
  link: '<path d="m9 15 6-6m-5 0 3.2-3.2a4.3 4.3 0 0 1 6 6L16 15m-2 0-3.2 3.2a4.3 4.3 0 0 1-6-6L8 9"/>',
  copy: '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M15 5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2"/>',
  bridge: '<path d="M2 15h20M6 5v15M18 5v15M2 11l4-4q6 10 12 0l4 4M12 12v3M9 11v4m6-4v4"/>',
  tunnel: '<path d="M2 19v-5a10 10 0 0 1 20 0v5h-4v-5a6 6 0 0 0-12 0v5H2Zm10-7v2m0 3v2"/>',
  culvert: '<path d="M2 5h20M3 19V9h18v10H3Zm4 0v-7h10v7M12 12v7"/>',
  shed: '<path d="m2 10 5-6 15 3v2H5l-3 3m1 7h18M6 9v10m4-10v10m10-10v10"/>',
  pedestrian_deck: '<path d="M2 19h3v-3h3v-3h8v3h3v3h3M3 13l5-6h8l5 6M8 7v6m8-6v6M12 7v6"/>',
  overhead_signage:
    '<path d="M3 20V6h18v14M3 10h4m10 0h4"/><rect x="7" y="4" width="10" height="9" rx="1.5"/><path d="M10 8h4m-2 2 2-2-2-2"/>',
  earthwork: '<path d="M2 19h20M2 15h6l3-5h4l4-6h3M7 15l-2 4m8-9-5 9m11-9-5 9m6-4-2 4"/>',
  map: '<path d="m3 5 6-2 6 3 6-2v15l-6 2-6-3-6 2V5Zm6-2v15m6-12v15"/>',
}
export type Icon = keyof typeof paths

export function icon(name: Icon, size = 20) {
  return `<svg aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round">${paths[name]}</svg>`
}
