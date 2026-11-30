import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowDown, ArrowDownToLine, ArrowRight, ArrowUp, ArrowUpDown, CalendarDays, Check, ChevronDown, Database, Filter, FlaskConical, RotateCcw, Search, SlidersHorizontal, X } from 'lucide-react'
import type { Metrics, Summary } from './App'
import { budgetUnavailable, isSnapshot, isWeekly, revenueName, snapshotBudgetReason } from './SourceDetails'

export type Filters = { start: string; end: string; channel: string; product: string }
export type MatrixRow = Metrics & { key: string; label: string; dimension: 'channel' | 'product' | 'date' | 'period'; period_start?: string; period_end?: string; ctr: number | null; cvr: number | null; cpc: number | null; share: number | null }
type Props = { summary: Summary; loading: boolean; onRow: (row: MatrixRow) => void; onBudget: () => void; onAsk: (q: string) => void }
export const blankFilters: Filters = { start: '', end: '', channel: '', product: '' }
export const filterQuery = (filters: Filters) => { const query = new URLSearchParams(); Object.entries(filters).forEach(([key, value]) => { if (value) query.set(key, value) }); return query.toString() }
const amount = (n: number | null | undefined, decimals = 0, currencyKnown = true) => n == null ? '—' : `${currencyKnown ? '¥' : ''}${new Intl.NumberFormat('zh-CN', { maximumFractionDigits: decimals, minimumFractionDigits: decimals }).format(n)}`
const number = (n: number | null | undefined) => n == null ? '—' : new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 0 }).format(n)
const decimal = (n: number | null | undefined) => n == null ? '—' : n.toFixed(2)
const percent = (n: number | null | undefined) => n == null ? '—' : `${(n * 100).toFixed(2)}%`
export const ratio = (a: number | null | undefined, b: number | null | undefined) => a == null || b == null || b <= 0 ? null : a / b
const chartColors = ['#2979f0', '#439c91', '#9b85cb', '#ca9b61', '#6e88a9', '#b7778c']

function MetricValue({ value, kind = 'number', currencyKnown, approximate = false }: { value: number | null; kind?: 'money' | 'price' | 'number' | 'rate' | 'percent'; currencyKnown: boolean; approximate?: boolean }) {
  const displayed = value
  return <>{approximate && displayed != null && '≈'}{kind === 'money' ? amount(displayed, 0, currencyKnown) : kind === 'price' ? amount(displayed, 2, currencyKnown) : kind === 'percent' ? percent(displayed) : kind === 'rate' ? decimal(displayed) : number(displayed)}</>
}

export function GlobalFilters({ filters, catalog, onChange, loading }: { filters: Filters; catalog: Summary | null; onChange: (filters: Filters) => void; loading: boolean }) {
  const active = Object.values(filters).filter(Boolean).length
  function preset(days: number | null) {
    if (!catalog?.dateRange?.length || days === null) { onChange({ ...filters, start: '', end: '' }); return }
    const end = catalog.dateRange[1]
    const d = new Date(`${end}T12:00:00Z`); d.setUTCDate(d.getUTCDate() - days + 1)
    const start = d.toISOString().slice(0, 10)
    onChange({ ...filters, start: start < catalog.dateRange[0] ? catalog.dateRange[0] : start, end })
  }
  return <section className="global-filters glass" aria-label="全局数据筛选"><div className="filter-date"><CalendarDays size={14} /><label className="visually-hidden" htmlFor="filter-start">开始日期</label><input id="filter-start" type="date" value={filters.start || catalog?.dateRange[0] || ''} max={filters.end || catalog?.dateRange[1] || undefined} min={catalog?.dateRange[0] || undefined} onChange={e => onChange({ ...filters, start: e.target.value })} /><span>—</span><label className="visually-hidden" htmlFor="filter-end">结束日期</label><input id="filter-end" type="date" value={filters.end || catalog?.dateRange[1] || ''} min={filters.start || catalog?.dateRange[0] || undefined} max={catalog?.dateRange[1] || undefined} onChange={e => onChange({ ...filters, end: e.target.value })} /></div><div className="date-presets"><button onClick={() => preset(7)}>近7天</button><button onClick={() => preset(30)}>近30天</button><button className={!filters.start && !filters.end ? 'chosen' : ''} onClick={() => preset(null)}>全部</button></div><span className="filter-divider" /><label className="filter-select"><span>渠道</span><select aria-label="全局渠道筛选" value={filters.channel} onChange={e => onChange({ ...filters, channel: e.target.value })}><option value="">全部渠道</option>{catalog?.channels.map(c => <option key={c.channel} value={c.channel}>{c.channel}</option>)}</select><ChevronDown size={12} /></label><label className="filter-select product-filter"><span>商品</span><select aria-label="全局商品筛选" value={filters.product} onChange={e => onChange({ ...filters, product: e.target.value })}><option value="">全部商品</option>{catalog?.products.map(p => <option key={p.product} value={p.product}>{p.product}</option>)}</select><ChevronDown size={12} /></label><div className="filter-trailing">{loading ? <span className="filter-updating"><i />更新中</span> : <span className="filter-scope"><Filter size={12} />{isWeekly(catalog) ? '原周期筛选' : catalog?.contract?.confirmed ? '全局生效' : '口径待确认'}</span>}<button className="filter-reset" aria-label="重置所有筛选" title="重置所有筛选" disabled={!active} onClick={() => onChange(blankFilters)}><RotateCcw size={13} /></button></div></section>
}

