import type { A8L } from './contracts'
export type RunSummary = {
  run_id: string
  mode: 'ranking' | 'keyword'
  workflow: string
  query: Record<string, unknown> & { keyword?: string; rid?: number }
  coverage: Record<string, number | boolean | string>
  counts: Record<string, number>
  metrics: {
    a1: number
    a2: number
    a3: number
    a3_total: number
    a4: number
    a8: number
    videos: number
    a8l: A8L
  }
  has_report: boolean
  report_valid: boolean
  report_reason: string
  stages: Record<string, { status?: string }>
  snapshot_at: string
  created_at: string
}

export type VideoRow = {
  bvid: string
  rank: number
  title: string
  author: string
  duration_s: number
  play: number
  like: number
  cover_url: string
  transcript_state: string
  transcript_chars: number
  transcript_coverage: number
  analysis: boolean
  analysis_state: 'not_analyzed' | 'valid' | 'invalid'
  schema_valid: boolean | null
  evidence_level: string
  title_claims: number
  non_title_claims: number
  review_status: string
  degraded: string[]
}

export type TaskSummary = {
  task_id: string
  run_id: string
  type: string
  status: string
  phase: string
  progress: number
  params: Record<string, unknown>
  result: {
    selected?: number
    status?: string
    fetch?: { count: number; material_count?: number }
    transcribe?: { usable?: number }
    requests?: number
    degraded?: string[]
  }
  error: string
  created_at: string
  started_at?: string
  ended_at?: string
}

export const tokenState = { token: '' }

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    ...(init.headers as Record<string, string> | undefined),
  }
  if (tokenState.token) headers['X-Bili-Radar-Token'] = tokenState.token
  if (init.body && !headers['Content-Type']) headers['Content-Type'] = 'application/json'
  const response = await fetch(path, { ...init, credentials: 'include', headers })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const message = data?.error?.message || data?.detail || `请求失败（${response.status}）`
    throw new Error(String(message))
  }
  return data as T
}

export async function initSession(): Promise<void> {
  const params = new URLSearchParams(location.search)
  const token = params.get('token') || ''
  tokenState.token = token
  const query = token ? `?token=${encodeURIComponent(token)}` : ''
  await api(`/api/session${query}`)
  if (token) {
    params.delete('token')
    const search = params.toString()
    history.replaceState(
      {},
      '',
      `${location.pathname}${search ? `?${search}` : ''}${location.hash}`,
    )
  }
}

export function fmtNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return new Intl.NumberFormat('zh-CN').format(value)
}

export function a8lLabel(run: RunSummary): string {
  const value = run.metrics?.a8l
  if (!value || value.status === 'not_applicable' || !value.applicable) return '不适用'
  if (value.status === 'not_integrated') return '待复核'
  if (value.numerator !== undefined && value.denominator !== undefined) {
    return `${value.numerator}/${value.denominator}`
  }
  return value.status
}

export function fmtDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds || 0))
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}
