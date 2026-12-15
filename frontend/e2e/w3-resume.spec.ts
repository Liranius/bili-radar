import { test, expect, token } from './fixtures'
test.use({ suite: 'empty' })

test('取消、恢复与刷新', async ({ page, server }) => {
  const { base } = server
  page.on('dialog', (dialog) => dialog.accept())

  await page.goto(`${base}/?token=${encodeURIComponent(token)}`)
  await expect(page.getByRole('heading', { name: '开始一次新研究' })).toBeVisible()
  await page.getByPlaceholder('例如：AI 编程').fill('W3 取消恢复')
  await page.getByRole('button', { name: '开始研究' }).click()
  await expect(page.getByRole('heading', { name: '当前任务' })).toBeVisible()
  const oldId = await page.locator('.task-panel .mono').innerText()
  await page.getByRole('button', { name: '取消' }).click()
  await page.waitForFunction(
    () => {
      const text = document.body.innerText
      return text.includes('已取消') || text.includes('取消中')
    },
    null,
    { timeout: 10000 },
  )
  await expect(page.getByText('恢复').first()).toBeVisible({ timeout: 10000 })
  await page.getByRole('button', { name: '恢复' }).click()
  await page.waitForFunction(
    (before) => {
      const node = document.querySelector('.task-panel .mono')
      return Boolean(node && node.textContent !== before)
    },
    oldId,
    { timeout: 10000 },
  )
  await expect(page.locator('.task-panel .pill')).toHaveText('已完成', { timeout: 15000 })
  const current = page.locator('.task-panel .mono')
  await expect(current).not.toHaveText(oldId)
  const newId = await current.innerText()
  await page.reload()
  await expect(page.getByRole('heading', { name: '当前任务' })).toBeVisible()
  await expect(page.locator('.task-panel .pill')).toHaveText('已完成', { timeout: 15000 })
  await expect(current).toHaveText(newId)
  const stored = await page.evaluate(() => localStorage.getItem('bili-radar-last-task'))
  expect(stored).toBe(newId.split(' · ')[0])
})
