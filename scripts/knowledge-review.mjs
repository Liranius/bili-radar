import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, realpathSync, statSync } from 'node:fs'
import { isAbsolute, join, relative, resolve, sep } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import { JSON_SCHEMA, load } from 'js-yaml'

const knowledgeDirectory = 'docs/knowledge'
const snapshots = new Set(['coding_session', 'codex_session'])
const retired = new Set(['superseded', 'rejected', 'archived'])
const decisionStates = new Set(['open', 'accepted', 'superseded', 'rejected'])
const scopes = ['current', 'pending', 'history']
const normalize = (text) => text.normalize('NFKC').toLowerCase()
const scalar = (value) => (typeof value === 'string' ? value : '')

function git(root, args) {
  return execFileSync('git', args, {
    cwd: root,
    encoding: 'utf8',
    windowsHide: true,
    maxBuffer: 16 * 1024 * 1024,
    stdio: ['ignore', 'pipe', 'pipe'],
  })
}

function rootOf(cwd) {
  return realpathSync(git(cwd, ['rev-parse', '--show-toplevel']).trim())
}

function inside(root, path) {
  const difference = relative(root, path)
  return difference !== '..' && !difference.startsWith(`..${sep}`) && !isAbsolute(difference)
}

function sourcePath(value) {
  if (typeof value !== 'string') throw new Error('sources entries must be strings')
  const path = value.replaceAll('\\', '/')
  if (
    !path ||
    path !== path.trim() ||
    path.startsWith('/') ||
    /[:*?#[\]]/.test(path) ||
    path.split('/').some((part) => !part || part === '.' || part === '..')
  )
    throw new Error(`sources must contain exact repo-relative file paths: ${path.slice(0, 120)}`)
  return path
}

function readNotes(root) {
  const files = [
    ...new Set(
      git(root, [
        'ls-files',
        '-z',
        '--cached',
        '--others',
        '--exclude-standard',
        '--',
        knowledgeDirectory,
      ])
        .split('\0')
        .filter((path) => path.endsWith('.md')),
    ),
  ]
  const notes = [],
    warnings = []
  for (const path of files) {
    const full = join(root, path)
    if (!existsSync(full)) continue
    try {
      if (!inside(root, realpathSync(full))) throw new Error('note resolves outside this worktree')
      if (statSync(full).size > 256 * 1024) throw new Error('note exceeds the 256 KiB read limit')
      const text = readFileSync(full, 'utf8').replace(/^\uFEFF/, '')
      const frontmatter = /^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)/.exec(text)
      if (text.startsWith('---') && !frontmatter) throw new Error('unterminated frontmatter')
      const metadata = frontmatter
        ? load(frontmatter[1], { schema: JSON_SCHEMA, maxDepth: 20 })
        : {}
      if (!metadata || typeof metadata !== 'object' || Array.isArray(metadata))
        throw new Error('frontmatter must be a mapping')
      const type = scalar(metadata.type) || 'note'
      if (type === 'schema') continue
      let sources = []
      try {
        if (metadata.sources !== undefined && !Array.isArray(metadata.sources))
          throw new Error('sources must be an array')
        sources = [...new Set((metadata.sources ?? []).map(sourcePath))]
      } catch (error) {
        warnings.push({ path, message: error.message })
      }
      const status = scalar(metadata.status)
      notes.push({
        path,
        title: scalar(metadata.title) || path,
        type,
        status,
        permalink: scalar(metadata.permalink),
        sources,
        historical: snapshots.has(type) || retired.has(status),
        body: frontmatter ? text.slice(frontmatter[0].length) : text,
      })
    } catch (error) {
      warnings.push({ path, message: error.message })
    }
  }
  reviewLifecycle(notes, warnings)
  return { notes, warnings }
}

