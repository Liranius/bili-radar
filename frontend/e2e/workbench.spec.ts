import { test, expect, token } from './fixtures'

test.use({ suite: 'sample' })
for (const width of [390, 1440]) {
  test('打开工作台与键盘操作 ' + width, async ({ page, server }) => {
    await page.setViewportSize({ width, height: 844 })
    await page.goto(server.base + '/?token=' + token)
    const help = page.getByRole('button', { name: '使用说明' })
    await expect(page.getByRole('heading', { name: '从选题到报告' })).toBeVisible()
    await help.focus()
    await page.keyboard.press('Enter')
    const dialog = page.getByRole('dialog', { name: '这个工作台怎么用' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByRole('button', { name: '关闭' })).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await expect(help).toBeFocused()
    await page.getByRole('textbox', { name: '研究关键词' }).press('Enter')
    await expect(page.getByRole('alert')).toHaveText('请输入关键词')
    await expect(page.getByRole('link', { name: '查看运行' })).toBeVisible()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    )
    await page.getByRole('link', { name: '查看运行' }).click()
    await expect(page.getByRole('link', { name: '测试视频一' })).toBeVisible()
    await page.getByRole('link', { name: '测试视频一' }).click()
    await expect(page.getByRole('heading', { name: '测试视频一' })).toBeVisible()
    await page.getByRole('button', { name: /^证据/ }).click()
    await expect(page.getByText('测试标题一')).toBeVisible()
  })
}
