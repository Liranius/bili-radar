import { archiveField, test, expect, token } from './fixtures'
test.use({ suite: 'reviews' })

test('过期复核冲突与恢复 @archive', async ({ page, server, context }) => {
  const { base } = server
  const runId = archiveField('m4')
  const bvid = archiveField('m4Video8')
  const url = `${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/reviews/${bvid}`

  const pageA = page
  const pageB = await context.newPage()
  const a8l = async (page: typeof pageA) =>
    page.evaluate(async (runId) => {
      const response = await fetch(`/api/runs/${runId}/metrics/a8l`)
      return response.json()
    }, runId)

  await pageA.goto(url)
  await pageB.goto(url)
  await expect(pageA.getByText('保存语言分类').first()).toBeVisible()
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.getByText('保存质量复核').first()).toBeVisible()

  // B 页改动语言 L -> N -> L；A 页仍持有 revision=1 的旧表单
  await pageB.getByRole('button', { name: 'N · 非语言' }).click()
  await pageB.getByRole('button', { name: '保存语言分类' }).click()
  await expect(pageB.getByText('语言分类已保存').first()).toBeVisible()
  await pageB.getByRole('button', { name: 'L · 语言为主' }).click()
  await pageB.getByRole('button', { name: '保存语言分类' }).click()
  await expect(pageB.getByText('语言分类已保存').first()).toBeVisible()

  // A 页用旧 language_revision 提交质量，必须 409，且不能恢复 A8-L
  const conflict = pageA.waitForResponse(
    (response) =>
      response.url().includes('/reviews/transcript/') && response.request().method() === 'PUT',
  )
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  expect((await conflict).status()).toBe(409)
  await expect(pageA.getByText('语言分类已更新').first()).toBeVisible()
  const afterStale = await a8l(pageA)
  expect(afterStale).toMatchObject({ numerator: 3, denominator: 5 })
  await expect(pageA.getByText('待复核').first()).toBeVisible()
  await expect(pageB.getByText('待复核').first()).toBeVisible()

  // 基于最新语言 revision 重新质量复核后才恢复 4/5
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await pageA.getByRole('button', { name: 'pass' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  const restored = await a8l(pageA)
  expect(restored).toMatchObject({ numerator: 4, denominator: 5 })

  // 有效 pass 无修改保存：状态和 A8-L 不变
  await pageA.reload()
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.locator('.quality-status .choice.selected')).toBeVisible()
  await expect(pageA.locator('.quality-status .choice.selected')).toHaveText('pass')
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  const passNoop = await a8l(pageA)
  expect(Number(passNoop.numerator)).toBe(4)
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.getByText('保存质量复核').first()).toBeVisible()

  // 有效 fail 无修改保存：仍为 fail
  await pageA.getByRole('button', { name: 'fail' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  await pageA.reload()
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.locator('.quality-status .choice.selected')).toHaveText('fail')
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  expect(Number((await a8l(pageA)).numerator)).toBe(3)
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.getByText('保存质量复核').first()).toBeVisible()

  // 显式 pending：A8-L 3/5，视频进入待复核筛选
  await pageA.getByRole('button', { name: 'pending' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  const pending = await a8l(pageA)
  expect(Number(pending.numerator)).toBe(3)
  const pendingRows = await pageA.evaluate(async (runId) => {
    const response = await fetch(`/api/runs/${runId}/videos?filter=review`)
    return (await response.json()).videos.map((item: { bvid: string }) => item.bvid)
  }, runId)
  expect(pendingRows).toContain(bvid)
  await pageA.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(pageA.getByText('保存质量复核').first()).toBeVisible()

  // 恢复有效 pass
  await pageA.getByRole('button', { name: 'pass' }).click()
  await pageA.getByRole('button', { name: '保存质量复核' }).click()
  await expect(pageA.getByText('质量复核已保存').first()).toBeVisible()
  const final = await a8l(pageA)
  expect(Number(final.numerator)).toBe(4)
})
