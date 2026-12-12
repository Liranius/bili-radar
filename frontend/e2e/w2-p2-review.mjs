import { readFileSync as readPrivateRefs } from 'node:fs';
const privateRefs = JSON.parse(readPrivateRefs(new URL('../../data/private-acceptance/fixtures.json',import.meta.url),'utf8'));
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w1test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const repo = path.resolve('..')
const runId = '20261212T000000-P2-test'
const bvid = 'BV1P2TEST01'
const runDir = path.join(repo, 'data', 'runs', runId)
const guiDir = path.join(repo, 'data', 'gui', runId)
const sourceAudio = path.join(repo, 'data', 'runs', privateRefs.m4, 'audio', `${privateRefs.m4Video3}-p1.m4a`)

function writeFixture() {
  try {
    fs.rmSync(runDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 })
  } catch (error) {
    console.warn(`fixture cleanup deferred: ${error.message}`)
  }
  try {
    fs.rmSync(guiDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 })
  } catch (error) {
    console.warn(`overlay cleanup deferred: ${error.message}`)
  }
  fs.mkdirSync(path.join(runDir, 'audio'), { recursive: true })
  fs.mkdirSync(path.join(runDir, 'transcripts'), { recursive: true })
  fs.writeFileSync(path.join(runDir, 'audio', `${bvid}-p1.m4a`), fs.readFileSync(sourceAudio))
  fs.writeFileSync(path.join(runDir, 'audio', `${bvid}-p2.m4a`), fs.readFileSync(sourceAudio))
  fs.writeFileSync(path.join(runDir, 'videos.json'), JSON.stringify({
    query: { source: 'keyword', keyword: 'P2测试' },
    coverage: { value: 'complete', candidate_count: 1, selected_count: 1 },
    videos: [{ bvid, rank: 1, title: 'P1/P2 复核保存测试', author: 'test', duration_s: 572,
               play: 0, like: 0, pubdate_iso: '2026-12-12', url: '', partition: '' }],
  }, null, 2))
  fs.writeFileSync(path.join(runDir, 'manifest.json'), JSON.stringify({
    schema_version: 1, run_id: runId, created_at: '2026-12-12T00:00:00+0800',
    stages: { discover: { updated_at: '2026-12-12T00:00:00+0800' } }, executions: [],
  }, null, 2))
  fs.writeFileSync(path.join(runDir, 'transcripts', `${bvid}.json`), JSON.stringify({
    bvid, source: 'asr', status: 'ok',
    pages: [{ page: 1, duration_s: 352 }, { page: 2, duration_s: 220 }],
    segments: [
      { page: 1, start: 1, end: 3, text: 'P1 秒' },
      { page: 2, start: 12, end: 15, text: 'P2 十二秒台词' },
    ],
  }, null, 2))
}

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
try {
  writeFixture()
  await page.goto(`${base}/?token=${encodeURIComponent(token)}`, { waitUntil: 'networkidle' })
  await page.evaluate(async () => {
    await fetch('/api/index/rebuild', { method: 'POST' })
  })
  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${bvid}`, { waitUntil: 'networkidle' })
  await page.waitForSelector('text=P1/P2 复核保存测试')
  await page.waitForSelector('text=保存语言分类')

  // 选 P2 后，默认抽听窗口必须按 P2 的 300 秒生成
  await page.getByRole('button', { name: 'P2' }).click()
  const windows = await page.locator('.window-row input').evaluateAll((nodes) => nodes.map((n) => Number(n.value)))
  if (!windows.length || Math.max(...windows) > 220.01) throw new Error(`P2 windows invalid: ${windows}`)
  if (JSON.stringify(windows) !== JSON.stringify([0, 30, 88, 132, 190, 220])) throw new Error(`P2 window values invalid: ${windows}`)
  await page.getByRole('button', { name: /L · 语言为主/ }).click()
  await page.locator('textarea').first().fill('P2 听辨依据')
  const languagePut = page.waitForRequest((r) => r.method() === 'PUT' && r.url().includes('/reviews/language/'))
  await page.getByRole('button', { name: '保存语言分类' }).click()
  const languagePayload = (await languagePut).postDataJSON()
  if (Number(languagePayload.page) !== 2) throw new Error(`language saved page=${languagePayload.page}`)
  await page.waitForSelector('text=语言分类已保存')

  // 质量复核：点击 P2 文稿、添加合法校订并保存，提交分 P 必须为 2
  await page.getByRole('button', { name: '2. 质量复核' }).click()
  await page.getByRole('button', { name: /P2 十二秒台词/ }).click()
  await page.getByRole('button', { name: '＋ 校订' }).click()
  const inputs = page.locator('.correction-row input')
  await inputs.nth(0).fill('12')
  await inputs.nth(1).fill('15')
  await inputs.nth(2).fill('P2 十二秒台词')
  await inputs.nth(3).fill('P2 十二秒台词（校订）')
  const qualityPut = page.waitForRequest((r) => r.method() === 'PUT' && r.url().includes('/reviews/transcript/'))
  await page.getByRole('button', { name: '保存质量复核' }).click()
  const qualityPayload = (await qualityPut).postDataJSON()
  if (Number(qualityPayload.page) !== 2) throw new Error(`quality saved page=${qualityPayload.page}`)
  if (Number(qualityPayload.corrections[0]?.page) !== 2) throw new Error('correction page missing')
  await page.waitForSelector('text=质量复核已保存')

  const stored = await page.evaluate(async ({ runId, bvid }) => {
    const response = await fetch(`/api/runs/${runId}/reviews`)
    const data = await response.json()
    return data.reviews.find((row) => row.bvid === bvid)
  }, { runId, bvid })
  if (Number(stored.language.page) !== 2 || Number(stored.quality.page) !== 2) {
    throw new Error(`stored page mismatch: ${JSON.stringify(stored)}`)
  }
  console.log(JSON.stringify({ ok: true, windows, languagePage: stored.language.page, qualityPage: stored.quality.page }, null, 2))
} finally {
  await browser.close()
  try {
    fs.rmSync(runDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 })
  } catch (error) {
    console.warn(`fixture cleanup deferred: ${error.message}`)
  }
  try {
    fs.rmSync(guiDir, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 })
  } catch (error) {
    console.warn(`overlay cleanup deferred: ${error.message}`)
  }
}
