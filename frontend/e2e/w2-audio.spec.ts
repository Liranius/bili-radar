import { test, expect, token } from './fixtures'
test.use({ suite: 'audio' })

test('分 P 音频与无锚点证据', async ({ page, server }) => {
  const { base } = server
  const runId = 'mock-run'
  const bvid = 'BVmock000001'

  const detail = {
    run_id: runId,
    video: {
      bvid,
      rank: 1,
      title: 'P1/P2 音频定位测试',
      author: 'test',
      duration_s: 600,
      play: 0,
      like: 0,
      pubdate: '',
      url: '',
      partition: '',
      cover_url: '',
    },
    transcript: {
      state: 'ok',
      chars: 20,
      coverage: 0.5,
      pages: [
        { page: 1, duration_s: 300 },
        { page: 2, duration_s: 300 },
      ],
      segments: [
        { page: 1, start: 0.5, end: 2, text: 'P1 开头' },
        { page: 2, start: 12, end: 15, text: 'P2 十二秒' },
      ],
    },
    analysis: null,
    analysis_state: 'not_analyzed',
    schema_valid: null,
    evidence: [
      {
        id: 'E3',
        source: 'danmaku',
        time_s: 0.8,
        sent_text: '弹幕锚点',
        original_text: '弹幕锚点',
      },
      { id: 'E4', source: 'title', sent_text: '无时间锚点' },
    ],
    review: { language: null, quality: null, status: 'pending' },
    audio: {
      pages: [
        { page: 1, url: `/api/runs/${runId}/videos/${bvid}/audio?page=1` },
        { page: 2, url: `/api/runs/${runId}/videos/${bvid}/audio?page=2` },
      ],
    },
    degraded: [],
  }

  await page.route(`**/api/runs/${runId}/videos/${bvid}`, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(detail),
    }),
  )

  await page.goto(`${base}/?token=${encodeURIComponent(token)}#/runs/${runId}/videos/${bvid}`)
  await expect(page.getByText('P1/P2 音频定位测试').first()).toBeVisible()
  await page.getByRole('button', { name: /^文稿/ }).click()
  await page.waitForFunction(
    () => {
      const el = document.querySelector('audio')
      return Boolean(el && el.readyState >= 1)
    },
    null,
    { timeout: 10000 },
  )
  await page.getByRole('button', { name: /P2 十二秒/ }).click()
  await page.waitForFunction(
    () => {
      const el = document.querySelector('audio')
      return Boolean(el && el.getAttribute('src')?.includes('page=2') && el.currentTime >= 11)
    },
    null,
    { timeout: 10000 },
  )

  await page.getByRole('button', { name: /^证据/ }).click()
  await page.getByText('弹幕锚点').click()
  await page.waitForFunction(
    () => {
      const el = document.querySelector('audio')
      return Boolean(
        el &&
        el.getAttribute('src')?.includes('page=1') &&
        el.currentTime >= 0.7 &&
        el.currentTime < 1.5,
      )
    },
    null,
    { timeout: 10000 },
  )

  // 无时间锚点的证据不允许改变播放位置
  await page
    .locator('audio')
    .first()
    .evaluate((el) => (el as HTMLAudioElement).pause())
  const before = await page
    .locator('audio')
    .first()
    .evaluate((el) => (el as HTMLAudioElement).currentTime)
  await page.getByText('无时间锚点').click()
  await expect(page.locator('audio').first()).toHaveJSProperty('paused', true)
  const after = await page
    .locator('audio')
    .first()
    .evaluate((el) => (el as HTMLAudioElement).currentTime)
  expect(Math.abs(after - before)).toBeLessThanOrEqual(0.05)
})
