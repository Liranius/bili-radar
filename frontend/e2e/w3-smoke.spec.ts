import { test, expect, token } from './fixtures'
test.use({ suite: 'empty' })

test('创建研究、事件流与刷新', async ({ page, server }) => {
  const { base } = server
  const sseRequests: string[] = []
  page.on('request', (request) => {
    if (request.url().includes('/events')) sseRequests.push(request.url())
  })

  await page.goto(`${base}/?token=${encodeURIComponent(token)}`)
  await expect(page.getByRole('heading', { name: '开始一次新研究' })).toBeVisible()
  await page.getByPlaceholder('例如：AI 编程').fill('W3 浏览器任务')
  await page.getByRole('button', { name: '开始研究' }).click()
  await expect(page.getByRole('heading', { name: '当前任务' })).toBeVisible()
  await expect(page.locator('.task-panel .pill')).toHaveText('已完成', { timeout: 15000 })
  expect(sseRequests.length).toBeGreaterThan(0)

  // 刷新后从 localStorage 恢复当前任务
  await page.reload()
  await expect(page.getByRole('heading', { name: '当前任务' })).toBeVisible()
  await expect(page.locator('.task-panel .pill')).toHaveText('已完成', { timeout: 15000 })

  // 排行榜任务
  const previousId = await page.locator('.task-panel .mono').innerText()
  await page.getByRole('button', { name: '排行榜' }).click()
  await page.getByRole('button', { name: '开始研究' }).click()
  await page.waitForFunction((before) => {
    const node = document.querySelector('.task-panel .mono')
    return Boolean(node && node.textContent !== before)
  }, previousId)
  await expect(page.locator('.task-panel .pill')).toHaveText('已完成', { timeout: 15000 })

  const tasks = await page.evaluate(async () => {
    const response = await fetch('/api/tasks')
    return (await response.json()).tasks
  })
  expect(tasks.length).toBeGreaterThanOrEqual(2)
  expect(tasks.every((task: { status: string }) => task.status === 'succeeded')).toBe(true)
})
