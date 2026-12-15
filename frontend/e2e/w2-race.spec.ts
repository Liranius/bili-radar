import { archiveField, test, expect, token } from './fixtures'
test.use({ suite: 'reviews' })

test('路由竞争与提交目标 @archive', async ({ page, server }) => {
  const { base } = server
  const runId = archiveField('m4')
  const rank8 = archiveField('m4Video8')
  const rank3 = archiveField('m4Video3')

  const putUrls: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'PUT') putUrls.push(request.url())
  })

  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${rank8}`)
  await expect(page.getByText(archiveField('eighthTitle')).first()).toBeVisible()
  await expect(page.getByText('保存语言分类').first()).toBeVisible()

  // 延迟 rank3 的详情响应；先切走再切回 rank8，旧响应必须被丢弃。
  const delay = Promise.withResolvers<void>()
  const oldRequest = page.waitForRequest('**/videos/' + rank3)
  await page.route('**/videos/' + rank3, async (route) => {
    await delay.promise
    await route.continue()
  })
  await page.evaluate(
    ({ runId, bvid }) => {
      location.hash = `#/runs/${runId}/reviews/${bvid}`
    },
    { runId, bvid: rank3 },
  )
  const request = await oldRequest
  await page.evaluate(
    ({ runId, bvid }) => {
      location.hash = `#/runs/${runId}/reviews/${bvid}`
    },
    { runId, bvid: rank8 },
  )
  await expect(page.getByText(archiveField('eighthTitle')).first()).toBeVisible()
  const heading = page.locator('.review-editor h2')
  await expect(heading).toContainText(archiveField('eighthTitlePrefix'))
  delay.resolve()
  const response = await request.response()
  expect(response?.status()).toBe(200)
  await response?.finished()
  await expect(heading).toContainText(archiveField('eighthTitlePrefix'))
  await expect(page.locator('audio').first()).toHaveAttribute(
    'src',
    new RegExp('/videos/' + rank8 + '/audio'),
  )

  // 保存请求必须指向 rank8，不能指向旧对象。
  await page.getByRole('button', { name: /质量复核/ }).click()
  await expect(page.getByText('保存质量复核').first()).toBeVisible()
  await page.getByRole('button', { name: '保存质量复核' }).click()
  await expect(page.getByText('质量复核已保存').first()).toBeVisible()
  expect(putUrls.some((url) => url.includes('/reviews/transcript/' + rank3))).toBe(false)
  expect(putUrls.some((url) => url.includes('/reviews/transcript/' + rank8))).toBe(true)
})
