import { chromium } from 'playwright-core'
import path from 'node:path'

const base = process.env.WEB_BASE || 'http://127.0.0.1:8765'
const token = process.env.WEB_TOKEN || 'w3test'
const chrome = process.env.CHROME_PATH
  || path.join(process.env.LOCALAPPDATA || '', 'ms-playwright', 'chromium-1255', 'chrome-win64', 'chrome.exe')
const shots = path.resolve('..', 'docs', 'screenshots', 'w3')

const browser = await chromium.launch({ executablePath: chrome, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
const sseRequests = []
page.on('request', (request) => {
  if (request.url().includes('/events')) sseRequests.push(request.url())
})
try {
  await page.goto(`${base}/?token=${encodeURIComponent(token)}`, { waitUntil: 'networkidle' })
  await page.waitForSelector('text=新建研究')
  await page.getByPlaceholder('例如：AI 编程').fill('W3 浏览器任务')
  await page.getByRole('button', { name: '开始研究' }).click()
  await page.waitForSelector('text=当前任务')
  await page.waitForSelector('text=succeeded', { timeout: 15000 })
  if (!sseRequests.length) throw new Error('task SSE event stream was not opened')
  await page.screenshot({ path: path.join(shots, 'task-succeeded.png'), fullPage: true })

  // 刷新后从 localStorage 恢复当前任务
  await page.reload({ waitUntil: 'networkidle' })
  await page.waitForSelector('text=当前任务')
  await page.waitForSelector('text=succeeded')

  // 排行榜任务
  const previousId = await page.locator('.task-panel .mono').innerText()
  await page.getByRole('button', { name: '排行榜' }).click()
  await page.getByRole('button', { name: '开始研究' }).click()
  await page.waitForFunction((before) => {
    const node = document.querySelector('.task-panel .mono')
    return Boolean(node && node.textContent !== before)
  }, previousId)
  await page.waitForSelector('text=succeeded', { timeout: 15000 })

  const tasks = await page.evaluate(async () => {
    const response = await fetch('/api/tasks')
    return (await response.json()).tasks
  })
  if (!tasks.length || tasks.some((task) => !['succeeded', 'failed', 'canceled'].includes(task.status))) {
    throw new Error(`unexpected task state: ${JSON.stringify(tasks)}`)
  }
  console.log(JSON.stringify({ ok: true, tasks: tasks.map((task) => ({ type: task.type, status: task.status, phase: task.phase })) }, null, 2))
} finally {
  await browser.close()
}
