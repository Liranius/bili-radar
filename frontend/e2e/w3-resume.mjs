import { chromium } from 'playwright-core'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w3test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const shots = path.resolve('..', 'docs', 'screenshots', 'w3')

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
page.on('dialog', (dialog) => dialog.accept())
try {
  await page.goto(`${base}/?token=${encodeURIComponent(token)}`, { waitUntil: 'networkidle' })
  await page.waitForSelector('text=新建研究')
  await page.getByPlaceholder('例如：AI 编程').fill('W3 取消恢复')
  await page.getByRole('button', { name: '开始研究' }).click()
  await page.waitForSelector('text=当前任务')
  const oldId = await page.locator('.task-panel .mono').innerText()
  await page.getByRole('button', { name: '取消' }).click()
  await page.waitForFunction(() => {
    const text = document.body.innerText
    return text.includes('已取消') || text.includes('取消中')
  }, null, { timeout: 10000 })
  await page.waitForSelector('text=恢复', { timeout: 10000 })
  await page.getByRole('button', { name: '恢复' }).click()
  await page.waitForFunction((before) => {
    const node = document.querySelector('.task-panel .mono')
    return Boolean(node && node.textContent !== before)
  }, oldId, { timeout: 10000 })
  await page.waitForSelector('text=succeeded', { timeout: 15000 })
  const newId = await page.locator('.task-panel .mono').innerText()
  if (newId === oldId) throw new Error('resume did not switch task')
  await page.reload({ waitUntil: 'networkidle' })
  await page.waitForSelector('text=当前任务')
  await page.waitForSelector('text=succeeded')
  const stored = await page.evaluate(() => localStorage.getItem('bili-radar-last-task'))
  if (!stored || !stored.includes(newId.split(' · ')[0])) {
    throw new Error(`localStorage not updated: ${stored}`)
  }
  await page.screenshot({ path: path.join(shots, 'task-resumed.png'), fullPage: true })
  console.log(JSON.stringify({ ok: true, oldId, newId }, null, 2))
} finally {
  await browser.close()
}
