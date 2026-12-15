import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

// pnpm 的工作区 SBOM 已合并所有 importer。用生产清单区分用途，保留完整清单里的依赖边。
function readGraph(file) {
  const bom = JSON.parse(readFileSync(file, 'utf8'))
  const root = bom.metadata.component['bom-ref']
  const packages = new Set(bom.components.map((item) => item.purl))
  assert(
    packages.size > 0 && packages.size === bom.components.length,
    'Empty or duplicate packages',
  )
  const edges = new Map(bom.dependencies.map(({ ref, dependsOn }) => [ref, dependsOn]))
  assert(
    edges.size === bom.dependencies.length && edges.size === packages.size + 1,
    'Incomplete or duplicate dependency entries',
  )
  assert(edges.get(root)?.length, 'Missing workspace dependencies')
  for (const item of bom.components) {
    assert(item.purl.startsWith('pkg:npm/') && item['bom-ref'] === item.purl, 'Invalid npm PURL')
    assert(edges.has(item.purl), `Missing dependency entry for ${item.purl}`)
  }
  for (const children of edges.values()) {
    for (const child of children) assert(packages.has(child), `Unknown dependency ${child}`)
  }
  return { packages, direct: new Set(edges.get(root)), edges }
}

const [allFile, prodFile] = process.argv.slice(2)
const all = readGraph(allFile)
const production = readGraph(prodFile)
assert(production.packages.isSubsetOf(all.packages), 'Missing production packages')
assert(production.direct.isSubsetOf(all.direct), 'Missing direct production dependencies')
const resolved = {}
for (const purl of all.packages) {
  resolved[purl] = {
    package_url: purl,
    relationship: all.direct.has(purl) ? 'direct' : 'indirect',
    scope: production.packages.has(purl) ? 'runtime' : 'development',
    dependencies: all.edges.get(purl),
  }
}

const { GITHUB_SHA: sha, GITHUB_REF: ref, GITHUB_RUN_ID: id } = process.env
assert(sha && ref && id, 'Missing GitHub Actions context')
const name = 'pnpm-lock.yaml'
const snapshot = {
  version: 0,
  job: { id, correlator: 'bili-radar-pnpm-workspace' },
  sha,
  ref,
  detector: { name: 'pnpm-sbom', version: '1.0.0', url: 'https://pnpm.io/cli/sbom' },
  scanned: new Date().toISOString(),
  manifests: { [name]: { name, file: { source_location: name }, resolved } },
}
console.error(
  `pnpm: ${all.packages.size} packages, ${all.direct.size} direct, ${production.packages.size} runtime`,
)
process.stdout.write(JSON.stringify(snapshot))
