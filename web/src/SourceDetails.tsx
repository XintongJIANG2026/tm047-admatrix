import { ArrowUpRight, CalendarDays, Database, Info } from 'lucide-react'
import type { Summary } from './App'
import { sourceLabel } from './models'

export const isSnapshot = (summary: Summary | null | undefined) => summary?.source === 'feishu_snapshot'
export const isWeekly = (summary: Summary | null | undefined) => summary?.provenance?.granularity === 'weekly'
export const revenueName = (summary: Summary | null | undefined) => summary?.provenance?.revenueLabel || '归因成交金额'
export const sourceName = sourceLabel
export const budgetUnavailable = (summary: Summary | null | undefined) => isSnapshot(summary) || summary?.capabilities?.optimize === false
export const snapshotBudgetReason = '当前是周报快照，缺少日级投放明细，带搜归因窗口尚未确认，预算试算暂不可用。'
const metricNames: Record<string, string> = { revenue: '成交金额（部分周期）', orders: '订单数', clicks: '点击数', impressions: '曝光数', daily: '日级明细', attributionWindow: '归因窗口' }
const captureTime = (value?: string) => { if (!value) return '未记录'; const date = new Date(value); return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false, timeZoneName: 'short' }) }
const precisionText = (value: unknown) => value === 'display_rounded' ? '源表显示精度约数' : typeof value === 'string' || typeof value === 'number' ? String(value) : value && typeof value === 'object' ? Object.entries(value).map(([key, item]) => `${key}: ${String(item)}`).join(' · ') : '以原表展示精度为准'

export default function SourceDetails({ summary, compact = false }: { summary: Summary; compact?: boolean }) {
  const p = summary.provenance
  if (!p || !isSnapshot(summary)) return null
  const originalLink = p.url && p.url.startsWith('https://') ? <a href={p.url} target="_blank" rel="noreferrer">{compact ? '查看原表' : p.title || '查看来源原表'}<ArrowUpRight size={13} /></a> : <span>{p.title || '来源原表'}</span>
  if (compact) return <section className="snapshot-context" aria-label="周报快照来源"><span><Database size={13} /><strong>周报原周期</strong>{originalLink}</span><span><CalendarDays size={12} />采集于 {captureTime(p.capturedAt)}</span><span>{precisionText(p.precision)}</span></section>
  return <section className="panel snapshot-provenance" aria-label="快照来源与完整性"><div className="snapshot-heading"><h2>来源原表与采集证据</h2><span className="source-pill imported"><i />{sourceName(summary)}</span></div><div className="snapshot-original">{originalLink}</div><dl className="snapshot-facts"><div><dt>采集时间</dt><dd>{captureTime(p.capturedAt)}</dd></div><div><dt>数据粒度</dt><dd>{isWeekly(summary) ? '周报 · 按原周期保留' : p.granularity}</dd></div><div><dt>展示精度</dt><dd>{precisionText(p.precision)}</dd></div></dl>{p.coverageNote && <p className="snapshot-coverage"><Info size={14} />{p.coverageNote}</p>}{p.missingMetrics?.length > 0 && <p className="snapshot-missing">未提供或不完整：{p.missingMetrics.map(metric => metricNames[metric] || metric).join('、')}。缺失值保持未知。</p>}<p className="snapshot-currency">金额与曝光按源表显示值转换，属于近似值；带搜归因窗口未确认。顶部刷新仅重读本地视图。</p>{p.rawFileSha256 && <details className="snapshot-evidence"><summary>查看快照校验证据</summary><span>SHA-256</span><code>{p.rawFileSha256}</code></details>}</section>
}