type TrendPoint = Metrics & { key: string; label: string; shortLabel: string }
function Trend({ series, weekly, currencyKnown, revenueLabel, approximate }: { series: TrendPoint[]; weekly: boolean; currencyKnown: boolean; revenueLabel: string; approximate: boolean }) {
  const currency = (n: number | null | undefined) => `${approximate && n != null ? '≈' : ''}${amount(n, 0, currencyKnown)}`
  const [hover, setHover] = useState<number | null>(null)
  const [showRevenue, setShowRevenue] = useState(true)
  const [showSpend, setShowSpend] = useState(true)
  const chartRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(720)
  useEffect(() => { const element = chartRef.current; if (!element) return; const observer = new ResizeObserver(entries => setWidth(Math.max(280, entries[0].contentRect.width))); observer.observe(element); return () => observer.disconnect() }, [])
  useEffect(() => setHover(null), [series])
  const height = 180, left = 48, right = 18, top = 19, bottom = 27
  const values = series.flatMap(d => [showRevenue ? d.revenue : null, showSpend ? d.spend : null]).filter((v): v is number => v != null)
  const dataMaximum = Math.max(...values, 0)
  const maximum = dataMaximum > 0 ? dataMaximum * 1.12 : 1
  const tickFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: Math.min(20, Math.max(0, -Math.floor(Math.log10(maximum / 3)))) })
  const x = (i: number) => series.length === 1 ? width / 2 : left + i * (width - left - right) / Math.max(1, series.length - 1)
  const y = (v: number) => height - bottom - v / maximum * (height - bottom - top)
  const path = (field: 'spend' | 'revenue') => { let connected = false; return series.map((d, i) => { const value = d[field]; if (value == null) { connected = false; return '' } const point = `${connected ? 'L' : 'M'} ${x(i)} ${y(value)}`; connected = true; return point }).join(' ') }
  const active = hover == null ? null : series[hover]
  return <section className="analysis-panel trend-analysis">
    <div className="analysis-panel-heading"><h2>{weekly ? '每周投放趋势' : '每日投放趋势'}</h2><div className="chart-legend-controls"><button title={revenueLabel} aria-pressed={showRevenue} className={showRevenue ? '' : 'muted-line'} onClick={() => { if (showSpend || !showRevenue) setShowRevenue(!showRevenue) }}><i className="revenue-dot" />{revenueLabel}</button><button aria-pressed={showSpend} className={showSpend ? '' : 'muted-line'} onClick={() => { if (showRevenue || !showSpend) setShowSpend(!showSpend) }}><i className="spend-dot" />广告花费</button></div><span>{currencyKnown ? `CNY 元 / ${weekly ? '原周期' : '日'}` : '金额单位待确认'}</span></div>
    <div ref={chartRef} className="compact-chart">{weekly && series.length === 1 && <div className="single-period-state"><strong>{series[0].label}</strong><div><span>广告花费<b>{currency(series[0].spend)}</b></span><span>{revenueLabel}<b>{currency(series[0].revenue)}</b>{series[0].revenue == null && series[0].knownRevenue != null && <small>已披露小计 {currency(series[0].knownRevenue)}，整体未知</small>}</span></div><p>当前只有一个完整原周期，周间趋势待更多同口径记录后比较。</p></div>}{series.length > 0 && !(weekly && series.length === 1) && <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`当前筛选范围按${weekly ? '原周报周期' : '每日'}统计的花费与成交趋势，缺失值断线`} onMouseLeave={() => setHover(null)}>
      {[0, 1, 2, 3].map(i => <g key={i}><line x1={left} x2={width - right} y1={y(maximum * i / 3)} y2={y(maximum * i / 3)} stroke="#e2e8f0" strokeDasharray={i ? '3 4' : ''} /><text x={left - 9} y={y(maximum * i / 3) + 3} textAnchor="end">{maximum * i / 3 >= 10000 ? `${(maximum * i / 30000).toFixed(1)}万` : tickFormat.format(maximum * i / 3)}</text></g>)}
      {showRevenue && <path className="trend-line revenue" d={path('revenue')} fill="none" stroke="#347df0" strokeWidth="2.2" strokeLinejoin="round" strokeLinecap="round" />}{showSpend && <path className="trend-line spend" d={path('spend')} fill="none" stroke="#64748b" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round" />}
      {series.map((d, i) => <g key={d.key} onMouseEnter={() => setHover(i)}><rect x={x(i) - (width - left - right) / Math.max(1, series.length - 1) / 2} y={top} width={(width - left - right) / Math.max(1, series.length - 1)} height={height - bottom - top} fill="transparent" /><title>{d.label}</title>{(i % Math.max(1, Math.ceil(series.length / 5)) === 0 || i === series.length - 1) && <text x={x(i)} y={height - 5} textAnchor="middle">{d.shortLabel}</text>}{showRevenue && d.revenue != null && <circle cx={x(i)} cy={y(d.revenue)} r="2.5" fill="#347df0" />}{showSpend && <circle cx={x(i)} cy={y(d.spend)} r="2.5" fill="#64748b" />}</g>)}
      {active && hover != null && <g pointerEvents="none"><line x1={x(hover)} x2={x(hover)} y1={top} y2={height - bottom} stroke="#a9bfe0" strokeDasharray="3 3" />{showRevenue && active.revenue != null && <circle cx={x(hover)} cy={y(active.revenue)} r="3.5" fill="#347df0" stroke="white" strokeWidth="2" />}{showSpend && <circle cx={x(hover)} cy={y(active.spend)} r="3.5" fill="#64748b" stroke="white" strokeWidth="2" />}</g>}
    </svg>}{active && !(weekly && series.length === 1) && <div className="compact-chart-tooltip"><strong>{active.label}</strong><span>花费 {currency(active.spend)}</span><span>{revenueLabel} {currency(active.revenue)}</span></div>}{!series.length && <div className="chart-empty">当前筛选范围没有{weekly ? '原周期' : '每日'}记录</div>}</div>
    <div className="analysis-panel-footer">{series.length} 个有记录{weekly ? '周期' : '日期'}<span>{weekly ? series.length === 1 ? '保留原周期 · 未拆成每日' : '保留原周期 · 缺失成交不连线 · 悬停查看原值' : '点击图例切换指标 · 悬停查看当日数值'}</span></div>
  </section>
}

