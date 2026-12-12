import { readFileSync as readPrivateRefs } from 'node:fs';
const privateRefs = JSON.parse(readPrivateRefs(new URL('../../data/private-acceptance/fixtures.json',import.meta.url),'utf8'));
import { chromium } from 'playwright-core'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w1test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const runId = privateRefs.m4
const bvid = privateRefs.m4Video8
const url = `${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${bvid}`

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
const pageA = await context.newPage()
const pageB = await context.newPage()
const a8l = async (page) => page.evaluate(async (runId) => {
  const response = await fetch(`/api/runs/${runId}/metrics/a8l`)
  return response.json()
}, runId)

try {
  await pageA.goto(url, { waitUntil: 'networkidle' })
  await pageB.goto(url, { waitUntil: 'networkidle' })
  await pageA.waitForSelector('text=保存语言分类')
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.waitForSelector('text=保存质量复核')

  // B 页改动语言 L -> N -> L；A 页仍持有 revision=1 的旧表单
  await pageB.getByRole('button', { name: 'N · 非语言' }).click()
  await pageB.getByRole('button', { name: '保存语言分类' }).click()
  await pageB.waitForSelector('text=语言分类已保存')
  await pageB.getByRole('button', { name: 'L · 语言为主' }).click()
  await pageB.getByRole('button', { name: '保存语言分类' }).click()
  await pageB.waitForSelector('text=语言分类已保存')

  // A 页用旧 language_revision 提交质量，必须 409，且不能恢复 A8-L
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=语言分类已更新')
  const afterStale = await a8l(pageA)
  if (Number(afterStale.numerator) !== 3 || Number(afterStale.denominator) !== 5) {
    throw new Error(`stale save changed A8-L: ${afterStale.numerator}/${afterStale.denominator}`)
  }
  await pageA.waitForSelector('text=待复核')
  await pageB.waitForSelector('text=待复核')

  // 基于最新语言 revision 重新质量复核后才恢复 4/5
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.getByRole('button', { name: 'pass' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  const restored = await a8l(pageA)
  if (Number(restored.numerator) !== 4 || Number(restored.denominator) !== 5) {
    throw new Error(`fresh quality did not restore: ${restored.numerator}/${restored.denominator}`)
  }

  // 有效 pass 无修改保存：状态和 A8-L 不变
  await pageA.reload({ waitUntil: 'networkidle' })
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.waitForSelector('.quality-status .choice.selected')
  if ((await pageA.locator('.quality-status .choice.selected').innerText()).trim() !== 'pass') {
    throw new Error('effective pass not restored into form')
  }
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  const passNoop = await a8l(pageA)
  if (Number(passNoop.numerator) !== 4) throw new Error('pass no-op changed A8-L')
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.waitForSelector('text=保存质量复核')

  // 有效 fail 无修改保存：仍为 fail
  await pageA.getByRole('button', { name: 'fail' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  await pageA.reload({ waitUntil: 'networkidle' })
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  if ((await pageA.locator('.quality-status .choice.selected').innerText()).trim() !== 'fail') {
    throw new Error('effective fail not restored into form')
  }
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  if (Number((await a8l(pageA)).numerator) !== 3) throw new Error('fail no-op changed A8-L')
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.waitForSelector('text=保存质量复核')

  // 显式 pending：A8-L 3/5，视频进入待复核筛选
  await pageA.getByRole('button', { name: 'pending' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  const pending = await a8l(pageA)
  if (Number(pending.numerator) !== 3) throw new Error('pending did not lower A8-L')
  const pendingRows = await pageA.evaluate(async (runId) => {
    const response = await fetch(`/api/runs/${runId}/videos?filter=review`)
    return (await response.json()).videos.map((item) => item.bvid)
  }, runId)
  if (!pendingRows.includes(bvid)) throw new Error('pending video missing from review filter')
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.waitForSelector('text=保存质量复核')

  // 恢复有效 pass
  await pageA.getByRole('button', { name: 'pass' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await pageA.waitForSelector('text=质量复核已保存')
  const final = await a8l(pageA)
  if (Number(final.numerator) !== 4) throw new Error('final pass did not restore A8-L')
  console.log(JSON.stringify({ ok: true, stale: `${afterStale.numerator}/${afterStale.denominator}`,
                               restored: `${restored.numerator}/${restored.denominator}`,
                               passNoop: `${passNoop.numerator}/${passNoop.denominator}`,
                               pending: `${pending.numerator}/${pending.denominator}`,
                               final: `${final.numerator}/${final.denominator}` }, null, 2))
} finally {
  await browser.close()
}
