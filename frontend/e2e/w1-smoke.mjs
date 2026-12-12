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

// SPA 内切换视频：必须更换标题，不能沿用上一条
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/videos/${privateRefs.m4Video1}` })
await page.waitForSelector(`text=${privateRefs.firstTitlePrefix}`)
const oldTitleCount = await page.locator(`text=${privateRefs.thirdTitle}`).count()
if (oldTitleCount) throw new Error('stale video title remained after route switch')
await page.screenshot({ path: path.join(shots, 'video-switch.png'), fullPage: true })

// 快速连续切换：最终必须是 BM4 第 1 名，而不是中途的第 3 名
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/videos/${privateRefs.m4Video3}` })
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/videos/${privateRefs.m4Video1}` })
await page.waitForSelector(`text=${privateRefs.firstTitlePrefix}`)
await page.waitForTimeout(250)
if (await page.locator(`text=${privateRefs.thirdTitle}`).count()) {
  throw new Error('stale video after rapid route switches')
}

// 切换运行
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.ai}` })
await page.waitForSelector('text=AI编程')
await page.waitForSelector('text=视频列表')
await page.screenshot({ path: path.join(shots, 'run-ai.png'), fullPage: true })

// 切换报告：M4 与 AI编程
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/report` })
await page.waitForSelector('text=全站排行榜研究报告')
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.ai}/report` })
await page.waitForSelector('text=关键词研究报告')
await page.waitForSelector(`text=${privateRefs.ai}`)

// 浏览器后退
await page.goBack({ waitUntil: 'networkidle' })
await page.waitForSelector('text=全站排行榜研究报告')

// W2 复核中心 + A8-L 4/5
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/reviews` })
await page.waitForSelector('text=复核中心')
if (!(await page.locator('text=4/5').count())) {
  await page.getByRole('button', { name: '导入 M4 归档' }).click()
  await page.waitForSelector('text=4/5')
}
await page.waitForSelector('text=达标')
await page.waitForSelector('text=保存语言分类')
await page.screenshot({ path: path.join(shots, 'review.png'), fullPage: true })

// 质量复核页（M4 第 3 名，已有文稿与音频）
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/reviews/${privateRefs.m4Video3}` })
await page.waitForSelector('text=1. 语言分类')
await page.getByRole('button', { name: '2. 质量复核' }).click()
await page.waitForSelector('text=保存质量复核')
await page.waitForSelector('text=人工校订')
await page.screenshot({ path: path.join(shots, 'review-quality.png'), fullPage: true })

// 第 8 名：两处 M4 人工校订可回查
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/reviews/${privateRefs.m4Video8}` })
await page.waitForSelector('text=1. 语言分类')
await page.getByRole('button', { name: '2. 质量复核' }).click()
await page.waitForSelector('text=已保存 2 条校订')
await page.waitForSelector('text=原始抽听片段')
if (await page.locator('.clip-row').count() !== 5) throw new Error('expected five archive clips')
await page.waitForSelector('text=728.7–732.06s')
const locateButtons = page.getByRole('button', { name: '定位' })
if (await locateButtons.count() < 2) throw new Error('tail correction locate button missing')
await locateButtons.last().click()
await page.waitForTimeout(500)
const tailTime = await page.locator('audio').first().evaluate((el) => el.currentTime)
if (tailTime <= 700) throw new Error(`tail correction did not seek: ${tailTime}`)
await page.screenshot({ path: path.join(shots, 'review-rank8.png'), fullPage: true })
await page.getByRole('button', { name: '保存质量复核' }).click()
await page.waitForSelector('text=质量复核已保存')
await page.getByRole('button', { name: '2. 质量复核' }).click()
await page.waitForSelector('text=原始抽听片段')
if (await page.locator('.clip-row').count() !== 5) throw new Error('clips lost after no-op save')

// 切到 N 类视频：质量复核必须关闭且不能提前展示 ASR
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/reviews/${privateRefs.m4Video2}` })
await page.waitForSelector(`text=${privateRefs.secondTitlePrefix}`)
await page.waitForSelector('text=1. 语言分类')
if (!(await page.getByRole('button', { name: '2. 质量复核' }).isDisabled())) {
  throw new Error('quality tab should be disabled for N video')
}
if (await page.locator('.transcript-picker').count()) throw new Error('ASR leaked for N video')

// 视频页音频与文稿定位
await page.evaluate(() => { location.hash = `#/runs/${privateRefs.m4}/videos/${privateRefs.m4Video3}` })
await page.waitForSelector(`text=${privateRefs.thirdTitlePrefix}`)
await page.getByRole('button', { name: /文稿/ }).click()
await page.waitForFunction(() => {
  const el = document.querySelector('audio')
  return Boolean(el && el.readyState >= 1 && el.duration > 0)
}, { timeout: 15000 })
await page.locator('.transcript-row').first().click()
await page.waitForTimeout(350)
const audioState = await page.locator('audio').first().evaluate((el) => ({ src: el.getAttribute('src'), time: el.currentTime }))
if (!audioState.src?.includes('/audio?page=1') || audioState.time <= 0) {
  throw new Error(`audio/transcript seek failed: ${JSON.stringify(audioState)}`)
}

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
