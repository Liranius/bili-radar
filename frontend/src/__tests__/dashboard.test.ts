// @vitest-environment jsdom
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'

import Dashboard from '../views/Dashboard.vue'

afterEach(() => vi.unstubAllGlobals())

it('加载失败后可以重试并显示空列表', async () => {
  const request = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json({ detail: '读取失败' }, { status: 503 }))
    .mockResolvedValueOnce(
      Response.json({ runs: [], budget: { used: 0, daily_limit: 300, remaining: 300 } }),
    )
    .mockResolvedValueOnce(Response.json({ tasks: [] }))
  vi.stubGlobal('fetch', request)
  const wrapper = mount(Dashboard, { global: { stubs: { RouterLink: true } } })
  await flushPromises()
  expect(wrapper.get('.error').text()).toContain('读取失败')
  await wrapper.get('.error button').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('还没有研究运行')
  await wrapper.get('input[aria-label="研究关键词"]').trigger('keyup.enter')
  expect(wrapper.get('[role="alert"]').text()).toBe('请输入关键词')
  expect(request).toHaveBeenCalledTimes(3)
  wrapper.unmount()
})
