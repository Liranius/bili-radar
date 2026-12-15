import { test, expect, token } from './fixtures'
test.use({ suite: 'p2' })

test('分 P 抽听窗口与保存', async ({ page, server }) => {
  const { base } = server
  const runId = '20261212T000000-P2-test',
    bvid = 'BV1P2TEST01'
  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${bvid}`)
  await expect(page.getByRole('heading', { name: /P1\/P2 复核保存测试/ })).toBeVisible()
  await expect(page.getByText('保存语言分类').first()).toBeVisible()

  // 选 P2 后，默认抽听窗口必须按 P2 的 220 秒生成
  await page.getByRole('button', { name: 'P2' }).click()
  const windows = await page
    .locator('.window-row input')
    .evaluateAll((nodes) => nodes.map((n) => Number((n as HTMLInputElement).value)))
  expect(windows).toEqual([0, 30, 88, 132, 190, 220])
  await page.getByRole('button', { name: /L · 语言为主/ }).click()
  await page.locator('textarea').first().fill('P2 听辨依据')
  const languagePut = page.waitForRequest(
    (r) => r.method() === 'PUT' && r.url().includes('/reviews/language/'),
  )
  await page.getByRole('button', { name: '保存语言分类' }).click()
  const languagePayload = (await languagePut).postDataJSON()
  expect(Number(languagePayload.page)).toBe(2)
  await expect(page.getByText('语言分类已保存').first()).toBeVisible()

  // 质量复核：点击 P2 文稿、添加合法校订并保存，提交分 P 必须为 2
  await page.getByRole('button', { name: '2. 质量复核' }).click()
  await page.getByRole('button', { name: /P2 十二秒台词/ }).click()
  await page.getByRole('button', { name: '＋ 校订' }).click()
  const inputs = page.locator('.correction-row input')
  await inputs.nth(0).fill('12')
  await inputs.nth(1).fill('15')
  await inputs.nth(2).fill('P2 十二秒台词')
  await inputs.nth(3).fill('P2 十二秒台词（校订）')
  const qualityPut = page.waitForRequest(
    (r) => r.method() === 'PUT' && r.url().includes('/reviews/transcript/'),
  )
  await page.getByRole('button', { name: '保存质量复核' }).click()
  const qualityPayload = (await qualityPut).postDataJSON()
  expect(Number(qualityPayload.page)).toBe(2)
  expect(Number(qualityPayload.corrections[0]?.page)).toBe(2)
  await expect(page.getByText('质量复核已保存').first()).toBeVisible()

  const stored = await page.evaluate(
    async ({ runId, bvid }) => {
      const response = await fetch(`/api/runs/${runId}/reviews`)
      const data = await response.json()
      return data.reviews.find((row: { bvid: string }) => row.bvid === bvid)
    },
    { runId, bvid },
  )
  expect(stored).toMatchObject({ language: { page: 2 }, quality: { page: 2 } })
})
