import { readFileSync as readPrivateRefs } from 'node:fs';
const privateRefs = JSON.parse(readPrivateRefs(new URL('../../data/private-acceptance/fixtures.json',import.meta.url),'utf8'));
import { chromium } from 'playwright-core'
import fs from 'node:fs'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w4test'
const runId = process.env.W4_RUN || privateRefs.m4
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const shots = process.env.SHOTS_DIR || path.resolve('..', 'docs', 'screenshots', 'w4')
fs.mkdirSync(shots, { recursive: true })

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } })
const errors = []
page.on('pageerror', (error) => errors.push(String(error)))
page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()) })
page.on('dialog', (dialog) => dialog.accept())

await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/agent`, { waitUntil: 'networkidle' })
await page.waitForSelector('text=任务书、收集与报告', { timeout: 10000 })
await page.waitForSelector('text=生成任务书')
await page.getByRole('button', { name: '生成任务书' }).click()
await page.waitForSelector('text=任务书已生成', { timeout: 30000 })
await page.getByRole('button', { name: '收集校验' }).click()
await page.waitForSelector('text=收集校验完成', { timeout: 30000 })
await page.getByRole('button', { name: /生成报告/ }).click()
await page.waitForSelector('text=报告已生成', { timeout: 30000 })
const [adoptResponse] = await Promise.all([
  page.waitForResponse((response) => response.request().method() === 'PUT' && response.url().includes('/curation/')),
  page.locator('button', { hasText: '采用' }).first().click(),
])
if (adoptResponse.status() !== 200) { console.error('adopt failed', adoptResponse.status()); process.exit(1) }
await page.getByPlaceholder('选题备注').first().waitFor({ timeout: 10000 })
await page.getByText('采用', { exact: true }).first().waitFor({ timeout: 10000 })
await page.waitForFunction(() => !document.body.innerText.includes('正在读取交接状态'))
await page.waitForFunction(() => !document.querySelector('button[disabled]'))
await page.screenshot({ path: path.join(shots, 'agent.png'), fullPage: true })

await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/report`, { waitUntil: 'networkidle' })
await page.waitForSelector('text=报告', { timeout: 10000 })
await page.waitForSelector('text=A6', { timeout: 10000 })
await page.screenshot({ path: path.join(shots, 'report.png'), fullPage: true })

const agent = await page.evaluate(async ({ base, token, runId }) => {
  const response = await fetch(`${base}/api/runs/${runId}/agent`, { headers: { 'x-bili-radar-token': token } })
  const data = await response.json()
  const report = await fetch(`${base}/api/runs/${runId}/report`, { headers: { 'x-bili-radar-token': token } })
  const exports = await fetch(`${base}/api/runs/${runId}/exports`, { headers: { 'x-bili-radar-token': token } })
  return { ...data, report_status: report.status, exports: (await exports.json()).exports }
}, { base, token, runId })

await browser.close()
if (errors.length) {
  console.error(errors.join('\n'))
  process.exit(1)
}
if (agent.report_status !== 200) { console.error('report missing'); process.exit(1) }
console.log(JSON.stringify({ ok: true, state: agent.state, jobs: agent.jobs.count,
  outputs: agent.outputs.count, exports: agent.exports.map((item) => item.name) }))
