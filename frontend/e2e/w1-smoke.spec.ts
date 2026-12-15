import { archiveField, test, expect, token } from './fixtures'
test.use({ suite: 'archive' })

test('浏览归档、视频切换、报告与复核 @archive', async ({ page, server }) => {
  const { base } = server
  async function open(hash: string, expected: string) {
    await page.goto(`${base}/?token=${encodeURIComponent(token)}#${hash}`)
    await expect(page.getByText(expected).first()).toBeVisible({ timeout: 10000 })
  }

  await open('/', '从选题到报告')
  await expect(page.getByText(archiveField('m4')).first()).toBeVisible()

  await open(`/runs/${archiveField('m4')}`, '视频列表')
  await expect(page.getByText('可用文稿').first()).toBeVisible()
  await expect(page.locator('.video-table tbody tr')).toHaveCount(10)

  await open(
    `/runs/${archiveField('m4')}/videos/${archiveField('m4Video3')}`,
    archiveField('thirdTitlePrefix'),
  )
  await expect(page.getByText('已回查').first()).toBeVisible()
  await page.getByRole('button', { name: /^文稿/ }).click()
  await expect(page.getByText(archiveField('thirdQuote')).first()).toBeVisible()

  // SPA 内切换视频：必须更换标题，不能沿用上一条
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/videos/${archiveField('m4Video1')}`,
  )
  await expect(page.getByText(archiveField('firstTitlePrefix')).first()).toBeVisible()
  await expect(page.getByText(archiveField('thirdTitle'))).toHaveCount(0)

  // 快速连续切换：最终必须是 BM4 第 1 名，而不是中途的第 3 名
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/videos/${archiveField('m4Video3')}`,
  )
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/videos/${archiveField('m4Video1')}`,
  )
  await expect(page.getByText(archiveField('firstTitlePrefix')).first()).toBeVisible()
  await expect(page.getByText(archiveField('thirdTitle'))).toHaveCount(0)

  // 切换运行
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('ai')}`,
  )
  await expect(page.getByText('AI编程').first()).toBeVisible()
  await expect(page.getByText('视频列表').first()).toBeVisible()

  // 切换报告：M4 与 AI编程
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/report`,
  )
  await expect(page.getByText('全站排行榜研究报告').first()).toBeVisible()
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('ai')}/report`,
  )
  await expect(page.getByText('关键词研究报告').first()).toBeVisible()
  await expect(page.getByText(archiveField('ai')).first()).toBeVisible()

  // 浏览器后退
  await page.goBack()
  await expect(page.getByText('全站排行榜研究报告').first()).toBeVisible()

  // W2 复核中心 + A8-L 4/5
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/reviews`,
  )
  await expect(page.getByText('复核中心').first()).toBeVisible()
  await page.getByRole('button', { name: '导入 M4 归档' }).click()
  await expect(page.getByText('4/5').first()).toBeVisible()
  await expect(page.getByText('达标').first()).toBeVisible()
  await expect(page.getByText('保存语言分类').first()).toBeVisible()

  // 质量复核页（M4 第 3 名，已有文稿与音频）
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/reviews/${archiveField('m4Video3')}`,
  )
  await expect(page.getByText('1. 语言分类').first()).toBeVisible()
  await page.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(page.getByText('保存质量复核').first()).toBeVisible()
  await expect(page.getByText('人工校订').first()).toBeVisible()

  // 第 8 名：两处 M4 人工校订可回查
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/reviews/${archiveField('m4Video8')}`,
  )
  await expect(page.getByText('1. 语言分类').first()).toBeVisible()
  await page.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(page.getByText('已保存 2 条校订').first()).toBeVisible()
  await expect(page.getByText('原始抽听片段').first()).toBeVisible()
  await expect(page.locator('.clip-row')).toHaveCount(5)
  await expect(page.getByText('728.7–732.06s').first()).toBeVisible()
  const locateButtons = page.getByRole('button', { name: '定位' })
  expect(await locateButtons.count()).toBeGreaterThanOrEqual(2)
  await locateButtons.last().click()
  const audio = page.locator('audio').first()
  const audioTime = () => audio.evaluate((el) => (el as HTMLAudioElement).currentTime)
  await expect.poll(audioTime).toBeGreaterThan(700)

  await page.getByRole('button', { name: '保存质量复核' }).click()
  await expect(page.getByText('质量复核已保存').first()).toBeVisible()
  await page.getByRole('button', { name: '2. 质量复核' }).click()
  await expect(page.getByText('原始抽听片段').first()).toBeVisible()
  await expect(page.locator('.clip-row')).toHaveCount(5)

  // 切到 N 类视频：质量复核必须关闭且不能提前展示 ASR
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/reviews/${archiveField('m4Video2')}`,
  )
  await expect(page.getByText(archiveField('secondTitlePrefix')).first()).toBeVisible()
  await expect(page.getByText('1. 语言分类').first()).toBeVisible()
  await expect(page.getByRole('button', { name: '2. 质量复核' })).toBeDisabled()
  await expect(page.locator('.transcript-picker')).toHaveCount(0)

  // 视频页音频与文稿定位
  await page.evaluate(
    (hash) => {
      location.hash = hash
    },
    `#/runs/${archiveField('m4')}/videos/${archiveField('m4Video3')}`,
  )
  await expect(page.getByText(archiveField('thirdTitlePrefix')).first()).toBeVisible()
  await page.getByRole('button', { name: /^文稿/ }).click()
  await page.waitForFunction(
    () => {
      const el = document.querySelector('audio')
      return Boolean(el && el.readyState >= 1 && el.duration > 0)
    },
    null,
    { timeout: 15000 },
  )
  await page.locator('.transcript-row').first().click()
  await expect(audio).toHaveAttribute('src', /audio\?page=1/)
  await expect.poll(audioTime).toBeGreaterThan(0)

  await open(`/runs/${archiveField('m4')}/report`, '全站排行榜研究报告')
  await expect(page.getByText('bili-radar 分析报告').first()).toBeVisible()

  // 刷新保持路由与登录态
  await page.reload()
  await expect(page.getByText('全站排行榜研究报告').first()).toBeVisible()
})
