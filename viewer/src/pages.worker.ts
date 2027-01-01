import { Source } from './catalog.ts'
import type { Operation } from './pages.ts'
import { Roads } from './roads.ts'

let roads: Roads
const active = new Map<number, AbortController>()

async function run(id: number, job: Operation, signal: AbortSignal) {
  switch (job.type) {
    case 'open': {
      const source = await Source.open()
      roads = new Roads(source)
      return source.config
    }
    case 'query':
      return roads.query(job.query, signal)
    case 'list':
      return roads.list(job.rows, signal)
    case 'original':
      return roads.original(job.item)
    case 'regions':
      return roads.regions(signal)
    case 'search':
      return roads.search(job.value, signal, (done, total) => {
        if (!signal.aborted) postMessage({ id, progress: { done, total } })
      })
  }
}

self.onmessage = async ({ data }: MessageEvent<{ id: number; job?: Operation }>) => {
  const { id, job } = data
  if (!job) {
    active.get(id)?.abort()
    return
  }
  const controller = new AbortController()
  active.set(id, controller)
  try {
    const result = await run(id, job, controller.signal)
    if (!controller.signal.aborted) postMessage({ id, result })
  } catch {
    if (!controller.signal.aborted) postMessage({ id, error: true })
  } finally {
    active.delete(id)
  }
}
