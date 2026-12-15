import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { createInterface } from 'node:readline'

import { test as baseTest, expect } from '@playwright/test'

type Suite = 'empty' | 'sample' | 'audio' | 'p2' | 'archive' | 'reviews'
interface Server {
  base: string
}

export const test = baseTest.extend<{ suite: Suite; server: Server }>({
  suite: ['empty', { option: true }],
  server: async ({ suite }, use) => {
    const child = spawn(process.env.PYTHON || 'python', ['-u', 'tests/browser_server.py', suite], {
      cwd: resolve(import.meta.dirname, '../..'),
      stdio: ['pipe', 'pipe', 'inherit'],
      env: { ...process.env, PYTHONUTF8: '1' },
    })
    const closed = once(child, 'close')
    const lines = createInterface({ input: child.stdout })
    const timer = setTimeout(() => child.kill(), 30000)
    try {
      const result = await Promise.race([
        once(lines, 'line'),
        closed.then(() => {
          throw new Error('FastAPI failed to start')
        }),
      ])
      clearTimeout(timer)
      const server = JSON.parse(String(result[0])) as Server
      const response = await fetch(server.base)
      if (!response.ok) throw new Error('Production assets missing')
      await response.text()
      await use(server)
    } finally {
      clearTimeout(timer)
      lines.close()
      child.stdin.end()
      const stop = setTimeout(() => child.kill(), 12000)
      try {
        const [code] = await closed
        expect(code, 'FastAPI exit code').toBe(0)
      } finally {
        clearTimeout(stop)
      }
    }
  },
  page: async ({ page, server, suite }, use) => {
    const errors: string[] = []
    page.context().on('page', (p) => p.on('pageerror', (err) => errors.push(err.message)))
    page.on('pageerror', (err) => errors.push(err.message))
    page.context().on('console', (msg) => {
      if (msg.type() !== 'error') return
      if (
        suite === 'reviews' &&
        msg.location().url.startsWith(server.base + '/api/runs/') &&
        msg.location().url.includes('/reviews/transcript/') &&
        msg.text().includes('409 (Conflict)')
      )
        return
      errors.push(msg.text())
    })
    await use(page)
    await page.context().close()
    expect(errors, 'browser errors').toEqual([])
  },
})
export { expect }
export const token = 'browser-test'

let archive: Record<string, unknown> | undefined
export function archiveField(key: string): string {
  const file = resolve(import.meta.dirname, '../../data/private-acceptance/fixtures.json')
  archive ??= JSON.parse(readFileSync(file, 'utf8')) as Record<string, unknown>
  const value = archive[key]
  if (typeof value !== 'string' || !value) throw Error('Missing private fixture field ' + key)
  return value
}
