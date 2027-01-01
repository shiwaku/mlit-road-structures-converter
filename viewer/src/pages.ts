import type { Catalog, Facility, Region } from './data.ts'
import type { Query, Summary } from './spatial.ts'

export type Operation =
  | { type: 'open' }
  | { type: 'query'; query: Query }
  | { type: 'list'; rows: number[] }
  | { type: 'original'; item: Facility }
  | { type: 'regions' }
  | { type: 'search'; value: string }

type Progress = (done: number, total: number) => void
type Pending = {
  finish: (data: unknown, error?: Error) => void
  progress?: Progress
}

// A single worker shares GeoParquet byte ranges across the map, list and search.
// Superseded UI requests stop producing updates without interrupting shared reads.
export class PublicMap {
  private worker = new Worker(new URL('./pages.worker.ts', import.meta.url), { type: 'module' })
  private pending = new Map<number, Pending>()
  private serial = 0
  private places?: Region[]
  private failed = false

  constructor() {
    this.worker.onmessage = ({ data }) => {
      const task = this.pending.get(data.id)
      if (!task) return
      if (data.progress) task.progress?.(data.progress.done, data.progress.total)
      else task.finish(data.result, data.error ? new Error('Catalog request failed') : undefined)
    }
    this.worker.onerror = () => {
      this.failed = true
      for (const task of this.pending.values()) task.finish(null, new Error('Catalog worker failed'))
    }
  }

  private call<T>(job: Operation, signal?: AbortSignal, progress?: Progress) {
    return new Promise<T>((resolve, reject) => {
      signal?.throwIfAborted()
      if (this.failed) throw new Error('Worker unavailable')
      const id = ++this.serial
      const abort = () => {
        this.pending.delete(id)
        this.worker.postMessage({ id })
        reject(signal?.reason)
      }
      this.pending.set(id, {
        progress,
        finish: (value, error) => {
          signal?.removeEventListener('abort', abort)
          this.pending.delete(id)
          if (error) reject(error)
          else resolve(value as T)
        },
      })
      signal?.addEventListener('abort', abort, { once: true })
      this.worker.postMessage({ id, job })
    })
  }

  open() {
    return this.call<Catalog>({ type: 'open' })
  }
  query(query: Query, signal: AbortSignal) {
    return this.call<Summary>({ type: 'query', query }, signal)
  }
  list(rows: number[], signal: AbortSignal) {
    return this.call<Facility[]>({ type: 'list', rows }, signal)
  }
  original(item: Facility, signal: AbortSignal) {
    return this.call<Facility>({ type: 'original', item }, signal)
  }
  async regions(value: string, signal: AbortSignal) {
    this.places ??= await this.call<Region[]>({ type: 'regions' }, signal)
    const terms = value.normalize('NFKC').trim().split(/\s+/)
    const exact = terms.join('')
    return this.places
      .filter((r) => terms.every((t) => r.label.includes(t)))
      .sort((a, b) => Number(b.label === exact) - Number(a.label === exact) || b.n - a.n)
      .slice(0, 4)
  }
  search(value: string, signal: AbortSignal, progress: Progress) {
    return this.call<{ count: number; items: Facility[] }>({ type: 'search', value }, signal, progress)
  }
}
