import type { RunSummary } from './api'

export const METRIC_LABELS: Record<string, { label: string; help: string }> = {
  a1: { label: '基础信息', help: '标题、作者、播放量等基础字段是否完整。' },
  a2: { label: '互动信号', help: '点赞、评论、弹幕等互动数据是否可用于判断传播表现。' },
  a3: { label: '内容结构', help: '视频分段与内容结构是否可识别。' },
  a4: { label: '证据回查', help: '关键结论是否能回查到文稿或元数据中的原始依据。' },
  a8: { label: '可用文稿', help: '视频是否已有可用文稿，供后续证据核验。' },
  a8l: { label: '语言复核', help: '对语言与技术类样本进行人工复核后的质量结果。' },
}

export const STAGE_LABELS: Record<string, string> = {
  discover: '发现候选',
  fetch: '采集数据',
  transcribe: '生成文稿',
  analyze_jobs: '生成任务书',
  analyze_collect: '收集校验',
  report: '生成报告',
}

export type Guide = {
  label: string
  tone: 'good' | 'warn' | 'bad' | 'muted'
  desc: string
  nextLabel: string
  nextTo: string
}

export function runTitle(run: RunSummary): string {
  if (run.mode === 'keyword') return String(run.query.keyword || '关键词研究')
  const rid = Number((run.query as Record<string, unknown>).rid)
  return rid === 0 ? '全站排行榜研究' : `分区排行榜研究（rid=${Number.isFinite(rid) ? rid : '—'}）`
}

export function workflowGuide(run: RunSummary): Guide {
  const videos = Number(run.counts.videos || run.metrics.videos || 0)
  const accepted = Number(run.counts.accepted || 0)
  const pending = Number(run.counts.pending || 0)
  const base = `/runs/${run.run_id}`
  if (!videos) {
    return {
      label: '尚无视频',
      tone: 'warn',
      desc: '这次研究还没有可分析的视频，请检查创建参数或重新创建研究。',
      nextLabel: '查看任务',
      nextTo: '/',
    }
  }
  if (pending > 0 || accepted < videos) {
    return {
      label: '等待分析',
      tone: 'warn',
      desc:
        accepted < videos
          ? `还有 ${Math.max(videos - accepted, 0)} 条视频没有完成证据分析。`
          : '还有视频需要继续分析。',
      nextLabel: '去 Agent 交接',
      nextTo: `${base}/agent`,
    }
  }
  if (run.has_report && run.report_valid) {
    return {
      label: '报告已生成',
      tone: 'good',
      desc: '分析结果和报告都已就绪，可以查看结论或继续做选题整理。',
      nextLabel: '查看报告',
      nextTo: `${base}/report`,
    }
  }
  if (run.has_report) {
    return {
      label: '报告需更新',
      tone: 'warn',
      desc: '分析已经完成，但当前报告不属于最新批次，需要重新生成。',
      nextLabel: '更新报告',
      nextTo: `${base}/agent`,
    }
  }
  return {
    label: '可生成报告',
    tone: 'warn',
    desc: '分析已经完成，下一步生成报告并导出选题清单。',
    nextLabel: '生成报告',
    nextTo: `${base}/agent`,
  }
}

export function runSteps(
  run: RunSummary,
): Array<{ key: string; label: string; state: 'done' | 'current' | 'todo' }> {
  const videos = Number(run.counts.videos || run.metrics.videos || 0)
  const accepted = Number(run.counts.accepted || 0)
  return [
    { key: 'discover', label: '发现候选', state: videos ? 'done' : 'current' },
    { key: 'fetch', label: '采集数据', state: videos ? 'done' : 'todo' },
    {
      key: 'transcribe',
      label: '生成文稿',
      state:
        videos && (run.metrics.a8 >= videos || accepted >= videos)
          ? 'done'
          : videos
            ? 'current'
            : 'todo',
    },
    {
      key: 'analyze',
      label: '证据分析',
      state: videos && accepted >= videos ? 'done' : videos ? 'current' : 'todo',
    },
    {
      key: 'report',
      label: '报告与选题',
      state: run.has_report && run.report_valid ? 'done' : knownSigned(run) ? 'current' : 'todo',
    },
  ]
}

function knownSigned(run: RunSummary): boolean {
  return Number(run.counts.accepted || 0) > 0 || Boolean(run.has_report)
}

export function formatDateTime(value: string | undefined | null): string {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function statusToneClass(tone: Guide['tone']): string {
  return tone === 'good' ? 'good' : tone === 'bad' ? 'bad' : tone === 'warn' ? 'warn' : ''
}