function Efficiency({ channels, overall, onRow, sourceReported }: { channels: MatrixRow[]; overall: number | null; sourceReported: boolean; onRow: (row: MatrixRow) => void }) {
  const eligible = channels.map(c => ({ ...c, comparisonReturn: sourceReported ? c.searchRoi ?? null : c.roas })).filter(c => c.comparisonReturn != null)
  const maximum = Math.max(...eligible.map(c => c.comparisonReturn!), overall || 0, 1) * 1.1
  return <section className="analysis-panel efficiency-analysis"><div className="analysis-panel-heading"><h2>{sourceReported ? "渠道展示值重算带搜 ROI" : "渠道 ROAS 对比"}</h2><span>{overall == null ? sourceReported ? '整体带搜 ROI 未知' : '整体 ROAS 未知' : `当前整体 ${decimal(overall)}×`}</span></div><div className="efficiency-rows">{eligible.map((channel, i) => <button key={channel.key} className="efficiency-item" onClick={() => onRow(channel)}><span><i style={{ background: chartColors[i % chartColors.length] }} />{channel.label}</span><div><span style={{ width: `${channel.comparisonReturn! / maximum * 100}%`, background: chartColors[i % chartColors.length] }} />{overall != null && <i className="overall-marker" style={{ left: `${overall / maximum * 100}%` }} />}</div><strong>{sourceReported && "≈"}{decimal(channel.comparisonReturn)}<small>×</small></strong></button>)}{!eligible.length && <div className="chart-empty">{sourceReported ? "当前收入不完整，不能计算带搜 ROI" : "当前没有可计算的 ROAS"}</div>}</div><div className="analysis-panel-footer"><span className="reference-legend">{overall != null ? <><i />{sourceReported ? "整体带搜 ROI 参考线" : "整体 ROAS 参考线"}</> : sourceReported ? '整体带搜 ROI 未知' : '整体 ROAS 未知'}</span><span>点击查看明细</span></div></section>
}

