import { readFileSync as readPrivateRefs } from 'node:fs';
const privateRefs = JSON.parse(readPrivateRefs(new URL('../../data/private-acceptance/fixtures.json',import.meta.url),'utf8'));
import { chromium } from 'playwright-core'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w1test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const runId = privateRefs.m4
const rank8 = privateRefs.m4Video8
const rank3 = privateRefs.m4Video3

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
const putUrls = []
page.on('request', (request) => {
  if (request.method() === 'PUT') putUrls.push(request.url())
})

await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${rank8}`, { waitUntil: 'networkidle' })
await page.waitForSelector(`text=${privateRefs.eighthTitle}`)
await page.waitForSelector('text=保存语言分类')

// 延迟 rank3 的详情响应；先切走再切回 rank8，旧响应必须被丢弃。
await page.route(`**/api/runs/${runId}/videos/${rank3}`, async (route) => {
  await new Promise((resolve) => setTimeout(resolve, 1200))
  await route.continue()
})
await page.evaluate(({ runId, bvid }) => { location.hash = `#/runs/${runId}/reviews/${bvid}` }, { runId, bvid: rank3 })
await page.evaluate(({ runId, bvid }) => { location.hash = `#/runs/${runId}/reviews/${bvid}` }, { runId, bvid: rank8 })
await page.waitForSelector(`text=${privateRefs.eighthTitle}`)
await page.waitForTimeout(1600)
const title = await page.locator('.review-editor h2').innerText()
const audioSrc = await page.locator('audio').first().getAttribute('src')
if (!title.includes(privateRefs.eighthTitlePrefix) || !audioSrc?.includes(`/videos/${rank8}/audio`)) {
  throw new Error(`stale detail survived: ${title} / ${audioSrc}`)
}

// 保存请求必须指向 rank8，不能指向旧对象。
await page.getByRole('button', { name: /质量复核/ }).click()
await page.waitForSelector('text=保存质量复核')
await page.getByRole('button', { name: '保存质量复核' }).click()
await page.waitForSelector('text=质量复核已保存')
if (!putUrls.some((url) => url.includes(`/reviews/transcript/${rank8}`))) {
  throw new Error(`wrong PUT target: ${putUrls.join(', ')}`)
}
if (putUrls.some((url) => url.includes(`/reviews/transcript/${rank3}`))) {
  throw new Error(`stale PUT target: ${putUrls.join(', ')}`)
}

console.log(JSON.stringify({ ok: true, title, audioSrc, putUrls }, null, 2))
await browser.close()
