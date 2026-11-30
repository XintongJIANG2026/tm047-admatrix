import { useEffect, useMemo, useRef, useState } from 'react'
import { AlertCircle, ArrowDown, ArrowUp, Check, ChevronDown, FileSearch, Layers3, Loader2, RefreshCw, ScanLine } from 'lucide-react'
import './source-audit.css'
import type { ReviewNoteRequest } from './reviewNotesModels'

type AuditPeriod = { start: string; end: string; label: string }
type MetricState = 'present' | 'zero_displayed' | 'missing' | 'invalid_format'
type AuditCoverage = { present: number; zeroDisplayed: number; knownRows: number; missing: number; invalidFormat: number; totalRows: number }
type AuditTool = { tool: string; status: 'present' | 'not_present'; sourceRows: number[]; includedRows: number[]; scopeRows: number[]; duplicateCandidate: boolean; formatIssueRows: number[]; metricCoverage: Record<string, AuditCoverage> }
type AuditMatrixRow = { period: AuditPeriod; sourceRows: number[]; summaryRows: number[]; unrecognizedRows: number[]; tools: AuditTool[] }
type AuditRow = { sourceRow: number; rowKind: string; tool: string | null; period: AuditPeriod | null; includedInCalculation: boolean; inCurrentScope: boolean; verificationStatus: string; duplicateCandidate: boolean; formatValid: boolean; metricCells: Record<string, MetricState>; issueIds: string[] }
type AuditIssue = { id: string; type: string; sourceRows: number[]; message: string; field?: string }
type AuditCounts = { capturedRows: number; dataRows: number; blankRows: number; toolDetailRows: number; summaryRows: number; unrecognizedRows: number; validPeriods: number; includedRows: number; scopeRows: number; notVerifiedDetailRows: number; formatIssueRows: number; duplicateGroups: number }
export type SourceAuditData = { available: false; datasetId: string; reason: string } | { available: true; schemaVersion: string; kind: string; datasetId: string; rawSha256: string; activeSourceRows: number[]; scopeSourceRows: number[]; scope: Record<string, string>; source: { title?: string; url?: string; capturedAt?: string; precision?: unknown }; inspectedMetricFields: string[]; counts: AuditCounts; matrix: AuditMatrixRow[]; rows: AuditRow[]; duplicateCandidates: { period: AuditPeriod; tool: string; sourceRows: number[]; includedRows: number[]; scopeRows: number[] }[]; issues: AuditIssue[]; capturedPeriodBounds: { start: string; end: string } | null; currentCalculationUnchanged: boolean; capabilities: { activateHistory: boolean; trend: boolean; creativeBreakdown: boolean }; limitations: string[] }

const metricNames: Record<string, string> = { spend: '广告花费', impressions: '加热曝光', reportedCpm: '源报表 CPM', productExposurePeople: '商品曝光人数', productExposureCost: '商品曝光成本', productExposureRate: '商品曝光率', revenue: '成交金额', reportedSearchRoi: '源报表带搜 ROI' }
const stateNames: Record<MetricState, string> = { present: '已披露', zero_displayed: '展示为零', missing: '未披露', invalid_format: '格式待核对' }
const shortDate = (value: string) => value.slice(5).replace('-', '.')
const periodText = (period: AuditPeriod) => `${shortDate(period.start)} — ${shortDate(period.end)}`
const rowText = (rows: number[]) => rows.length ? `源行 ${rows.join('、')}` : '无对应来源行'
const cellKey = (period: AuditPeriod, tool: string) => `${period.start}:${period.end}:${tool}`
function cellState(tool: AuditTool) {
  if (tool.status === 'not_present') return { kind: 'absent', label: '源中未出现', note: '不推断未投放' }
  if (tool.duplicateCandidate) return { kind: 'duplicate', label: '重复候选', note: `${tool.sourceRows.length} 行待核对` }
  if (tool.formatIssueRows.length) return { kind: 'format', label: '格式待核对', note: rowText(tool.sourceRows) }
  if (tool.scopeRows.length) return { kind: 'scope', label: '已纳入计算', note: '当前筛选范围' }
  if (tool.includedRows.length) return { kind: 'included', label: '已纳入计算', note: '当前筛选范围外' }
  return { kind: 'captured', label: '已采集', note: '尚未纳入计算' }
}
function defaultSelection(matrix: AuditMatrixRow[]) {
  const issuePeriod = matrix.find(item => item.tools.some(tool => tool.duplicateCandidate || tool.formatIssueRows.length))
  const period = issuePeriod || [...matrix].reverse().find(item => item.tools.some(tool => tool.includedRows.length)) || matrix.at(-1)
  const tool = period?.tools.find(item => item.duplicateCandidate || item.formatIssueRows.length) || period?.tools.find(item => item.includedRows.length) || period?.tools.find(item => item.status === 'present') || period?.tools[0]
  return period && tool ? cellKey(period.period, tool.tool) : ''
}

