import { useEffect, useState } from 'react'
import { ArrowRight, ArrowUpRight, CheckCheck, CircleHelp, FileSearch, RefreshCw, ScanLine } from 'lucide-react'
import type { DiagnosticCoverage, DiagnosticFinding, Diagnostics, DiagnosticTool, Filters, Summary } from './models'
import type { ReviewNoteRequest } from './reviewNotesModels'
import { reviewScopeKey } from './reviewNotesModels'
import { activeFilters, api, count, filterQuery, hasCurrency, money, number, percent, revenueLabel, scopeLabel, snapshot } from './models'
import './review.css'

const palette = ['#426f76', '#ad8552', '#677da4', '#9a7696', '#648b70', '#8a7b66']
const shareWidth = (value: number | null) => `${Math.max(0, Math.min(100, (value ?? 0) * 100))}%`
const fieldTitle = (field: string, summary: Summary) => field === 'revenue' ? revenueLabel(summary) : field === 'impressions' ? snapshot(summary) ? '加热曝光' : '曝光量' : '广告花费'

function ShareComparison({ tools, summary, onInspect }: { tools: DiagnosticTool[]; summary: Summary; onInspect: (tool: string) => void }) {
  return <section className="review-card review-share" aria-labelledby="review-share-title">
    <div className="review-card-heading"><div><span className="review-kicker">01 / 投入与曝光</span><h2 id="review-share-title">钱与曝光，各占多少</h2></div><div className="review-chart-legend"><span><i className="spend" />花费份额</span><span><i className="exposure" />曝光份额</span></div></div>
    <p className="review-card-intro">同一筛选范围内的结构对照，帮助定位需要解释的差异。</p>
    <div className="review-share-rows">{tools.map((tool, index) => <button className="review-share-row" key={tool.channel} onClick={() => onInspect(tool.channel)} aria-label={`查看 ${tool.channel} 的账本证据，花费份额 ${percent(tool.spendShare, 1)}，曝光份额 ${percent(tool.impressionShare, 1)}`}>
      <span className="review-tool-name"><i style={{ background: palette[index % palette.length] }} /><strong>{tool.channel}</strong><small>{tool.rows} 条源记录</small><ArrowUpRight size={14} /></span>
      <span className="review-pair"><span className="review-pair-line"><span className="review-pair-label">花费</span><span className={`review-track ${tool.spendShare == null ? 'unknown' : ''}`}><i className="spend" style={{ width: shareWidth(tool.spendShare) }} /></span><b>{tool.spendShare == null ? '未知' : `${snapshot(summary) ? '≈' : ''}${percent(tool.spendShare, 1)}`}</b></span><span className="review-pair-line"><span className="review-pair-label">曝光</span><span className={`review-track ${tool.impressionShare == null ? 'unknown' : ''}`}><i className="exposure" style={{ width: shareWidth(tool.impressionShare) }} /></span><b>{tool.impressionShare == null ? '未知' : `${snapshot(summary) ? '≈' : ''}${percent(tool.impressionShare, 1)}`}</b></span></span>
    </button>)}</div>
    <div className="review-chart-caption"><CircleHelp size={14} /><p>花费份额 = 工具花费 ÷ 当前总花费；曝光份额 = 工具曝光 ÷ 当前总曝光。曝光披露不全时不画总份额。这是结构差异，不能据此判断增量效果或建议增减预算。</p></div>
  </section>
}

