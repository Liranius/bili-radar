import { describe, expect, it } from 'vitest'

import { a8lLabel, fmtDuration, type RunSummary } from '../api'
import { runTitle, workflowGuide, runSteps, formatDateTime } from '../ui'

const sample: RunSummary = {
  run_id: 'sample',
  mode: 'keyword',
  workflow: '',
  query: { keyword: '测试' },
  coverage: {},
  counts: { videos: 2, accepted: 2 },
  metrics: {
    videos: 2,
    a1: 2,
    a2: 2,
    a3: 1,
    a3_total: 2,
    a4: 2,
    a8: 2,
    a8l: { status: 'not_integrated', applicable: true },
  },
  has_report: false,
  report_valid: false,
  report_reason: '',
  stages: {},
  snapshot_at: '',
  created_at: '',
}
describe('研究流程', () => {
  it('空快照引导用户重新建任务', () => {
    const run = { ...sample, counts: {}, metrics: { ...sample.metrics, videos: 0 } }
    expect(workflowGuide(run).nextTo).toBe('/')
    expect(runSteps(run)[0]?.state).toBe('current')
  })
  it('待分析的条目优先于既有报告', () => {
    expect(
      workflowGuide({
        ...sample,
        counts: { videos: 2, accepted: 1, pending: 1 },
        has_report: true,
        report_valid: true,
      }).nextTo,
    ).toBe('/runs/sample/agent')
  })
  it('区分可生成、过期和当前报告', () => {
    expect(workflowGuide(sample).label).toBe('可生成报告')
    expect(workflowGuide({ ...sample, has_report: true }).label).toBe('报告需更新')
    const run = { ...sample, has_report: true, report_valid: true }
    expect(workflowGuide(run).nextTo).toBe('/runs/sample/report')
    expect(runSteps(run).every((step) => step.state === 'done')).toBe(true)
  })
  it('区分分区榜单和全站榜单', () => {
    expect(runTitle(sample)).toBe('测试')
    expect(runTitle({ ...sample, mode: 'ranking', query: { rid: 0 } })).toBe('全站排行榜研究')
    expect(runTitle({ ...sample, mode: 'ranking', query: { rid: 36 } })).toContain('rid=36')
  })
  it('复核分数为零也要显示', () => {
    expect(a8lLabel(sample)).toBe('待复核')
    expect(
      a8lLabel({
        ...sample,
        metrics: {
          ...sample.metrics,
          a8l: { applicable: true, status: 'fail', numerator: 0, denominator: 5 },
        },
      }),
    ).toBe('0/5')
  })
  it('保留无效日期并处理时长边界', () => {
    expect(formatDateTime('invalid')).toBe('invalid')
    expect(fmtDuration(-1)).toBe('0:00')
    expect(fmtDuration(59.9)).toBe('1:00')
  })
})
