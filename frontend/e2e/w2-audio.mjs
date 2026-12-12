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
const audioFile = path.join(repo, 'data', 'runs', privateRefs.m4, 'audio', `${privateRefs.m4Video3}-p1.m4a`)
const audio = fs.readFileSync(audioFile)
const runId = 'mock-run'
const bvid = 'BVmock000001'

const detail = {
  run_id: runId,
  video: { bvid, rank: 1, title: 'P1/P2 音频定位测试', author: 'test', duration_s: 600,
           play: 0, like: 0, pubdate: '', url: '', partition: '', cover_url: '' },
  transcript: {
    state: 'ok', chars: 20, coverage: 0.5,
    pages: [{ page: 1, duration_s: 300 }, { page: 2, duration_s: 300 }],
    segments: [
      { page: 1, start: 0.5, end: 2, text: 'P1 开头' },
      { page: 2, start: 12, end: 15, text: 'P2 十二秒' },
    ],
  },
  analysis: null, analysis_state: 'not_analyzed', schema_valid: null,
  evidence: [
    { id: 'E3', source: 'danmaku', time_s: 0.8, sent_text: '弹幕锚点', original_text: '弹幕锚点' },
    { id: 'E4', source: 'title', sent_text: '无时间锚点' },
  ],
  review: { language: null, quality: null, status: 'pending' },
  audio: { pages: [
    { page: 1, url: `/api/runs/${runId}/videos/${bvid}/audio?page=1` },
    { page: 2, url: `/api/runs/${runId}/videos/${bvid}/audio?page=2` },
  ] },
  degraded: [],
}

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
await page.route(`**/api/runs/${runId}/videos/${bvid}`, (route) => route.fulfill({
  status: 200, contentType: 'application/json', body: JSON.stringify(detail),
}))
await page.route(`**/api/runs/${runId}/videos/${bvid}/audio?page=*`, (route) => route.fulfill({
  status: 200, contentType: 'audio/mp4', body: audio,
}))

await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/videos/${bvid}`, { waitUntil: 'networkidle' })
await page.waitForSelector('text=P1/P2 音频定位测试')
await page.getByRole('button', { name: /文稿/ }).click()
await page.waitForFunction(() => {
  const el = document.querySelector('audio')
  return Boolean(el && el.readyState >= 1)
}, { timeout: 10000 })
await page.getByRole('button', { name: /P2 十二秒/ }).click()
await page.waitForFunction(() => {
  const el = document.querySelector('audio')
  return Boolean(el && el.getAttribute('src')?.includes('page=2') && el.currentTime >= 11)
}, { timeout: 10000 })

await page.getByRole('button', { name: /证据/ }).click()
await page.getByText('弹幕锚点').click()
await page.waitForFunction(() => {
  const el = document.querySelector('audio')
  return Boolean(el && el.getAttribute('src')?.includes('page=1') && el.currentTime >= 0.7 && el.currentTime < 1.5)
}, { timeout: 10000 })

// 无时间锚点的证据不允许改变播放位置
await page.locator('audio').first().evaluate((el) => el.pause())
const before = await page.locator('audio').first().evaluate((el) => el.currentTime)
await page.getByText('无时间锚点').click()
await page.waitForTimeout(300)
const after = await page.locator('audio').first().evaluate((el) => el.currentTime)
if (Math.abs(after - before) > 0.05) throw new Error('anchorless evidence moved audio')

console.log(JSON.stringify({ ok: true, page2Seek: true, danmakuAnchor: before, anchorlessStable: after }, null, 2))
await browser.close()