function CostExposure({ tools, summary, onInspect }: { tools: DiagnosticTool[]; summary: Summary; onInspect: (tool: string) => void }) {
  const [focused, setFocused] = useState<string | null>(null)
  const available = tools.filter(tool => tool.spend != null && tool.impressions != null)
  const width = 640, height = 300, left = 64, right = 27, top = 29, bottom = 49
  const maxSpend = Math.max(...available.map(tool => tool.spend!), 1) * 1.12
  const maxExposure = Math.max(...available.map(tool => tool.impressions!), 1) * 1.15
  const px = (spend: number) => left + spend / maxSpend * (width - left - right)
  const py = (exposure: number) => height - bottom - exposure / maxExposure * (height - top - bottom)
  const selected = tools.find(tool => tool.channel === focused) || available[0]
  const moneyUnit = hasCurrency(summary) ? '花费 / 万元' : '花费展示值 / 万'
  return <section className="review-card review-scatter" aria-labelledby="review-cost-title">
    <div className="review-card-heading"><div><span className="review-kicker">02 / 成本与规模</span><h2 id="review-cost-title">把成本放回曝光规模里看</h2></div><span className="review-small-tag">{snapshot(summary) ? '展示值重算 · 约数' : '当前导入口径'}</span></div>
    <p className="review-card-intro">每个点是一项投放工具。点击点或下方工具名，可以回到账本核对。</p>
    {available.length ? <><svg className="review-scatter-svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-labelledby="review-cost-title review-scatter-desc"><desc id="review-scatter-desc">横轴为当前花费，纵轴为当前曝光。坐标仅表示规模，不构成效果排名。无法同时获得花费和曝光的工具不绘点；数据同时列在图下方。</desc>
      {[0, .25, .5, .75, 1].map(tick => <g key={tick}><line className="review-grid" x1={left} x2={width - right} y1={py(maxExposure * tick)} y2={py(maxExposure * tick)} /><text x={left - 10} y={py(maxExposure * tick) + 4} textAnchor="end">{number(maxExposure * tick / 10000, maxExposure < 100000 ? 1 : 0)}</text><line className="review-grid vertical" x1={px(maxSpend * tick)} x2={px(maxSpend * tick)} y1={top} y2={height - bottom} /><text x={px(maxSpend * tick)} y={height - bottom + 23} textAnchor="middle">{number(maxSpend * tick / 10000, 1)}</text></g>)}
      <text className="review-axis-title" x={left} y={15}>{snapshot(summary) ? '≈ ' : ''}曝光 / 万次</text><text className="review-axis-title" x={width - right} y={height - 4} textAnchor="end">{snapshot(summary) ? '≈ ' : ''}{moneyUnit}</text>
      {available.map(tool => { const index = tools.findIndex(item => item.channel === tool.channel); const x = px(tool.spend!), y = py(tool.impressions!); const isActive = selected?.channel === tool.channel; return <g key={tool.channel} className={`review-plot-point ${isActive ? 'active' : ''}`} role="button" tabIndex={0} aria-label={`查看 ${tool.channel} 证据，花费 ${money(tool.spend, summary)}，曝光 ${count(tool.impressions, summary)}`} onFocus={() => setFocused(tool.channel)} onMouseEnter={() => setFocused(tool.channel)} onClick={() => onInspect(tool.channel)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onInspect(tool.channel) } }}><circle className="point-hit" cx={x} cy={y} r={22} /><circle className="point-halo" cx={x} cy={y} r={16} fill={palette[index % palette.length]} /><circle className="point-core" cx={x} cy={y} r={7} fill={palette[index % palette.length]} /><text x={x} y={y > top + 30 ? y - 18 : y + 30} textAnchor="middle">{tool.channel}</text></g> })}
    </svg><div className="review-plot-readout" aria-live="polite">{selected && <><span><i style={{ background: palette[tools.findIndex(tool => tool.channel === selected.channel) % palette.length] }} />{selected.channel}</span><dl><div><dt>花费</dt><dd>{money(selected.spend, summary)}</dd></div><div><dt>曝光</dt><dd>{count(selected.impressions, summary)}</dd></div><div><dt>重算 CPM</dt><dd>{money(selected.recomputedCpm, summary, 2)}</dd></div></dl></>}</div></> : <div className="review-no-plot"><ScanLine size={24} /><p>当前记录缺少完整的花费与曝光，暂时不能绘制坐标。</p></div>}
    <div className="review-cost-rows">{tools.map((tool, index) => <button key={tool.channel} onClick={() => onInspect(tool.channel)} onMouseEnter={() => setFocused(tool.channel)} onFocus={() => setFocused(tool.channel)}><span><i style={{ background: palette[index % palette.length] }} />{tool.channel}</span><strong>{money(tool.recomputedCpm, summary, 2)}<small> / 千次曝光</small></strong><ArrowUpRight size={13} /></button>)}</div>
    <div className="review-chart-caption"><CircleHelp size={14} /><p>重算 CPM = 花费 ÷ 曝光 × 1,000。{snapshot(summary) ? '基于源表四舍五入后的展示值，和源报表 CPM 分开保留。' : '分母缺失或为 0 时保持未知。'}曝光次数不是去重人数，工具目标和素材条件尚未统一。</p></div>
  </section>
}