// The project convention uses a Basic Memory relation, not a YAML status transition.
function replacements(body) {
  const targets = new Set()
  let fence = ''
  for (const line of body.split(/\r?\n/)) {
    const marker = /^\s*(```+|~~~+)/.exec(line)?.[1]
    if (fence) {
      if (marker?.startsWith(fence) && line.trim() === marker) fence = ''
      continue
    }
    if (marker) {
      fence = marker
      continue
    }
    const match = /^\s*[-*]\s+supersedes\s+\[\[([^\]]+)\]\]/i.exec(line)
    if (match) targets.add(match[1].split('|')[0].trim())
    else if (/^\s*[-*]\s+supersedes\b/i.test(line)) targets.add('')
  }
  return [...targets]
}

function reviewLifecycle(notes, warnings) {
  const identifiers = new Map()
  const permalinks = new Map()
  const previous = new Map()
  const warn = (note, code, message) => {
    warnings.push({ path: note.path, code, message })
    if (note.scope === 'current') note.scope = 'pending'
  }
  for (const note of notes) {
    note.scope = note.historical ? 'history' : 'current'
    note.replacedBy = []
    if (note.type === 'decision') {
      if (!decisionStates.has(note.status))
        warn(
          note,
          'invalid-status',
          'Expected decision status open, accepted, superseded or rejected',
        )
      if (note.status === 'open') note.scope = 'pending'
    }
    for (const key of new Set([note.title, note.permalink].filter(Boolean).map(normalize))) {
      if (!identifiers.has(key)) identifiers.set(key, [])
      identifiers.get(key).push(note)
    }
    if (!note.permalink) continue
    const key = normalize(note.permalink)
    if (!permalinks.has(key)) permalinks.set(key, [])
    permalinks.get(key).push(note)
  }
  for (const group of permalinks.values()) {
    if (group.length > 1)
      for (const note of group) warn(note, 'duplicate-permalink', 'Permalink is not unique')
  }

  const decisions = notes.filter((note) => note.type === 'decision')
  for (const note of decisions) {
    const targets = replacements(note.body)
    if (!targets.length) continue
    if (targets.length > 1) {
      warn(note, 'multiple-targets', 'Expected one prior decision per supersedes relation set')
      continue
    }
    const matches = identifiers.get(normalize(targets[0])) ?? []
    if (matches.length !== 1 || matches[0].type !== 'decision') {
      warn(
        note,
        'invalid-target',
        'Missing, ambiguous or non-decision supersedes target: ' + targets[0].slice(0, 120),
      )
      continue
    }
    const prior = matches[0]
    previous.set(note, prior)
    if (!['accepted', 'superseded'].includes(note.status)) {
      warn(note, 'unapproved-replacement', 'Only an approved decision can supersede another')
      continue
    }
    prior.replacedBy.push(note.path)
    if (prior.status !== 'superseded') {
      warn(prior, 'status-conflict', 'Replacement exists but prior status is not superseded')
      warn(note, 'status-conflict', 'Check prior decision status: ' + prior.path)
    }
  }

  for (const [successor, prior] of previous) {
    if (prior.replacedBy.length > 1 && prior.replacedBy.includes(successor.path))
      warn(successor, 'multiple-successors', 'Another decision also supersedes ' + prior.path)
  }
  const visited = new Set()
  for (const note of decisions) {
    if (note.status === 'superseded' && !note.replacedBy.length)
      warn(note, 'missing-successor', 'No approved successor points to this superseded decision')
    if (note.replacedBy.length > 1)
      warn(note, 'multiple-successors', 'Multiple successors require scope review')
    const chain = new Set()
    let cursor = note
    while (cursor && !visited.has(cursor)) {
      visited.add(cursor)
      chain.add(cursor)
      cursor = previous.get(cursor)
    }
    if (chain.has(cursor)) warn(cursor, 'cycle', 'Cycle in supersedes relations')
  }
}

function metadata(note) {
  const { body: _body, ...fields } = note
  return {
    ...fields,
    replacedBy: fields.replacedBy.slice(0, 8),
    replacementCount: fields.replacedBy.length,
    sources: fields.sources.slice(0, 8),
    sourceCount: fields.sources.length,
  }
}

function page(items, limit, offset) {
  return {
    total: items.length,
    items: items.slice(offset, offset + limit),
    nextOffset: offset + limit < items.length ? offset + limit : null,
  }
}

function bounds(limit, offset) {
  if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new Error('limit must be 1..50')
  if (!Number.isInteger(offset) || offset < 0)
    throw new Error('offset must be a nonnegative integer')
}

function changesSince(root, base) {
  const changed = new Set()
  const renames = []
  const readDiff = (args) => {
    const fields = git(root, [
      'diff',
      '--name-status',
      '-z',
      '--find-renames',
      ...args,
      '--',
    ]).split('\0')
    for (let i = 0; i < fields.length && fields[i];) {
      const status = fields[i++],
        path = fields[i++]
      changed.add(path)
      if (status.startsWith('R') || status.startsWith('C')) {
        const destination = fields[i++]
        changed.add(destination)
        renames.push({ from: path, to: destination })
      }
    }
  }
  readDiff([base, 'HEAD'])
  readDiff(['--cached'])
  readDiff([])
  for (const path of git(root, ['ls-files', '-z', '--others', '--exclude-standard'])
    .split('\0')
    .filter(Boolean))
    changed.add(path)
  return { paths: [...changed].sort(), renames }
}

export function checkKnowledge(cwd, { since, all = false, limit = 10, offset = 0 } = {}) {
  bounds(limit, offset)
  if (all && since !== undefined) throw new Error('Choose --all or --since, not both')
  const root = rootOf(cwd)
  const base = all
    ? null
    : git(root, ['rev-parse', '--verify', '--end-of-options', `${since ?? 'HEAD'}^{commit}`]).trim()
  if (since !== undefined) {
    try {
      git(root, ['merge-base', '--is-ancestor', base, 'HEAD'])
    } catch (error) {
      if (error.status !== 1) throw error
      throw new Error(
        `Review baseline ${base} is not an ancestor of HEAD. Use --all or a verified ancestor.`,
        { cause: error },
      )
    }
  }
  const changes = all ? { paths: [], renames: [] } : changesSince(root, base)
  const changed = new Set(changes.paths)
  const { notes, warnings } = readNotes(root)
  const candidates = [],
    unlinked = []
  for (const note of notes.filter((entry) => !entry.historical)) {
    if (!note.sources.length) {
      unlinked.push(metadata(note))
      continue
    }
    const changedSources = note.sources.filter((path) => changed.has(path))
    const missingSources = note.sources.filter((path) => !existsSync(join(root, path)))
    if (all || changedSources.length || missingSources.length || changed.has(note.path))
      candidates.push({
        ...metadata(note),
        changedSources: changedSources.slice(0, 20),
        missingSources: missingSources.slice(0, 20),
        changedSourceCount: changedSources.length,
        missingSourceCount: missingSources.length,
      })
  }
  return {
    root,
    base,
    scope: all
      ? 'All non-historical notes, split between candidates and unlinked; no Git diff'
      : 'base..HEAD plus staged, unstaged and untracked changes; missing source paths are also reported',
    advisory:
      'Candidates require semantic review. No notes or review markers were written. Zero candidates does not prove all knowledge is current.',
    changedFiles: page(changes.paths, limit, offset),
    renames: page(changes.renames, limit, offset),
    candidates: page(candidates, limit, offset),
    unlinked: page(unlinked, limit, offset),
    historicalSkipped: notes.filter((note) => note.historical).length,
    complete: warnings.length === 0,
    warnings: page(warnings, limit, offset),
  }
}

export function findKnowledge(cwd, terms, { scope = 'current', limit = 10, offset = 0 } = {}) {
  bounds(limit, offset)
  if (scope !== 'all' && !scopes.includes(scope))
    throw new Error('scope must be current, pending, history or all')
  const queries = [...new Set(terms.map((term) => normalize(term.trim())).filter(Boolean))]
  if (!queries.length || queries.length > 8 || queries.some((term) => term.length > 100))
    throw new Error('Supply 1..8 literal terms, each at most 100 characters')
  const root = rootOf(cwd),
    { notes, warnings } = readNotes(root)
  const matches = []
  for (const note of notes) {
    if (scope !== 'all' && note.scope !== scope) continue
    const title = normalize(note.title),
      permalink = normalize(note.permalink),
      body = normalize(note.body)
    const sources = normalize(note.sources.join('\n'))
    let score = 0
    for (const query of queries) {
      if (title === query || permalink === query) score += 100
      else if (title.includes(query) || permalink.includes(query)) score += 20
      if (sources.includes(query)) score += 10
      if (body.includes(query)) score += 1
    }
    if (!score) continue
    const lines = note.body.split(/\r?\n/)
    const index = lines.findIndex((line) =>
      queries.some((query) => normalize(line).includes(query)),
    )
    matches.push({
      ...metadata(note),
      score,
      excerpt: index >= 0 ? lines[index].slice(0, 180) : '',
    })
  }
  matches.sort(
    (a, b) =>
      scopes.indexOf(a.scope) - scopes.indexOf(b.scope) ||
      b.score - a.score ||
      a.path.localeCompare(b.path),
  )
  return {
    root,
    terms: queries,
    scope,
    mode: 'literal substring; any term; repository files only, no semantic expansion',
    matches: page(matches, limit, offset),
    complete: warnings.length === 0,
    warnings: page(warnings, limit, offset),
  }
}

export function main(args = process.argv.slice(2), cwd = process.cwd()) {
  const { values, positionals } = parseArgs({
    args,
    allowPositionals: true,
    options: {
      since: { type: 'string' },
      all: { type: 'boolean' },
      scope: { type: 'string' },
      limit: { type: 'string', default: '10' },
      offset: { type: 'string', default: '0' },
    },
  })
  const [command, ...terms] = positionals
  const options = { limit: Number(values.limit), offset: Number(values.offset) }
  if (command === 'check' && terms.length === 0 && values.scope === undefined)
    return checkKnowledge(cwd, { ...options, since: values.since, all: values.all })
  if (command === 'find' && values.since === undefined && !values.all)
    return findKnowledge(cwd, terms, { ...options, scope: values.scope })
  throw new Error(
    'Usage: knowledge-review.mjs check [--all | --since <commit>] | find <literal terms...> [--scope current|pending|history|all] (both accept --limit 10 --offset 0)',
  )
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  try {
    console.log(JSON.stringify(main(), null, 2))
  } catch (error) {
    console.error(error.message)
    process.exitCode = 1
  }
}
