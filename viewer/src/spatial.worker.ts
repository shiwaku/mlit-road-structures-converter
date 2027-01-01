import { PointIndex, type Query } from './spatial.ts'

let index: Promise<PointIndex> | undefined
let latest = 0

async function load(size: number) {
  const result = await fetch('/api/points')
  if (!result.ok) throw new Error('位置情報を取得できません。')
  return new PointIndex(await result.arrayBuffer(), size)
}

self.onmessage = async ({ data }: MessageEvent<{ serial: number; size: number; query: Query }>) => {
  latest = data.serial
  try {
    const points = await (index ??= load(data.size))
    if (data.serial === latest) self.postMessage({ serial: latest, result: points.query(data.query) })
  } catch {
    index = undefined
    self.postMessage({ serial: data.serial, error: true })
  }
}
