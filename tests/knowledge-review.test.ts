// @vitest-environment node
import { execFileSync } from 'node:child_process'
import {
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

import { afterEach, describe, expect, it } from 'vitest'

type Page<T> = { total: number; items: T[]; nextOffset: number | null }
type Note = {
  title: string
  path: string
  status: string
  scope: string
  replacedBy: string[]
  historical: boolean
  excerpt: string
  missingSources: string[]
}
type Options = { since?: string; all?: boolean; scope?: string; limit?: number; offset?: number }
const script = fileURLToPath(new URL('../scripts/knowledge-review.mjs', import.meta.url))
function invoke(root: string, command: string, terms: string[], options: Options) {
  const args = Object.entries(options).flatMap(([key, value]) =>
    value === true ? [`--${key}`] : [`--${key}`, String(value)],
  )
  return JSON.parse(
    execFileSync(process.execPath, [script, command, ...terms, ...args], {
      cwd: root,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'pipe'],
    }),
  ) as unknown
}
function checkKnowledge(root: string, options: Options = {}) {
  return invoke(root, 'check', [], options) as {
    candidates: Page<Note>
    renames: Page<{ from: string; to: string }>
    unlinked: Page<Note>
    warnings: Page<{ code?: string; message: string }>
    complete: boolean
    historicalSkipped: number
  }
}
function findKnowledge(root: string, terms: string[], options: Options = {}) {
  return invoke(root, 'find', terms, options) as {
    root: string
    matches: Page<Note>
    warnings: Page<{ message: string }>
  }
}

const owned: string[] = []
function git(root: string, args: string[]) {
  return execFileSync(
    'git',
    [
      '-c',
      'commit.gpgsign=false',
      '-c',
      'user.name=Knowledge Test',
      '-c',
      'user.email=knowledge@example.invalid',
      ...args,
    ],
    { cwd: root, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] },
  ).trim()
}
function put(root: string, path: string, content: string) {
  mkdirSync(dirname(join(root, path)), { recursive: true })
  writeFileSync(join(root, path), content)
}
function note(
  root: string,
  name: string,
  sources: string[] = [],
  extra = '',
  body = 'Current reference',
) {
  put(
    root,
    `docs/knowledge/${name}.md`,
    `---\ntitle: ${name}\ntype: decision\nstatus: accepted\nsources: ${JSON.stringify(sources)}\n${extra}---\n${body}\n`,
  )
}
function commit(root: string) {
  git(root, ['add', '.'])
  git(root, ['commit', '-m', 'Fixture state'])
  return git(root, ['rev-parse', 'HEAD'])
}
function decision(root: string, name: string, status: string, body: string, id = name) {
  put(
    root,
    `docs/knowledge/${name}.md`,
    `---\ntitle: ${name}\ntype: decision\nstatus: ${status}\npermalink: rules/${id}\n---\n${body}\n`,
  )
}
function fixture() {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'knowledge-review-')))
  owned.push(root)
  git(root, ['init', '--initial-branch=main'])
  mkdirSync(join(root, '.empty-hooks'))
  git(root, ['config', 'core.hooksPath', join(root, '.empty-hooks')])
  put(root, '.gitignore', 'ignored/\n')
  put(root, 'src/等待 policy.mjs', 'export const wait = 30;\n')
  commit(root)
  return root
}
afterEach(() => {
  for (const root of owned.splice(0)) {
    const path = resolve(root)
    if (
      !path.startsWith(`${realpathSync(tmpdir())}${sep}knowledge-review-`) ||
      realpathSync(path) !== path
    )
      throw new Error('Not an owned fixture')
    rmSync(path, { recursive: true, force: true })
  }
})

