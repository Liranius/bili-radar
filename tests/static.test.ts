import { spawnSync } from 'node:child_process'
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { expect, it } from 'vitest'

it('核对静态资源并在构建不完整时保留已打包的版本', () => {
  const root = mkdtempSync(join(tmpdir(), 'radar-static-'))
  try {
    const script = join(root, 'scripts/static.mjs')
    const dist = join(root, 'frontend/dist')
    const target = join(root, 'bili_radar/web/static')
    const run = (mode: string) => spawnSync(process.execPath, [script, mode], { encoding: 'utf8' })
    mkdirSync(join(root, 'scripts'))
    copyFileSync(new URL('../scripts/static.mjs', import.meta.url), script)
    mkdirSync(join(dist, 'assets'), { recursive: true })
    mkdirSync(join(target, 'assets'), { recursive: true })
    const old = join(target, 'assets/index-old.js')
    const manual = join(target, 'assets/manual.js')
    writeFileSync(old, 'previous')
    writeFileSync(manual, 'manual')
    writeFileSync(
      join(dist, 'index.html'),
      '<script src="/assets/index-new.js"></script><link href="/assets/index-new.css">',
    )
    writeFileSync(join(dist, 'assets/index-new.js'), 'current')
    expect(run('sync').status).toBe(1)
    expect(readFileSync(old, 'utf8')).toBe('previous')

    writeFileSync(join(dist, 'assets/index-new.css'), 'body {}')
    expect(run('sync').status).toBe(0)
    expect(existsSync(old)).toBe(false)
    expect(readFileSync(manual, 'utf8')).toBe('manual')
    expect(run('check').status).toBe(0)
    writeFileSync(join(target, 'assets/index-new.js'), 'changed')
    expect(run('check').stderr).toContain('Outdated')
  } finally {
    rmSync(root, { recursive: true, force: true })
  }
})
