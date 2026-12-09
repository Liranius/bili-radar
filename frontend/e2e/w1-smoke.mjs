import { readFileSync as readPrivateRefs } from 'node:fs';
const privateRefs = JSON.parse(readPrivateRefs(new URL('../../data/private-acceptance/fixtures.json',import.meta.url),'utf8'));
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w1test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const shots = process.env.SHOTS_DIR || path.resolve('..', 'docs', 'screenshots', 'w1')
fs.mkdirSync(shots, { recursive: true })

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } })
const errors = []
page.on('pageerror', (error) => errors.push(String(error)))
page.on('console', (message) => {
  if (message.type() === 'error') errors.push(message.text())
})

async function open(hash, expected) {
  await page.goto(`${base}/?token=${encodeURIComponent(token)}#${hash}`, { waitUntil: 'networkidle' })
  await page.waitForSelector(`text=${expected}`, { timeout: 10000 })
}

await open('/', '研究任务中心')
await page.waitForSelector(`text=${privateRefs.m4}`)
await page.screenshot({ path: path.join(shots, 'dashboard.png'), fullPage: true })

await open(`/runs/${privateRefs.m4}`, '视频列表')
await page.waitForSelector('text=A8 文稿')
const rows = await page.locator('.video-table tbody tr').count()
if (rows !== 10) throw new Error(`expected 10 video rows, got ${rows}`)
await page.screenshot({ path: path.join(shots, 'run-m4.png'), fullPage: true })

await open(`/runs/${privateRefs.m4}/videos/${privateRefs.m4Video3}`, privateRefs.thirdTitlePrefix)
await page.waitForSelector('text=已回查')
await page.getByRole('button', { name: /文稿/ }).click()
await page.waitForSelector(`text=${privateRefs.thirdQuote}`)
await page.screenshot({ path: path.join(shots, 'video-3.png'), fullPage: true })

await open(`/runs/${privateRefs.m4}/report`, '全站排行榜研究报告')
await page.waitForSelector('text=bili-radar 分析报告')
await page.screenshot({ path: path.join(shots, 'report.png'), fullPage: true })

// 刷新保持路由与登录态
await page.reload({ waitUntil: 'networkidle' })
await page.waitForSelector('text=全站排行榜研究报告')

if (errors.length) {
  throw new Error(`browser console errors:\n${errors.join('\n')}`)
}
console.log(JSON.stringify({ ok: true, rows, shots }, null, 2))
await browser.close()