function AuditStatus({ loading, error, reason, onRetry }: { loading?: boolean; error?: string; reason?: string; onRetry?: () => void }) {
  return <section className={`source-audit source-audit-status ${error ? 'has-error' : ''}`} aria-label="完整采集选区核验" aria-busy={loading || undefined}>
    {loading ? <Loader2 className="spin" size={23} /> : <FileSearch size={23} />}
    <div><h2>{loading ? '正在核对完整采集选区' : error ? '采集选区暂未核验成功' : '完整采集选区核验'}</h2><p role={error ? 'alert' : undefined}>{loading ? '核对周期、工具与来源行，当前经营计算保持原样。' : error || reason || '当前数据没有可核验的原始周报快照。'}</p></div>
    {!loading && onRetry && <button className="button" onClick={onRetry}><RefreshCw size={14} />重新读取</button>}
  </section>
}

export default function SourceAudit({ audit, loading = false, error = '', onRetry, onNote }: { audit: SourceAuditData | null; loading?: boolean; error?: string; onRetry?: () => void; onNote?: (request: ReviewNoteRequest) => void }) {
  const available = audit?.available ? audit : null
  const identity = available ? `${available.datasetId}:${available.rawSha256}:${JSON.stringify(available.scope)}` : ''
  const [selection, setSelection] = useState('')
  const [selectedRow, setSelectedRow] = useState<number | null>(null)
  const [issuesOnly, setIssuesOnly] = useState(false)
  const [showAllIssues, setShowAllIssues] = useState(false)
  const matrixRef = useRef<HTMLDivElement>(null)
  const detailRef = useRef<HTMLDivElement>(null)
  useEffect(() => { setSelection(''); setSelectedRow(null); setIssuesOnly(false); setShowAllIssues(false) }, [identity])
  const resolvedSelection = selection || (available ? defaultSelection(available.matrix) : '')
  const selected = useMemo(() => {
    for (const entry of available?.matrix || []) {
      const tool = entry.tools.find(item => cellKey(entry.period, item.tool) === resolvedSelection)
      if (tool) return { entry, tool }
    }
    return null
  }, [available, resolvedSelection])
  if (loading) return <AuditStatus loading />
  if (error) return <AuditStatus error={error} onRetry={onRetry} />
  if (!available) return <AuditStatus reason={audit && !audit.available ? audit.reason : undefined} onRetry={onRetry} />

  const { counts } = available
  const matrix = [...available.matrix].reverse().filter(item => !issuesOnly || item.tools.some(tool => tool.duplicateCandidate || tool.formatIssueRows.length) || item.unrecognizedRows.length)
  const toolNames = available.matrix[0]?.tools.map(tool => tool.tool) || []
  const selectedRows = selected ? available.rows.filter(row => selected.tool.sourceRows.includes(row.sourceRow)) : []
  const focusRow = selectedRows.find(row => row.sourceRow === selectedRow) || selectedRows[0]
  const selectedIssues = selected ? available.issues.filter(issue => issue.sourceRows.some(row => selected.tool.sourceRows.includes(row))) : []
  const issues = showAllIssues ? available.issues : available.issues.slice(0, 3)
  const hasScope = Object.keys(available.scope).length > 0
  const selectCell = (entry: AuditMatrixRow, tool: AuditTool) => { setSelection(cellKey(entry.period, tool.tool)); setSelectedRow(null) }
  const focusAndScrollTo = (target: HTMLDivElement | null) => {
    if (!target) return
    target.focus({ preventScroll: true })
    target.scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  }
  return <section className="source-audit" aria-labelledby="source-audit-title">
    <header className="source-audit-heading"><div><span className="source-audit-kicker">CAPTURE REVIEW</span><h2 id="source-audit-title"><Layers3 size={19} /><span className="source-audit-title-copy"><span>周报来源核查</span></span></h2><p>按原始期间查看来源位置和字段披露，已纳入的记录用于当前计算。</p></div><span className="source-audit-readonly"><ScanLine size={13} />只读核验</span></header>
    <div className="source-audit-counts">
      <div><span>采集选区</span><strong>{counts.capturedRows}<small> 行</small></strong><p>含表头 · {counts.dataRows} 行数据</p></div>
      <div><span>已识别原周期</span><strong>{counts.validPeriods}<small> 个</small></strong><p>{available.capturedPeriodBounds ? `${available.capturedPeriodBounds.start} — ${available.capturedPeriodBounds.end}` : '尚无有效周期'}</p></div>
      <div><span>工具明细 / 汇总行</span><strong>{counts.toolDetailRows}<small> / {counts.summaryRows}</small></strong><p>汇总行单独保留，不重复计入</p></div>
      <div className="source-audit-count-current"><span>已纳入 / 当前范围</span><strong>{counts.includedRows}<small> / {counts.scopeRows} 条</small></strong><p>{hasScope ? '筛选改变范围，不改变已纳入记录' : '未核验历史保持在计算范围之外'}</p></div>
    </div>
    <div className={`source-audit-diagnosis ${counts.duplicateGroups || counts.formatIssueRows ? 'needs-review' : ''}`}><AlertCircle size={17} /><p>{counts.duplicateGroups ? <><strong>{counts.duplicateGroups} 组周期与工具重复，需要回原表核对。</strong>系统保留整组来源行，不猜测周期、不自动去重。</> : counts.formatIssueRows ? <><strong>{counts.formatIssueRows} 行有格式疑点。</strong>先核对原表，再决定能否纳入计算。</> : <><strong>结构检查已完成。</strong>可解析的历史记录仍需人工核对，才可用于经营分析。</>}{hasScope && counts.scopeRows === 0 && <span>当前筛选没有已纳入记录；这不表示该范围没有投放。</span>}</p></div>

    <div className="source-audit-matrix-wrap" ref={matrixRef} tabIndex={-1} role="region" aria-labelledby="source-audit-matrix-title">
      <div className="source-audit-matrix-heading"><div><h3 id="source-audit-matrix-title">周期 × 投放工具</h3><p>点击格子，检查来源行与披露状态。周期按新到旧排列。</p></div><label className="source-audit-toggle"><input type="checkbox" checked={issuesOnly} onChange={event => setIssuesOnly(event.target.checked)} />只看结构疑点</label></div>
      <div className="source-audit-legend"><span><i className="scope" />当前范围</span><span><i className="included" />已纳入 · 范围外</span><span><i className="captured" />已采集 · 未纳入</span><span><i className="duplicate" />需核对</span><span><i className="absent" />源中未出现</span></div>
      <div className="source-audit-matrix" role="table" aria-label="完整采集选区的周期与投放工具来源矩阵">
        <div className="source-audit-matrix-head" role="row"><span role="columnheader">原报表周期</span>{toolNames.map(tool => <span role="columnheader" key={tool}>{tool}</span>)}<span role="columnheader">汇总来源</span></div>
        {matrix.map(entry => <div className={`source-audit-matrix-row ${entry.tools.some(tool => tool.includedRows.length) ? 'has-included' : ''}`} role="row" key={entry.period.start}>
          <div className="source-audit-period" role="rowheader"><strong>{periodText(entry.period)}</strong><small>{entry.period.start.slice(0, 4)} · {entry.sourceRows.length} 行</small></div>
          {entry.tools.map(tool => { const state = cellState(tool); const active = resolvedSelection === cellKey(entry.period, tool.tool); return <div role="cell" key={tool.tool}><button type="button" className={`source-audit-cell ${state.kind} ${active ? 'selected' : ''}`} aria-pressed={active} aria-controls="source-audit-detail" aria-label={`${entry.period.label}，${tool.tool}，${state.label}，${state.note}，${rowText(tool.sourceRows)}`} onClick={() => selectCell(entry, tool)}><span className="source-audit-mobile-tool">{tool.tool}</span><strong>{state.kind === 'scope' && <Check size={11} />}{state.kind === 'duplicate' && <AlertCircle size={11} />}{state.label}</strong><small>{tool.sourceRows.length ? rowText(tool.sourceRows) : state.note}</small>{tool.includedRows.length > 0 && <em>{state.note}</em>}</button></div> })}
          <div className="source-audit-summary-rows" role="cell"><span className="source-audit-mobile-summary">汇总来源</span>{entry.summaryRows.length ? <><strong>{entry.summaryRows.length} 行</strong><small>{rowText(entry.summaryRows)}</small></> : <small>未出现汇总行</small>}</div>
        </div>)}
      </div>
      {!matrix.length && <p className="source-audit-empty">当前没有符合这一查看条件的周期。取消勾选可查看完整采集选区。</p>}
      {selected && <button className="source-audit-to-detail" onClick={() => focusAndScrollTo(detailRef.current)}>查看已选：{periodText(selected.entry.period)} · {selected.tool.tool}<ArrowDown size={13} /></button>}
      <p className="source-audit-matrix-note">“源中未出现”仅描述这次采集，不能据此判断漏报、未投放或零消耗。源行以本次采集选区编号为准，正式接口需另行保存工作表物理坐标。</p>
    </div>

    {selected && <div className="source-audit-detail" ref={detailRef} id="source-audit-detail" tabIndex={-1} role="region" aria-labelledby="source-audit-detail-title">
      <div className="source-audit-detail-heading"><div><span className="source-audit-kicker">SOURCE INSPECTOR</span><h3 id="source-audit-detail-title">{selected.tool.tool}<span>{periodText(selected.entry.period)}</span></h3></div><div className="source-audit-detail-actions">{onNote && <button className="text-button" onClick={() => onNote({ target: { kind: 'source', periodStart: selected.entry.period.start, periodEnd: selected.entry.period.end, tool: selected.tool.tool }, title: `${selected.tool.tool} · ${periodText(selected.entry.period)}`, contextNote: selected.tool.status === 'not_present' ? '这次采集中没有对应来源行，不能据此判断未投放或零值；这里只记录待核对解释。' : selected.tool.includedRows.length ? '该对象已有纳入当前版本的记录；核对文字不会改变计算。' : '该历史对象尚未纳入经营计算；这里只记录解释，不启用历史数据。' })}><FileSearch size={13} />记下待核对</button>}<button className="text-button" onClick={() => focusAndScrollTo(matrixRef.current)}><ArrowUp size={13} />返回矩阵</button></div></div>
      <p className="source-audit-detail-intro">{selected.tool.status === 'not_present' ? '这次采集选区内没有这一周期与工具的对应来源行。没有记录，不等于数值为零。' : selected.tool.duplicateCandidate ? '同一规范周期下出现多条同工具记录，不能直接相加或选择其中一条。下方仅检查每行的字段状态，重复关系保持待核对。' : selected.tool.includedRows.length ? selected.tool.scopeRows.length ? '这条记录已纳入当前版本，也在当前筛选范围内。下方保留源行位置，方便回原表核对。' : '这条记录已纳入当前版本，但在当前筛选范围外。筛选不会将它重新标记为未核验历史。' : '已采集到这一来源行，但尚未纳入经营计算。字段可解析只代表结构可读，不能替代业务口径核验。'}</p>
      {selectedRows.length > 0 && <>
        <div className="source-audit-record-tabs" aria-label="选择来源行">{selectedRows.map(row => <button type="button" key={row.sourceRow} aria-pressed={focusRow?.sourceRow === row.sourceRow} onClick={() => setSelectedRow(row.sourceRow)}><span>源行 {row.sourceRow}</span><small>{row.inCurrentScope ? '已纳入 · 当前范围' : row.includedInCalculation ? '已纳入 · 范围外' : '未纳入计算'}</small>{row.duplicateCandidate && <AlertCircle size={13} />}</button>)}</div>
        <div className="source-audit-inspector-grid"><div className="source-audit-fields"><div className="source-audit-fields-heading"><h4>源行 {focusRow?.sourceRow} 的字段状态</h4><span>仅显示披露状态</span></div>{available.inspectedMetricFields.map(field => { const state = focusRow?.metricCells[field] || 'missing'; return <div key={field}><span>{metricNames[field] || field}</span><strong className={state}><i />{stateNames[state]}</strong></div> })}</div><div className="source-audit-explanation"><h4>这组来源行能说明什么</h4><p>字段状态用于定位数据缺口，金额、曝光和比率原值不会出现在这张核验表里。</p><div className="source-audit-state-notes"><p><strong>已披露</strong><span>展示格式可解析，尚不代表业务口径已核准。</span></p><p><strong>展示为零</strong><span>原表显示为零，底层精确值仍未知。</span></p><p><strong>未披露</strong><span>保持未知，不补零、不借用邻行。</span></p><p><strong>格式待核对</strong><span>不猜测原值或单位，需回原表确认。</span></p></div>{selectedIssues.length > 0 && <div className="source-audit-selected-issues">{selectedIssues.map(issue => <p key={issue.id}><AlertCircle size={13} /><span>{issue.message}<small>{rowText(issue.sourceRows)}</small></span></p>)}</div>}</div></div>
        {selectedRows.length > 1 && <details className="source-audit-group-coverage"><summary>查看这组来源行的字段覆盖计数<ChevronDown size={13} /></summary><div><table><caption>计数仅针对所选周期与工具的 {selectedRows.length} 条来源行，不作经营合计。</caption><thead><tr><th scope="col">字段</th><th scope="col">已披露</th><th scope="col">展示为零</th><th scope="col">未披露</th><th scope="col">待核对</th></tr></thead><tbody>{available.inspectedMetricFields.map(field => { const coverage = selected.tool.metricCoverage[field]; return coverage && <tr key={field}><th scope="row">{metricNames[field] || field}</th><td>{coverage.present}</td><td>{coverage.zeroDisplayed}</td><td>{coverage.missing}</td><td>{coverage.invalidFormat}</td></tr> })}</tbody></table></div></details>}
      </>}
    </div>}

    {available.issues.length > 0 && <div className="source-audit-issues"><div><h3>需要回原表核对</h3><span>{available.issues.length} 项</span></div>{issues.map(issue => <article key={issue.id}><AlertCircle size={14} /><p>{issue.message}<small>{rowText(issue.sourceRows)}{issue.field && ` · ${metricNames[issue.field] || (issue.field === 'period' ? '原报表周期' : issue.field)}`}</small></p></article>)}{available.issues.length > 3 && <button className="text-button" onClick={() => setShowAllIssues(value => !value)}>{showAllIssues ? '收起核对项' : `查看其余 ${available.issues.length - 3} 项`}<ChevronDown size={13} /></button>}</div>}
    <footer className="source-audit-footer"><FileSearch size={15} /><p>这次核验没有启用历史趋势，也没有改变预算或经营计算。素材、批次和追投关系仍需对应的明细来源。</p></footer>
  </section>
}