function CoverageField({ field, coverage, summary }: { field: string; coverage: DiagnosticCoverage; summary: Summary }) {
  return <div className={`review-coverage-field ${coverage.complete ? 'complete' : 'incomplete'}`}><div className="review-coverage-top"><strong>{fieldTitle(field, summary)}</strong><span>{coverage.knownRows} / {coverage.totalRows} 条已披露</span></div><div className="review-coverage-track" role="img" aria-label={`${fieldTitle(field, summary)} 记录披露覆盖 ${percent(coverage.rowRatio, 1)}`}><i style={{ width: shareWidth(coverage.rowRatio) }} /></div><div className="review-coverage-reading"><span>按记录看 <b>{percent(coverage.rowRatio, 1)}</b></span><span>按花费看 <b>{coverage.weightingAvailable ? `${snapshot(summary) ? '≈' : ''}${percent(coverage.spendWeightedRatio, 1)}` : '无法计算'}</b></span></div>{coverage.weightingAvailable && coverage.missingSpendRatio != null && coverage.missingSpendRatio > 0 && <p className="review-coverage-gap">{snapshot(summary) ? '≈' : ''}{percent(coverage.missingSpendRatio, 1)} 的花费对应记录未披露此项。</p>}{!coverage.complete && coverage.knownSubtotal != null && <p className="review-coverage-subtotal">已披露小计 {field === 'impressions' ? count(coverage.knownSubtotal, summary) : money(coverage.knownSubtotal, summary)}；整体合计仍未知。</p>}</div>
}

function Findings({ findings, onInspect, onSources, onNote }: { findings: DiagnosticFinding[]; onInspect: (tool: string) => void; onSources: () => void; onNote: (request: ReviewNoteRequest) => void }) {
  const [expanded, setExpanded] = useState(false)
  const order = (finding: DiagnosticFinding) => (finding.kind || finding.type) === 'data_gap' ? 0 : finding.id === 'ratio_precision' ? 1 : finding.id === 'scope' ? 3 : 2
  const ordered = [...findings].sort((a, b) => order(a) - order(b))
  const shown = expanded ? ordered : ordered.slice(0, 3)
  return <section className="review-findings" aria-labelledby="review-findings-title"><div className="review-findings-heading"><span className="review-check-icon"><CheckCheck size={21} /></span><div><span className="review-kicker">先处理最影响解释的地方</span><h2 id="review-findings-title">本周先核对什么</h2></div><button className="button quiet" onClick={onSources}><FileSearch size={14} />来源</button></div><div className="review-finding-list">{shown.map((finding, index) => <article key={finding.id || `${finding.kind || finding.type}-${index}`}><span className="review-finding-index">{String(index + 1).padStart(2, '0')}</span><div>{finding.title && <h3>{finding.title}</h3>}<p>{finding.text}</p>{finding.nextCheck && <p className="review-next-check">{finding.nextCheck}</p>}<div className="review-finding-links">{finding.id && <button onClick={() => onNote({ target: { kind: 'diagnostic', findingId: finding.id! }, title: finding.title || '诊断观察', contextNote: '诊断是待解释的观察，记录文字不会改变经营计算。' })}><FileSearch size={12} />记下待核对</button>}{finding.channels?.map(channel => <button key={channel} onClick={() => onInspect(channel)}>{channel} 证据 <ArrowUpRight size={12} /></button>)}{finding.evidence?.url && <a href={finding.evidence.url} target="_blank" rel="noreferrer">打开源表 <ArrowUpRight size={12} /></a>}</div></div></article>)}</div>{findings.length > 3 && <button className="review-expand" onClick={() => setExpanded(value => !value)}>{expanded ? '收起核对项' : `还有 ${findings.length - 3} 项观察与范围说明`}<ArrowRight size={13} /></button>}</section>
}

