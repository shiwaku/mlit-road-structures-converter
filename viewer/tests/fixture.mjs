import { execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export function fixture() {
  const env = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python'
  const python = fileURLToPath(new URL('../../.venv/' + env, import.meta.url))
  const script = fileURLToPath(new URL('./catalog_fixture.py', import.meta.url))
  const data = JSON.parse(execFileSync(existsSync(python) ? python : 'python', [script]))
  return {
    doc: data.doc,
    parquet: Buffer.from(data.parquet, 'base64'),
    pmtiles: Buffer.from(data.pmtiles, 'base64'),
  }
}
