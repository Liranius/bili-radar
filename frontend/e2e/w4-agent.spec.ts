import { archiveField, test, expect, token } from './fixtures'
test.use({ suite: 'archive' })

test('生成任务书、收集、报告及选题 @archive', async ({ page, server }) => {
  const { base } = server
  const runId = archiveField('m4')
  page.on('dialog', (dialog) => dialog.accept())

  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/agent`)
  await expect(page.getByText('任务书、收集与报告').first()).toBeVisible({ timeout: 10000 })
  await expect(page.getByText('生成任务书').first()).toBeVisible()
  await page.getByRole('button', { name: '生成任务书' }).click()
  await expect(page.getByText('任务书已生成').first()).toBeVisible({ timeout: 30000 })
  await page.getByRole('button', { name: '收集校验' }).click()
  await expect(page.getByText('收集校验完成').first()).toBeVisible({ timeout: 30000 })
  await page.getByRole('button', { name: /生成报告/ }).click()
  await expect(page.getByText('报告已生成').first()).toBeVisible({ timeout: 30000 })
  const [adoptResponse] = await Promise.all([
    page.waitForResponse(
      (response) => response.request().method() === 'PUT' && response.url().includes('/curation/'),
    ),
    page.locator('button', { hasText: '采用' }).first().click(),
  ])
  expect(adoptResponse.status()).toBe(200)
  await page.getByPlaceholder('选题备注').first().waitFor({ timeout: 10000 })
  await page.getByText('采用', { exact: true }).first().waitFor({ timeout: 10000 })
  await page.waitForFunction(() => !document.body.innerText.includes('正在读取交接状态'))
  await page.waitForFunction(() => !document.querySelector('button[disabled]'))

  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/report`)
  await expect(page.getByText('报告').first()).toBeVisible({ timeout: 10000 })
  await expect(page.getByText('A6').first()).toBeVisible({ timeout: 10000 })

  const agent = await page.evaluate(
    async ({ base, token, runId }) => {
      const response = await fetch(`${base}/api/runs/${runId}/agent`, {
        headers: { 'x-bili-radar-token': token },
      })
      const data = await response.json()
      const report = await fetch(`${base}/api/runs/${runId}/report`, {
        headers: { 'x-bili-radar-token': token },
      })
      const exports = await fetch(`${base}/api/runs/${runId}/exports`, {
        headers: { 'x-bili-radar-token': token },
      })
      return { ...data, report_status: report.status, exports: (await exports.json()).exports }
    },
    { base, token, runId },
  )
  expect(agent.report_status).toBe(200)
  expect(agent.exports).toEqual(
    expect.arrayContaining([expect.objectContaining({ name: 'report.md' })]),
  )
})