export default function ReviewPanel({ summary, filters, onInspect, onSources, onNote }: { summary: Summary; filters: Filters; onInspect: (tool: string) => void; onSources: () => void; onNote: (request: ReviewNoteRequest) => void }) {
  const [data, setData] = useState<Diagnostics | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const query = filterQuery(filters)
  useEffect(() => {
    const controller = new AbortController()
    setData(null); setError('')
    api<Diagnostics>(`/api/diagnostics${query ? `?${query}` : ''}`, { signal: controller.signal }).then(result => {
      if (controller.signal.aborted) return
      const expected = activeFilters(filters)
      const returnedScope = result.scope
      if (!returnedScope || result.datasetId !== summary.datasetId || result.source !== summary.source || Object.keys(returnedScope).length !== Object.keys(expected).length || Object.entries(expected).some(([key, value]) => returnedScope[key] !== value)) throw new Error('数据版本或范围已变化，请刷新本地视图。')
      setData(result)
    }).catch(reason => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : '诊断暂未完成。') })
    return () => controller.abort()
  }, [summary.datasetId, summary.source, query, retry])
  if (error) return <section className="review-status review-error" role="alert"><FileSearch size={23} /><div><h2>图形复盘暂未读取成功</h2><p>{error} 数据矩阵仍可使用。</p></div><button className="button" onClick={() => setRetry(value => value + 1)}><RefreshCw size={14} />重试</button></section>
  if (!data || data.datasetId !== summary.datasetId || data.source !== summary.source || reviewScopeKey(data.scope as Record<string, string> || {}) !== reviewScopeKey(activeFilters(filters))) return <section className="review-status" role="status"><span className="review-loading" /><div><h2>正在核对当前筛选范围</h2><p>读取真实记录的结构、披露覆盖和口径检查。</p></div></section>
  if (!data.rowCount) return <section className="review-status"><ScanLine size={23} /><div><h2>这个范围还没有记录</h2><p>调整顶部的周期、工具或商品筛选后再看。</p></div></section>
  return <div className="review-workspace"><div className="review-scope-line"><span><i />{scopeLabel(summary)}</span><span>{data.rowCount} 条源记录 · {data.periodCount} 个原始周期</span><small>核对记录与口径，帮助人做判断</small></div><div className="review-visual-grid"><ShareComparison tools={data.tools} summary={summary} onInspect={onInspect} /><CostExposure tools={data.tools} summary={summary} onInspect={onInspect} /></div><div className="review-lower-grid"><section className="review-card review-coverage" aria-labelledby="review-coverage-title"><div className="review-card-heading"><div><span className="review-kicker">03 / 先看披露范围</span><h2 id="review-coverage-title">数据披露范围</h2></div></div><p className="review-card-intro">记录覆盖看“有几条”，花费覆盖看“这些记录占多少投入”。两者一起看，避免小样本掩盖大额缺口。</p><div className="review-coverage-fields">{['spend', 'impressions', 'revenue'].filter(field => data.coverage[field]).map(field => <CoverageField key={field} field={field} coverage={data.coverage[field]} summary={summary} />)}</div><p className="review-coverage-note">“已披露”只表示存在展示值，不代表已审计、归因已确认或跨平台可比。未知保留为空，不补成 0。</p></section><Findings findings={data.findings || []} onInspect={onInspect} onSources={onSources} onNote={onNote} /></div>{!data.capabilities?.trend && <div className="review-period-boundary"><ScanLine size={17} /><p><strong>当前以同周期的工具对照为主。</strong>补充更多口径一致的完整期间后，可继续比较各期变化。</p></div>}</div>
}
