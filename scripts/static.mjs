import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, unlinkSync } from 'node:fs'
import { resolve } from 'node:path'

const mode = process.argv[2]
if (!['check', 'sync'].includes(mode)) throw Error('Expected check or sync')
const dist = resolve(import.meta.dirname, '../frontend/dist')
const target = resolve(import.meta.dirname, '../bili_radar/web/static')

// Only manage the entry point and Vite's hashed output. Do not delete hand-authored files.
function assets(root) {
  const dir = resolve(root, 'assets')
  return existsSync(dir)
    ? readdirSync(dir, { withFileTypes: true })
        .filter((file) => file.isFile() && /^index-[\w-]+\.(css|js)$/.test(file.name))
        .map((file) => 'assets/' + file.name)
    : []
}
const output = assets(dist)
const index = readFileSync(resolve(dist, 'index.html'), 'utf8')
const references = new Set(
  Array.from(index.matchAll(/(?:src|href)=["']\/(assets\/[^"']+)["']/g), (match) => match[1]),
)
if (
  !output.some((file) => file.endsWith('.js')) ||
  references.size !== output.length ||
  !output.every((name) => references.has(name))
)
  throw Error('Incomplete Vite output')
const stale = assets(target).filter((file) => !output.includes(file))
if (mode === 'sync') mkdirSync(resolve(target, 'assets'), { recursive: true })
for (const file of [...output, 'index.html']) {
  const source = resolve(dist, file)
  const dest = resolve(target, file)
  if (mode === 'sync') copyFileSync(source, dest)
  if (!existsSync(dest) || !readFileSync(source).equals(readFileSync(dest))) {
    throw Error('Outdated ' + file + ' in Python package. Run pnpm static:sync.')
  }
}
if (mode === 'sync') for (const file of stale) unlinkSync(resolve(target, file))
else if (stale.length) throw Error('Stale assets: ' + stale.join(', '))
console.log('Verified Python static assets:', ...output)
