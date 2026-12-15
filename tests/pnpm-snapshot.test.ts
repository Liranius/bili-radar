import { spawnSync } from 'node:child_process'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import { expect, it } from 'vitest'

const app = 'pkg:npm/example@0.0.0'
const vue = 'pkg:npm/vue@3.5.47'
const core = 'pkg:npm/%40vue/runtime-core@3.5.47'
const vite = 'pkg:npm/vite@6.4.6'

function bom(edges: Record<string, string[]>) {
  return {
    metadata: { component: { 'bom-ref': app } },
    components: Object.keys(edges)
      .filter((ref) => ref !== app)
      .map((purl) => ({ purl, 'bom-ref': purl })),
    dependencies: Object.entries(edges).map(([ref, dependsOn]) => ({ ref, dependsOn })),
  }
}

const prod = bom({ [app]: [vue], [vue]: [core], [core]: [] })
const all = bom({ [app]: [vue, vite], [vue]: [core], [core]: [], [vite]: [core] })

function snapshot(full: ReturnType<typeof bom>, runtime: ReturnType<typeof bom>) {
  const dir = mkdtempSync(join(tmpdir(), 'radar-sbom-'))
  try {
    const files = [join(dir, 'all.json'), join(dir, 'prod.json')]
    writeFileSync(files[0], JSON.stringify(full))
    writeFileSync(files[1], JSON.stringify(runtime))
    return spawnSync(process.execPath, ['scripts/pnpm-snapshot.mjs', ...files], {
      encoding: 'utf8',
      env: {
        ...process.env,
        GITHUB_SHA: 'a'.repeat(40),
        GITHUB_REF: 'refs/heads/main',
        GITHUB_RUN_ID: '123',
      },
    })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
}

it('保留工作区直接依赖、传递关系和生产与开发共用包的运行时范围', () => {
  const result = snapshot(all, prod)
  expect(result.status).toBe(0)
  expect(JSON.parse(result.stdout)).toMatchObject({
    sha: 'a'.repeat(40),
    ref: 'refs/heads/main',
    job: { id: '123' },
    manifests: {
      'pnpm-lock.yaml': {
        file: { source_location: 'pnpm-lock.yaml' },
        resolved: {
          [vue]: {
            package_url: vue,
            scope: 'runtime',
            relationship: 'direct',
            dependencies: [core],
          },
          [core]: {
            package_url: core,
            scope: 'runtime',
            relationship: 'indirect',
            dependencies: [],
          },
          [vite]: {
            package_url: vite,
            scope: 'development',
            relationship: 'direct',
            dependencies: [core],
          },
        },
      },
    },
  })
})

it('拒绝清单外的引用和缺失的生产依赖，失败时不输出快照', () => {
  for (const partial of [
    bom({ [app]: [vue], [vue]: [core] }),
    bom({ [app]: [vite], [vite]: [] }),
  ]) {
    const result = snapshot(partial, prod)
    expect(result.status).toBe(1)
    expect(result.stdout).toBe('')
    expect(result.stderr).toMatch(/Unknown dependency|Missing production packages/)
  }
})