describe('knowledge impact checks', () => {
  it('combines staged, unstaged and untracked paths without modifying notes', () => {
    const root = fixture()
    put(root, 'src/deleted.mjs', 'old')
    note(root, '等待', ['src/等待 policy.mjs'])
    note(root, '删除', ['src/deleted.mjs'])
    note(root, '新增', ['src/new.mjs'])
    commit(root)
    const before = readFileSync(join(root, 'docs/knowledge/等待.md'), 'utf8')
    put(root, 'src/等待 policy.mjs', 'export const wait = 45;\n')
    git(root, ['add', 'src/等待 policy.mjs'])
    // Reverting the staged edit in the worktree must still report the staged change.
    put(root, 'src/等待 policy.mjs', 'export const wait = 30;\n')
    rmSync(join(root, 'src/deleted.mjs'))
    put(root, 'src/new.mjs', 'new')
    const result = checkKnowledge(root)
    expect(result.candidates.items.map((entry) => entry.title).sort()).toEqual(
      ['删除', '新增', '等待'].sort(),
    )
    expect(result.candidates.items.find((entry) => entry.title === '删除')?.missingSources).toEqual(
      ['src/deleted.mjs'],
    )
    expect(readFileSync(join(root, 'docs/knowledge/等待.md'), 'utf8')).toBe(before)
  })

  it('includes committed changes only when an earlier baseline is selected', () => {
    const root = fixture()
    note(root, '等待', ['src/等待 policy.mjs'])
    const baseline = commit(root)
    put(root, 'src/等待 policy.mjs', 'export const wait = 45;\n')
    commit(root)
    expect(checkKnowledge(root).candidates.total).toBe(0)
    expect(checkKnowledge(root, { since: baseline }).candidates.items[0]?.title).toBe('等待')
    expect(() => checkKnowledge(root, { since: 'missing-ref' })).toThrow(/rev-parse/)
  })

  it('rejects a rewritten baseline even if its tree still matches HEAD', () => {
    const root = fixture()
    note(root, '等待', ['src/等待 policy.mjs'])
    const previous = commit(root)
    git(root, ['commit', '--amend', '-m', 'Replace the reviewed commit'])
    expect(git(root, ['rev-parse', 'HEAD^{tree}'])).toBe(
      git(root, ['rev-parse', `${previous}^{tree}`]),
    )
    expect(() => checkKnowledge(root, { since: previous })).toThrow(/not an ancestor.*--all/)
    expect(checkKnowledge(root, { since: 'HEAD' }).candidates.total).toBe(0)
    expect(checkKnowledge(root, { all: true }).candidates.items[0]?.title).toBe('等待')
    expect(git(root, ['status', '--porcelain'])).toBe('')
  })

  it('includes unchanged and external-only notes in a paged, read-only full review', () => {
    const root = fixture()
    note(root, '内部', ['src/等待 policy.mjs'])
    note(root, '供应商', ['src/等待 policy.mjs'], '', 'See https://example.org/policy')
    decision(root, '仅外部', 'accepted', 'See https://example.org/policy')
    decision(root, '被否决', 'rejected', 'Past proposal')
    commit(root)
    expect(checkKnowledge(root).candidates.total).toBe(0)
    const first = checkKnowledge(root, { all: true, limit: 1 })
    const next = checkKnowledge(root, { all: true, limit: 1, offset: 1 })
    expect(first.candidates.total).toBe(2)
    expect(first.candidates.nextOffset).toBe(1)
    expect(next.candidates.items[0]?.path).not.toBe(first.candidates.items[0]?.path)
    expect(first.unlinked.items[0]?.title).toBe('仅外部')
    expect(first.historicalSkipped).toBe(1)
    expect(first.complete).toBe(true)
    expect(git(root, ['status', '--porcelain'])).toBe('')
    expect(() => checkKnowledge(root, { all: true, since: 'HEAD' })).toThrow(/Choose/)
  })

  it('recovers a missed source change across commits and includes note-only edits', () => {
    const root = fixture()
    note(root, '策略', ['src/等待 policy.mjs'])
    const baseline = commit(root)
    put(root, 'src/等待 policy.mjs', 'new')
    commit(root)
    put(root, 'src/unrelated.mjs', 'other')
    commit(root)
    expect(checkKnowledge(root, { since: 'HEAD~1' }).candidates.total).toBe(0)
    expect(checkKnowledge(root, { since: baseline }).candidates.items[0]?.title).toBe('策略')
    note(root, '策略', ['src/等待 policy.mjs'], '', 'Changed observation')
    expect(checkKnowledge(root).candidates.total).toBe(1)
  })

  it('reports both old and new source paths on rename', () => {
    const root = fixture()
    note(root, '旧路径', ['src/等待 policy.mjs'])
    note(root, '新路径', ['src/renamed.mjs'])
    commit(root)
    git(root, ['mv', 'src/等待 policy.mjs', 'src/renamed.mjs'])
    const result = checkKnowledge(root)
    expect(result.candidates.total).toBe(2)
    expect(result.renames.items).toContainEqual({
      from: 'src/等待 policy.mjs',
      to: 'src/renamed.mjs',
    })
  })

  it('keeps snapshots and retired decisions out of maintenance candidates', () => {
    const root = fixture()
    for (const type of ['coding_session', 'codex_session', 'schema'])
      put(
        root,
        `docs/knowledge/${type}.md`,
        `---\ntitle: ${type}\ntype: ${type}\nsources: [src/等待 policy.mjs]\n---\nPast fact`,
      )
    put(
      root,
      'docs/knowledge/retired.md',
      '---\ntype: decision\nstatus: superseded\nsources: [src/等待 policy.mjs]\n---\nOld rule',
    )
    note(root, '未批准', ['src/等待 policy.mjs'])
    put(
      root,
      'docs/knowledge/proposal.md',
      '---\ntype: decision\nstatus: open\nsources: [src/等待 policy.mjs]\n---\nProposal',
    )
    commit(root)
    put(root, 'src/等待 policy.mjs', 'new implementation')
    const result = checkKnowledge(root)
    expect(result.candidates.total).toBe(2)
    expect(result.candidates.items.some((entry) => entry.status === 'open')).toBe(true)
    expect(result.historicalSkipped).toBe(3)
  })

  it('reports missing associations and malformed frontmatter without claiming a complete check', () => {
    const root = fixture()
    note(root, '未关联')
    note(root, '非法来源', ['../outside.txt'])
    put(root, 'docs/knowledge/broken.md', '---\ntitle: [invalid\n---\ntext')
    const result = checkKnowledge(root)
    expect(result.unlinked.total).toBe(2)
    expect(result.warnings.total).toBe(2)
    expect(result.complete).toBe(false)
  })

  it('does not read a linked note outside the repository', () => {
    const root = fixture(),
      outside = fixture()
    put(outside, 'private.md', '---\ntitle: secret\n---\nprivate')
    mkdirSync(join(root, 'docs/knowledge'), { recursive: true })
    symlinkSync(
      outside,
      join(root, 'docs/knowledge/external'),
      process.platform === 'win32' ? 'junction' : 'dir',
    )
    const result = findKnowledge(root, ['private'])
    expect(result.matches.total).toBe(0)
    // Git may omit linked directories; if it enumerates them, the realpath check reports the skip.
    expect(result.warnings.items.every((entry) => entry.message.includes('outside'))).toBe(true)
  })
})

