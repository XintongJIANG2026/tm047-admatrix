import type { Filters } from './models'

export type ReviewNoteStatus = 'open' | 'waiting' | 'documented'
export type ReviewNoteFields = { status: ReviewNoteStatus; explanation: string; nextStep: string; outcome: string; evidenceNote: string; owner: string; dueDate: string }
export type ReviewNoteTargetInput = { kind: 'manual'; title: string } | { kind: 'diagnostic'; findingId: string } | { kind: 'source'; periodStart: string; periodEnd: string; tool: string }
export type ReviewNoteRequest = { target: ReviewNoteTargetInput; title: string; contextNote?: string }
export type ReviewNoteSeed = ReviewNoteRequest & { key: number; rootId: string; source: string; scope: Record<string, string> }
export type ReviewNote = {
  id: string; revision: number; createdAt: string; updatedAt: string
  context: { datasetId: string; source: string; scope: Record<string, string>; dateRange: string[] }
  target: { kind: string; key: string; title: string; description: string; sourceRows: number[]; periodStart?: string; periodEnd?: string; tool?: string }
  fields: ReviewNoteFields; currentVersion: boolean; inCurrentScope: boolean
}
export type ReviewNotesData = { datasetId: string; source: string; scope: Record<string, string>; items: ReviewNote[]; counts: { currentScope: number; currentVersion: number; otherVersions: number; total: number }; storage: 'local_private'; maxItems: number }
export type ReviewNoteEditor = { id: string | null; revision: number | null; requestId: string | null; target: ReviewNoteTargetInput; title: string; contextNote: string; note: ReviewNote | null; fields: ReviewNoteFields; baseline: string }
export const reviewStatusLabels: Record<ReviewNoteStatus, string> = { open: '待核对', waiting: '待补材料', documented: '已记录结论' }
export const blankReviewFields = (): ReviewNoteFields => ({ status: 'open', explanation: '', nextStep: '', outcome: '', evidenceNote: '', owner: '', dueDate: '' })
export const reviewScopeKey = (scope: Record<string, string>) => JSON.stringify(Object.entries(scope).filter(([, value]) => value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0))
export const reviewContextKey = (rootId: string, source: string, filters: Filters) => JSON.stringify([rootId, source, reviewScopeKey(filters)])
export const reviewEditorSignature = (editor: Pick<ReviewNoteEditor, 'target' | 'title' | 'fields'>) => JSON.stringify([editor.target.kind === 'manual' ? editor.title : editor.target, editor.fields])
export const reviewEditorDirty = (editor: ReviewNoteEditor | null) => !!editor && reviewEditorSignature(editor) !== editor.baseline
export const reviewScopeLabel = (scope: Record<string, string>) => [scope.start || scope.end ? `${scope.start || '开始不限'} — ${scope.end || '结束不限'}` : '', scope.channel, scope.product].filter(Boolean).join(' · ') || '全部范围'

// Unsaved text stays in this App instance only. Saved records are handled by the private API.
export class ReviewNotesSession {
  private readonly drafts = new Map<string, string>()
  get(context: string): ReviewNoteEditor | null {
    const entry = this.drafts.get(context)
    if (!entry) return null
    this.drafts.delete(context); this.drafts.set(context, entry)
    return JSON.parse(entry) as ReviewNoteEditor
  }
  set(context: string, draft: ReviewNoteEditor | null): boolean {
    if (!draft) { this.drafts.delete(context); return true }
    const entry = JSON.stringify(draft)
    this.drafts.delete(context)
    if (entry.length + context.length > 131_072) return false
    while (this.drafts.size >= 8) this.drafts.delete(this.drafts.keys().next().value!)
    this.drafts.set(context, entry)
    return true
  }
}

export class ReviewNotesError extends Error {
  constructor(message: string, readonly status: number, readonly category: string) { super(message) }
}
const isAbortError = (reason: unknown) => !!reason && typeof reason === 'object' && 'name' in reason && reason.name === 'AbortError'
export function shouldVerifyReviewSaveError(reason: unknown): boolean {
  if (isAbortError(reason)) return false
  if (!(reason instanceof ReviewNotesError)) return true
  if (reason.status >= 400 && reason.status < 500) return false
  return reason.status === 0 || reason.status >= 500 || ['network_error', 'invalid_response', 'unavailable'].includes(reason.category)
}
export async function reviewNotesRequest<T>(url: string, options?: RequestInit): Promise<T> {
  let response: Response
  try { response = await fetch(url, options) } catch (reason) {
    if (isAbortError(reason)) throw reason
    throw new ReviewNotesError(options?.method?.toUpperCase() === 'POST' ? '保存连接中断，结果尚未确认，请重读后核对。' : '本机记录暂时未连通，请保留文字后重读。', 0, 'network_error')
  }
  if (!(response.headers.get('content-type') || '').includes('application/json')) throw new ReviewNotesError('本机核对记录服务暂时不可用，请稍后重读。', response.status, 'unavailable')
  let value
  try { value = await response.json() } catch (reason) {
    if (isAbortError(reason)) throw reason
    throw new ReviewNotesError('本机核对记录响应暂不可读，请保留文字后重读。', response.status, 'invalid_response')
  }
  if (!response.ok) throw new ReviewNotesError(typeof value.error === 'string' ? value.error : '核对记录未保存，请保留文字后重试。', response.status, typeof value.category === 'string' ? value.category : 'request_failed')
  return value as T
}
