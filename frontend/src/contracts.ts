import type { VideoRow } from './api'

export interface A8L {
  applicable: boolean
  status: string
  message?: string
  numerator?: number
  denominator?: number
  counts?: Record<string, number>
  ratio?: number
  target?: number
  reasons?: string[]
}
interface Span {
  start_s: number
  end_s: number
}
export interface ListenWindow extends Span {
  label: string
}
export interface Clip extends Span {
  id: string
  page: number
  result: string
  note?: string
}
export interface Correction extends Span {
  page: number
  asr: string
  corrected: string
  basis: string
}
interface Review {
  bvid: string
  title: string
  rank: number
  language_stale: boolean
  quality_stale: boolean
  quality_current_status: string
  language?: {
    revision: number
    page: number
    classification: string
    windows: ListenWindow[]
    basis: string
    language_span?: number[]
  }
  quality?: {
    revision: number
    status: string
    quality_effective: boolean
    basis: string
    corrections: Correction[]
    clips: Clip[]
  }
}
export interface Reviews {
  run_id: string
  reviews: Review[]
  a8l: A8L
}
export interface Segment {
  page: number
  start: number
  end: number
  text: string
}
interface Anchor {
  page: number
  start_s: number
  end_s?: number
}
export interface Evidence {
  id: string
  source: string
  sent_text: string
  original_text?: string
  time_anchor?: Anchor
  time_s?: number
  start_s?: number
  page?: number
}
interface Highlight {
  evidence_id: string
  quote: string
  why: string
  verification: string
  claim_type: string
  time_anchor?: Anchor
}
export interface VideoDetail {
  video: Pick<
    VideoRow,
    'bvid' | 'rank' | 'title' | 'author' | 'duration_s' | 'play' | 'like' | 'cover_url'
  > & { partition: string; pubdate: string; url: string }
  transcript: { segments: Segment[]; pages: { page: number; duration_s: number }[] }
  audio: { pages: { page: number; duration_s?: number; url: string }[] }
  review?: Review
  degraded: string[]
  evidence: Evidence[]
  analysis: {
    hook?: Pick<Highlight, 'quote' | 'why' | 'evidence_id'>
    scores?: Record<string, number>
    highlights: Highlight[]
    structure: (Anchor & { role: string; summary: string })[]
  } | null
}
export interface AgentStatus {
  state: string
  jobs: {
    count: number
    directory: string
    items: { bvid: string; evidence: number; chars: number }[]
  }
  outputs: { count: number; missing: string[] }
  rejected: { count: number; items: { bvid: string; data: { issues?: { message: string }[] } }[] }
  foreign_rejected?: { count: number }
  summary?: { accepted: number; insufficient: number; failed_claims: number }
  analysis_count: number
  q13_skipped?: { bvid: string; reason: string }[]
  curation: Record<string, { status: string; note: string; revision: number }>
}