export default function Dashboard({ summary, loading, onRow, onBudget, onAsk }: Props) {
  const currencyKnown = summary.contract?.confirmed === true && summary.contract.currency === 'CNY' && summary.contract.amountUnit === 'yuan'
  const snapshot = isSnapshot(summary), weekly = isWeekly(summary)
  const revenueLabel = revenueName(summary), returnLabel = snapshot ? '展示值重算带搜 ROI' : 'ROAS'
  const currency = (n: number | null | undefined, decimals = 0) => `${snapshot && n != null ? '≈' : ''}${amount(n, decimals, currencyKnown)}`
  const count = (n: number | null | undefined) => `${snapshot && n != null ? '≈' : ''}${number(n)}`
  const periods = summary.periodSeries || []
  const trendSeries: TrendPoint[] = weekly ? periods.map(d => ({ ...d, key: `${d.period_start}:${d.period_end}`, label: d.dateLabel, shortLabel: `${d.period_start.slice(5).replace('-', '/')}–${d.period_end.slice(5).replace('-', '/')}` })) : summary.daily.map(d => ({ ...d, key: d.date, label: d.date, shortLabel: d.date.slice(5).replace('-', '/') }))
  const [dimension, setDimension] = useState<'channel' | 'product' | 'date' | 'period'>('channel')
  const [search, setSearch] = useState('')
  const [sort, setSort] = useState<{ key: keyof MatrixRow; direction: 'asc' | 'desc' }>({ key: 'spend', direction: 'desc' })
  const [selected, setSelected] = useState<string[]>([])
  const [density, setDensity] = useState<'compact' | 'comfortable'>('compact')
  const selectionRef = useRef<HTMLInputElement>(null)
  const toRow = (m: Metrics, label: string, dimension: MatrixRow['dimension']): MatrixRow => ({ ...m, key: `${dimension}:${label}`, label, dimension, ctr: ratio(m.clicks, m.impressions), cvr: ratio(m.orders, m.clicks), cpc: ratio(m.spend, m.clicks), share: ratio(m.spend, summary.kpis.spend) })
  const sourceRows = useMemo(() => dimension === 'channel' ? summary.channels.map(c => toRow(c, c.channel, 'channel')) : dimension === 'product' ? summary.products.map(p => toRow(p, p.product, 'product')) : (weekly || dimension === 'period') ? periods.map(d => ({ ...toRow(d, d.dateLabel, 'period'), key: `period:${d.period_start}:${d.period_end}`, period_start: d.period_start, period_end: d.period_end })) : summary.daily.map(d => toRow(d, d.date, 'date')), [dimension, summary])
  const rows = useMemo(() => sourceRows.filter(r => r.label.toLowerCase().includes(search.trim().toLowerCase())).sort((a, b) => {
    const aValue = a[sort.key], bValue = b[sort.key]
    if (aValue == null) return bValue == null ? 0 : 1
    if (bValue == null) return -1
    const comparison = typeof aValue === 'number' && typeof bValue === 'number' ? aValue - bValue : String(aValue).localeCompare(String(bValue), 'zh-CN')
    return sort.direction === 'asc' ? comparison : -comparison
  }), [sourceRows, search, sort])
  useEffect(() => { setSelected([]) }, [dimension, summary])
  useEffect(() => { setDimension(current => current === 'date' && weekly ? 'period' : current === 'period' && !weekly ? 'date' : current) }, [weekly])
  useEffect(() => { if (selectionRef.current) selectionRef.current.indeterminate = selected.length > 0 && rows.some(r => !selected.includes(r.key)) }, [selected, rows])
  const k = summary.kpis
  const total = (key: 'spend' | 'revenue' | 'orders' | 'clicks' | 'impressions') => rows.length && rows.every(r => r[key] != null) ? rows.reduce((sum, r) => sum + (r[key] as number), 0) : null
  const totalSpend = total('spend'), totalRevenue = total('revenue'), totalClicks = total('clicks'), totalOrders = total('orders'), totalImpressions = total('impressions')
  const sumRow: MatrixRow = { key: 'sum', label: search ? '搜索结果汇总' : '当前范围合计', dimension, spend: totalSpend ?? 0, revenue: totalRevenue, cpm: totalImpressions && totalSpend != null ? totalSpend / totalImpressions * 1000 : null, searchRoi: ratio(totalRevenue, totalSpend), roas: ratio(totalRevenue, totalSpend), orders: totalOrders, clicks: totalClicks, impressions: totalImpressions, ctr: ratio(totalClicks, totalImpressions), cvr: ratio(totalOrders, totalClicks), cpc: ratio(totalSpend, totalClicks), share: ratio(totalSpend, k.spend) }
  const columns: { key: keyof MatrixRow; label: string; format: (n: number | null) => string; title?: string }[] = snapshot ? [
    { key: 'spend', label: '广告花费', format: currency },
    { key: 'impressions', label: '加热曝光', format: count },
    { key: 'reportedCpm', label: '源报表 CPM', format: n => currency(n, 2), title: '保留源表显示的 CPM；多行不直接平均' },
    { key: 'cpm', label: '展示值重算 CPM', format: n => currency(n, 2), title: '消耗展示值 ÷ 加热曝光展示值 × 1000；与源报表值可能因舍入而不同' },
    { key: 'productExposurePeople', label: '商品曝光人数', format: count, title: '源报表单行人数；跨工具可能重复，不合计为去重人数' },
    { key: 'productExposureCost', label: '商品曝光成本', format: n => currency(n, 2), title: '保留源报表单行成本；多行不直接平均' },
    { key: 'productExposureRate', label: '商品曝光率', format: percent, title: '保留源报表单行比率；多行不直接平均' },
    { key: 'revenue', label: revenueLabel, format: currency },
    { key: 'reportedSearchRoi', label: '源报表带搜 ROI', format: decimal, title: '源报表显示原值；归因窗口未确认，多行不直接平均' },
    { key: 'searchRoi', label: returnLabel, format: n => `${n != null ? '≈' : ''}${decimal(n)}`, title: '带搜成交展示值 ÷ 消耗展示值；不冒充源报表原值，缺失收入时未知' },
    { key: 'share', label: '花费占比', format: percent },
  ] : [
    { key: 'spend', label: '广告花费', format: currency }, { key: 'revenue', label: revenueLabel, format: currency }, { key: 'roas', label: returnLabel, format: decimal, title: '归因成交金额 ÷ 广告花费' }, { key: 'orders', label: '订单数', format: count }, { key: 'clicks', label: '点击数', format: count }, { key: 'impressions', label: '曝光数', format: count }, { key: 'ctr', label: 'CTR', format: percent, title: '点击数 ÷ 曝光数' }, { key: 'cvr', label: 'CVR', format: percent, title: '订单数 ÷ 点击数；按导入报表口径' }, { key: 'cpc', label: 'CPC', format: n => currency(n, 2), title: '广告花费 ÷ 点击数' }, { key: 'share', label: '花费占比', format: percent },
  ]

  function changeSort(key: keyof MatrixRow) { setSort(s => ({ key, direction: s.key === key && s.direction === 'desc' ? 'asc' : 'desc' })) }
  function exportMatrix() {
    const records = selected.length ? rows.filter(r => selected.includes(r.key)) : rows
    const safeCell = (v: string | number | null | undefined) => { const value = v == null ? '' : String(v); return `"${(typeof v === 'string' && /^[=+@-]/.test(value) ? `'${value}` : value).replaceAll('"', '""')}"` }
    const header = ['维度', dimension === 'channel' ? '渠道' : dimension === 'product' ? '商品' : weekly || dimension === 'period' ? '周期' : '日期', 'period_start', 'period_end', ...columns.map(c => c.label), 'datasetId', 'source', 'source_precision', 'source_url', 'measurement_note']
    const csv = '\uFEFF' + [header, ...records.map(r => [dimension, r.label, r.period_start || '', r.period_end || '', ...columns.map(c => r[c.key]), summary.datasetId, summary.source, typeof summary.provenance?.precision === 'object' ? JSON.stringify(summary.provenance.precision) : summary.provenance?.precision || '', summary.provenance?.url || '', snapshot ? '源表显示精度约数；源报表带搜ROI为原值，展示值重算ROI=带搜成交展示值÷消耗展示值；跨工具人数不去重合计，归因窗口未确认。' : '按当前导入报表口径，尚未完成跨平台成交去重。'])].map(record => record.map(v => safeCell(v as string | number | null)).join(',')).join('\r\n')
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' })); const link = document.createElement('a'); link.href = url; link.download = `AdMatrix-${dimension}-matrix.csv`; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const channelRows = summary.channels.map(c => toRow(c, c.channel, 'channel'))
    const selectionLabel = selected.length ? `已选择 ${selected.length} 项` : `${rows.length} 个${dimension === 'channel' ? '渠道' : dimension === 'product' ? '商品' : weekly || dimension === 'period' ? '周期' : '日期'}`
  return <div className={`bi-dashboard ${snapshot ? 'snapshot-mode' : ''} ${loading ? 'updating' : ''}`} aria-busy={loading}>
    <div className="bi-kpis">{[
      { label: '广告花费', value: k.spend, kind: 'money' as const, note: snapshot ? '源表显示精度约数' : '当前范围累计', accent: false },
      { label: revenueLabel, value: k.revenue, kind: 'money' as const, note: snapshot && k.revenue == null ? `已披露小计 ${currency(k.knownRevenue)}${k.revenueCoverage ? ` · ${k.revenueCoverage.knownRows}/${k.revenueCoverage.totalRows}条` : ''}` : snapshot ? '源表显示精度约数' : '平台归因口径', accent: true },
      { label: returnLabel, value: snapshot ? k.searchRoi ?? null : k.roas, kind: 'rate' as const, note: snapshot ? '收入不完整时保持未知' : '成交金额 / 花费', accent: false },
      ...(snapshot ? [
        { label: '加热曝光', value: k.impressions, kind: 'number' as const, note: '源表显示精度约数', accent: false },
        { label: '展示值重算 CPM', value: k.cpm ?? null, kind: 'price' as const, note: '花费 / 加热曝光 × 1000', accent: false },
        { label: '收入披露覆盖', value: k.revenueCoverage?.ratio ?? null, kind: 'percent' as const, note: k.revenueCoverage ? `${k.revenueCoverage.knownRows}/${k.revenueCoverage.totalRows} 条源记录已披露收入` : '当前收入字段覆盖', accent: false },
      ] : [
        { label: '归因订单', value: k.orders, kind: 'number' as const, note: '缺失指标保持未知', accent: false },
        { label: '点击率 CTR', value: ratio(k.clicks, k.impressions), kind: 'percent' as const, note: '点击 / 曝光', accent: false },
        { label: '转化率 CVR', value: ratio(k.orders, k.clicks), kind: 'percent' as const, note: '订单 / 点击', accent: false },
      ]),
    ].map(metric => <article key={metric.label} className={`bi-kpi ${metric.accent ? 'accent' : ''} ${loading ? 'is-loading' : ''}`}><span className="bi-kpi-label">{metric.label}</span><strong className="bi-kpi-value">{loading && <i className="skeleton-value" />}<span key={`${summary.datasetId}-${metric.label}-${metric.value}`} className="number-content"><MetricValue value={metric.value} kind={metric.kind} currencyKnown={currencyKnown} approximate={snapshot && metric.label !== '收入披露覆盖'} /></span>{metric.kind === 'rate' && metric.value != null && !loading && <small>×</small>}</strong><span className="bi-kpi-note">{metric.kind === 'money' && !currencyKnown ? '金额单位待确认' : metric.note}</span></article>)}</div>
    <section className={`matrix-panel density-${density}`} aria-label="经营指标矩阵"><div className="matrix-heading"><div><span className="matrix-mark"><SlidersHorizontal size={15} /></span><h2>经营指标矩阵</h2><span className="matrix-record-count">{number(summary.rows)} 条源记录</span></div><div className="matrix-actions"><button onClick={() => setDensity(density === 'compact' ? 'comfortable' : 'compact')} title="切换表格行间距"><SlidersHorizontal size={13} />{density === 'compact' ? '紧凑' : '舒适'}</button><button onClick={exportMatrix} disabled={!rows.length || loading}><ArrowDownToLine size={13} />{selected.length ? '导出所选' : '导出矩阵'}</button></div></div><div className="matrix-toolbar"><div className="matrix-dimensions" aria-label="矩阵分析维度"><button className={dimension === 'channel' ? 'active' : ''} onClick={() => { setDimension('channel'); setSearch('') }}>按渠道</button><button className={dimension === 'product' ? 'active' : ''} onClick={() => { setDimension('product'); setSearch('') }}>按商品</button><button className={dimension === 'date' || dimension === 'period' ? 'active' : ''} onClick={() => { setDimension(weekly ? 'period' : 'date'); setSearch(''); setSort({ key: 'label', direction: 'desc' }) }}>{weekly ? '按周期' : '按日期'}</button></div><span className="matrix-toolbar-divider" /><label className="matrix-search"><Search size={13} /><input value={search} onChange={e => setSearch(e.target.value)} placeholder={`搜索${dimension === 'channel' ? '渠道' : dimension === 'product' ? '商品' : weekly || dimension === 'period' ? '周期' : '日期'}`} aria-label="搜索当前矩阵" />{search && <button onClick={() => setSearch('')} aria-label="清除矩阵搜索"><X size={12} /></button>}</label><div className="matrix-selection"><span>{selectionLabel}</span>{selected.length > 0 && <button onClick={() => setSelected([])}><X size={11} />清除</button>}</div></div><div className="matrix-scroll"><table className="business-matrix"><thead><tr><th className="selection-cell"><input ref={selectionRef} type="checkbox" aria-label="选择当前显示的所有行" checked={rows.length > 0 && rows.every(r => selected.includes(r.key))} onChange={e => setSelected(e.target.checked ? rows.map(r => r.key) : [])} /></th><th className="dimension-cell" aria-sort={sort.key === 'label' ? sort.direction === 'asc' ? 'ascending' : 'descending' : 'none'}><button onClick={() => changeSort('label')}>{dimension === 'channel' ? '投放渠道' : dimension === 'product' ? '商品名称' : weekly || dimension === 'period' ? '原报表周期' : '日期'}{sort.key === 'label' ? sort.direction === 'desc' ? <ArrowDown size={11} /> : <ArrowUp size={11} /> : <ArrowUpDown size={10} />}</button></th>{columns.map(column => <th key={column.key} aria-sort={sort.key === column.key ? sort.direction === 'asc' ? 'ascending' : 'descending' : 'none'} title={column.title}><button onClick={() => changeSort(column.key)}>{column.label}{sort.key === column.key ? sort.direction === 'desc' ? <ArrowDown size={11} /> : <ArrowUp size={11} /> : <ArrowUpDown size={10} />}</button></th>)}<th className="matrix-detail-cell" /></tr></thead><tbody>{loading ? Array.from({ length: Math.max(3, Math.min(rows.length, 6)) }, (_, i) => <tr className="matrix-skeleton" key={i}><td /><td><i /></td>{columns.map(c => <td key={c.key}><i /></td>)}<td /></tr>) : rows.map((row, i) => <tr key={`${summary.datasetId}-${row.key}-${sort.key}-${sort.direction}`} className={`matrix-row ${selected.includes(row.key) ? 'is-selected' : ''}`} style={{ '--row-index': i } as React.CSSProperties} onClick={() => onRow(row)}><td className="selection-cell" onClick={e => e.stopPropagation()}><input type="checkbox" aria-label={`选择 ${row.label}`} checked={selected.includes(row.key)} onChange={e => setSelected(e.target.checked ? [...selected, row.key] : selected.filter(key => key !== row.key))} /></td><td className="dimension-cell"><span className="matrix-dimension-label"><i style={{ background: chartColors[sourceRows.findIndex(r => r.key === row.key) % chartColors.length] }} />{row.label}</span></td>{columns.map(column => <td key={column.key} className={`${['roas', 'searchRoi'].includes(column.key) ? 'roas-value' : ''} ${['spend', 'revenue'].includes(column.key) ? 'amount-cell' : ''} ${row[column.key] == null ? 'unknown-value' : ''}`}><span>{column.format(row[column.key] as number | null)}</span>{column.key === 'share' && <i className="matrix-share-bar" style={{ width: `${(row.share || 0) * 70}%` }} />}</td>)}<td className="matrix-detail-cell"><button aria-label={`查看 ${row.label} 明细`} onClick={e => { e.stopPropagation(); onRow(row) }}><ArrowRight size={13} /></button></td></tr>)}</tbody>{!loading && rows.length > 0 && <tfoot><tr><td /><td className="dimension-cell">{sumRow.label}</td>{columns.map(column => <td key={column.key}>{column.format(sumRow[column.key] as number | null)}</td>)}<td /></tr></tfoot>}</table>{!loading && rows.length === 0 && <div className="matrix-empty"><Search size={22} /><strong>没有匹配的经营记录</strong><p>调整全局筛选或矩阵搜索，查看其他数据。</p></div>}</div><div className="matrix-footer"><span><Check size={11} />{rows.length} / {sourceRows.length} 行 · {selected.length ? `${selected.length} 项已选择` : '点击行查看明细'}</span><span>{snapshot ? "≈ 展示约数 · 源 ROI 与展示值重算 ROI 分列 · 人数不跨工具去重合计" : "CTR = 点击/曝光 · CVR = 订单/点击 · CPC = 花费/点击"}<span className="matrix-unknown">缺失：—</span></span></div></section>
    <div className="bi-chart-grid"><Trend series={trendSeries} weekly={weekly} currencyKnown={currencyKnown} revenueLabel={revenueLabel} approximate={snapshot} /><Efficiency channels={channelRows} overall={snapshot ? k.searchRoi ?? null : k.roas} sourceReported={snapshot} onRow={onRow} /></div>
    <div className="bi-context-footer"><span><Database size={12} />{summary.datasetId}<i />{currencyKnown ? 'CNY 元' : '金额单位待确认'}<i />{snapshot ? "金额按源表展示转换 · 带搜归因窗口未确认" : "报表归因成交，未跨平台去重"}</span><div><button onClick={() => onAsk(snapshot ? '各渠道的带搜 ROI 是多少？' : '各渠道的 ROAS 是多少？')}>追问当前数据 <ArrowRight size={12} /></button><button className="bi-budget-button" onClick={onBudget} disabled={budgetUnavailable(summary)} title={budgetUnavailable(summary) ? snapshotBudgetReason : undefined}><FlaskConical size={13} />预算情景试算 <ArrowRight size={12} /></button></div></div>
  </div>
}