describe('bounded local retrieval fallback', () => {
  it('finds Chinese substrings with any-term semantics and preserves decision status', () => {
    const root = fixture()
    note(root, '等待规则', ['src/等待 policy.mjs'], '', '请求超时后允许手动操作。')
    put(
      root,
      'docs/knowledge/proposal.md',
      '---\ntitle: 未批准提议\ntype: decision\nstatus: open\n---\n建议增加自动重试，尚未批准。',
    )
    put(root, 'ignored/unrelated.md', '超时 重试')
    const result = findKnowledge(join(root, 'src'), ['超时', '重试'], { scope: 'all' })
    expect(result.matches.total).toBe(2)
    expect(result.matches.items.find((entry) => entry.title === '未批准提议')?.status).toBe('open')
    expect(result.matches.items.every((entry) => entry.excerpt.length <= 180)).toBe(true)
    expect(result.root).toBe(root)
  })

  it('keeps exact old titles and proposals out of default results and traces successive decisions', () => {
    const root = fixture()
    decision(root, '超时', 'superseded', '30 秒')
    decision(root, '中间版', 'superseded', '- supersedes [[超时]]')
    decision(root, '当前规则', 'accepted', '超时 45 秒，零重试\n- supersedes [[rules/中间版]]')
    decision(root, '超时提议', 'open', '60 秒')
    commit(root)
    const current = findKnowledge(root, ['超时'])
    expect(current.matches.items.map((n) => n.title)).toEqual(['当前规则'])
    expect(current.warnings.total).toBe(0)
    expect(findKnowledge(root, ['超时'], { scope: 'pending' }).matches.items[0]?.title).toBe(
      '超时提议',
    )
    const history = findKnowledge(root, ['超时'], { scope: 'history' })
    expect(history.matches.items[0]?.replacedBy).toEqual(['docs/knowledge/中间版.md'])
    const all = findKnowledge(root, ['超时'], { scope: 'all', limit: 2 })
    expect(all.matches.items.map((n) => n.scope)).toEqual(['current', 'pending'])
    expect(() => findKnowledge(root, ['超时'], { scope: 'latest' })).toThrow(/scope must/)
    expect(git(root, ['status', '--porcelain'])).toBe('')
  })

  it('reports malformed or ambiguous lifecycles without applying an unapproved proposal', () => {
    const root = fixture()
    decision(root, '原规则', 'accepted', '继续适用')
    decision(root, '提议', 'open', '- supersedes [[原规则]]')
    decision(root, '旧版', 'superseded', '缺少后继')
    decision(root, '断链', 'accepted', '- supersedes [[不存在]]')
    decision(root, '循环甲', 'superseded', '- supersedes [[循环乙]]')
    decision(root, '循环乙', 'superseded', '- supersedes [[循环甲]]')
    decision(root, '未知状态', 'archived', '旧记录')
    decision(root, '甲', 'accepted', '重复', 'id')
    decision(root, '乙', 'accepted', '重复', 'ID')
    decision(root, '歧义', 'accepted', '- supersedes [[rules/id]]')
    const result = checkKnowledge(root, { all: true, limit: 50 })
    expect(result.complete).toBe(false)
    expect(result.warnings.items.map((w) => w.code).sort()).toEqual([
      'cycle',
      'duplicate-permalink',
      'duplicate-permalink',
      'invalid-status',
      'invalid-target',
      'invalid-target',
      'missing-successor',
      'unapproved-replacement',
    ])
    expect(findKnowledge(root, ['继续适用']).matches.items[0]?.replacedBy).toEqual([])
    expect(findKnowledge(root, ['断链', '重复', '未知状态']).matches.total).toBe(0)
  })

  it('flags conflicting accepted states and ignores example relations and non-decision statuses', () => {
    const root = fixture()
    decision(root, '旧', 'accepted', '旧规则')
    decision(root, '新', 'accepted', '- supersedes [[旧]]')
    decision(root, '示例', 'accepted', '~~~md\n- supersedes [[不存在]]\n~~~')
    put(root, 'docs/knowledge/task.md', '---\ntype: task\nstatus: active\n---\nWork')
    const result = checkKnowledge(root, { all: true })
    expect(result.warnings.items.map((w) => w.code)).toEqual(['status-conflict', 'status-conflict'])
    expect(findKnowledge(root, ['旧规则']).matches.total).toBe(0)
    expect(findKnowledge(root, ['示例']).matches.total).toBe(1)
  })

  it('keeps competing successors pending until the ambiguous link is resolved', () => {
    const root = fixture()
    decision(root, '旧版', 'superseded', '原规则')
    decision(root, '甲', 'accepted', '新版 A\n- supersedes [[旧版]]')
    decision(root, '乙', 'accepted', '新版 B\n- supersedes [[旧版]]')
    expect(findKnowledge(root, ['新版']).matches.total).toBe(0)
    expect(findKnowledge(root, ['新版'], { scope: 'pending' }).matches.total).toBe(2)
    decision(root, '乙', 'rejected', '新版 B')
    const resolved = findKnowledge(root, ['新版'])
    expect(resolved.matches.items.map((n) => n.title)).toEqual(['甲'])
    expect(resolved.warnings.total).toBe(0)
  })

  it('paginates metadata without returning full note bodies', () => {
    const root = fixture()
    for (let i = 0; i < 7; i++) note(root, `Note${i}`, [], '', '超时 ' + 'long body '.repeat(500))
    const first = findKnowledge(root, ['超时'], { limit: 3 })
    const second = findKnowledge(root, ['超时'], { limit: 3, offset: 3 })
    expect(first.matches.total).toBe(7)
    expect(first.matches.nextOffset).toBe(3)
    expect(second.matches.items).toHaveLength(3)
    expect(
      new Set([...first.matches.items, ...second.matches.items].map((entry) => entry.path)).size,
    ).toBe(6)
    expect(JSON.stringify(first)).not.toContain('body":"')
    expect(() => findKnowledge(root, ['超时'], { limit: 51 })).toThrow('limit must be 1..50')
  })

  it('finds existing notes by exact permalink without changing historical snapshots', () => {
    const root = fixture()
    put(
      root,
      'docs/knowledge/snapshot.md',
      '---\ntitle: Snapshot\ntype: coding_session\npermalink: test/checkpoint\n---\nOriginal state',
    )
    const before = readFileSync(join(root, 'docs/knowledge/snapshot.md'), 'utf8')
    expect(findKnowledge(root, ['test/checkpoint']).matches.total).toBe(0)
    const result = findKnowledge(root, ['test/checkpoint'], { scope: 'history' })
    expect(result.matches.items[0]?.historical).toBe(true)
    expect(readFileSync(join(root, 'docs/knowledge/snapshot.md'), 'utf8')).toBe(before)
  })
})
