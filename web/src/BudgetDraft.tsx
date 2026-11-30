import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowRight, ChevronDown, CircleHelp, FileCheck2, Loader2, LockKeyhole, RotateCcw, SlidersHorizontal, Undo2, UnlockKeyhole } from 'lucide-react'
import type { Evidence, Filters, Summary } from './models'
import { activeFilters, api, downloadCsv, filterQuery, hasCurrency, jsonPost, measurementNote, money, percent, ratio, snapshot } from './models'
import { centShare, centsToAmount, displayCents, parseMoneyInput, sumMoneyInputs } from './moneyInput'
import { BudgetSessionCache, budgetSessionKey } from './budgetSession'
import BudgetScenarios from './BudgetScenarios'
import type { ScenarioComparison } from './BudgetScenarios'
import type { BudgetSessionContext, BudgetSessionDraft, BudgetSessionField } from './budgetSession'
import './budget-planning.css'

type Period = { start?: string; end?: string }
type Planning = { targetPeriod: Period | null; objective: string; basisNote: string; reviewOwner: string }
type Allocation = { channel: string; currentSpend: number; amount: number | null; share: number | null; change: number | null; changeRate: number | null; amountCents: number | null; upperLimit?: number | null; upperLimitCents?: number | null; lowerLimit?: number | null; lowerLimitCents?: number | null; fixedAmount?: number | null; fixedAmountCents?: number | null; belowMinimum?: boolean | null; fixedMismatch?: boolean | null; overLimit?: boolean; maxChangeExceeded?: boolean; assigned?: boolean; reason?: string; requiresReason?: boolean; reasonMissing?: boolean; changeComparisonStatus?: string }
type Draft = { scenarioComparison?: ScenarioComparison; datasetId: string; source: string; scope: Record<string, unknown>; totalBudget: number; totalBudgetCents: number; allocated: number; allocatedCents: number; unallocated: number; unallocatedCents: number; overAllocated: number; overAllocatedCents: number; allocations: Allocation[]; checks: { arithmeticReady?: boolean; [key: string]: unknown }; period?: Period | string[]; sourcePeriod?: Period; targetPeriod?: Period | null; planning?: Planning; planningReadiness?: { readyForReview: boolean; missing: string[] }; periodComparison?: { sourceDays: number; targetDays: number | null; sameDuration: boolean | null; status?: string; explanation?: string }; evidence: Evidence; warnings: string[]; method: string; status: 'draft'; requiresHumanReview: true; executed: false }
type Field = BudgetSessionField
type BudgetDraftProps = { summary: Summary; rootId: string; filters: Filters; notify: (message: string) => void; sessionCache: BudgetSessionCache; onSelectPeriod:(start:string,end:string)=>void }
const colors = ['#557e78', '#ad8d5d', '#7385a5', '#a38091', '#789575']
const readinessLabels: Record<string, string> = { 'targetPeriod.start': '目标开始日期', 'targetPeriod.end': '目标结束日期', objective: '本期目标', basisNote: '分配依据', reviewOwner: '复核人', amountConstraints: '金额与约束' }
const missingLabel = (value: string) => value.startsWith('allocations.') && value.endsWith('.reason') ? `${value.slice(12, -7)} 调整理由` : readinessLabels[value] || value
const knownCents = (value: number | null | undefined) => typeof value === 'number' && Number.isSafeInteger(value) ? BigInt(value) : null
const validDate = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`)) && new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value
const periodLabel = (period?: Period | null) => period?.start && period?.end ? `${period.start} — ${period.end}` : period?.start || period?.end ? `${period.start || '开始待补'} — ${period.end || '结束待补'}` : '目标期间待填写'

export default function BudgetDraft(props: BudgetDraftProps) {
  const { summary, rootId, filters } = props
  const context: BudgetSessionContext = { rootId, datasetId: summary.datasetId, source: summary.source, filterQuery: filterQuery(filters), channels: summary.channels.map(channel => channel.channel), referencePeriods: [{ start: summary.dateRange[0] || '', end: summary.dateRange[1] || '' }, ...(summary.periodSeries || []).map(period => ({ start: period.period_start, end: period.period_end }))] }
  return <BudgetDraftEditor key={budgetSessionKey(context)} {...props} sessionContext={context} />
}

function BudgetDraftEditor({ summary, rootId, filters, notify, sessionCache, sessionContext, onSelectPeriod }: BudgetDraftProps & { sessionContext: BudgetSessionContext }) {
  const context = useRef(sessionContext).current, generation = useRef(sessionCache.generation).current
  const [initial] = useState(() => sessionCache.get(context))
  const [total, setTotal] = useState(initial?.total ?? ''), [fields, setFields] = useState<Field[]>(() => initial?.fields ?? summary.channels.map(channel => ({ channel: channel.channel, amount: '', minimum: '', maximum: '', fixed: '', reason: '' })))
  const [verification, setVerification] = useState<{ draft: Draft; signature: string } | null>(null)
  const [busy, setBusy] = useState(false), [error, setError] = useState('')
  const [advanced, setAdvanced] = useState(!!initial?.maxChange), [openChannels, setOpenChannels] = useState<string[]>(() => initial?.fields.filter(field => field.minimum || field.maximum || field.fixed || field.reason).map(field => field.channel) ?? [])
  const [maxChange, setMaxChange] = useState(initial?.maxChange ?? ''), [start, setStart] = useState(initial?.start ?? ''), [end, setEnd] = useState(initial?.end ?? '')
  const [objective, setObjective] = useState(initial?.objective ?? ''), [basisNote, setBasisNote] = useState(initial?.basisNote ?? ''), [reviewOwner, setReviewOwner] = useState(initial?.reviewOwner ?? '')
  const [undo, setUndo] = useState<Field[] | null>(null)
  const [retained, setRetained] = useState(true)
  const latest = useRef<BudgetSessionDraft>({ total, fields, maxChange, start, end, objective, basisNote, reviewOwner })
  const request = useRef(0), controller = useRef<AbortController | null>(null)
  const filterKey = filterQuery(filters)
  function invalidate() { request.current += 1; controller.current?.abort(); setVerification(null); setBusy(false); setError('') }
  useLayoutEffect(() => {
    latest.current = { total, fields, maxChange, start, end, objective, basisNote, reviewOwner }
    setRetained(sessionCache.set(context, latest.current, generation))
  }, [sessionCache, context, generation, total, fields, maxChange, start, end, objective, basisNote, reviewOwner])
  useLayoutEffect(() => () => { sessionCache.set(context, latest.current, generation) }, [sessionCache, context, generation])
  useEffect(() => () => { request.current += 1; controller.current?.abort() }, [])
  const signature = JSON.stringify({ datasetId: summary.datasetId, rootId, source: summary.source, total, fields, maxChange, start, end, objective, basisNote, reviewOwner, filterKey })
  useEffect(() => { request.current += 1; controller.current?.abort(); setVerification(null); setBusy(false) }, [signature])
  const totalParsed = parseMoneyInput(total, true), totalCents = totalParsed.kind === 'valid' ? totalParsed.cents : null
  const allocated = sumMoneyInputs(fields.map(field => field.amount))
  const remainder = totalCents != null && allocated.cents != null ? totalCents - allocated.cents : null
  const needsPeriod = snapshot(summary) && summary.periodSeries?.length !== 1
  const currency = hasCurrency(summary), supported = snapshot(summary) && !needsPeriod
  const sourcePeriod: Period = summary.periodSeries?.length === 1 ? { start: summary.periodSeries[0].period_start, end: summary.periodSeries[0].period_end } : { start: summary.dateRange[0], end: summary.dateRange[1] }
  const planning: Planning = { targetPeriod: start || end ? { start, end } : null, objective: objective.trim(), basisNote: basisNote.trim(), reviewOwner: reviewOwner.trim() }
  const metadataMissing = [!start, !end, !objective.trim(), !basisNote.trim(), !reviewOwner.trim()].filter(Boolean).length
  const result = verification?.signature === signature ? verification.draft : null
  const formatPlan = (cents: bigint | null) => cents == null ? '—' : `${currency ? '¥' : ''}${displayCents(cents)}`
  function update(channel: string, key: keyof Omit<Field, 'channel'>, value: string) { invalidate(); setUndo(null); setFields(all => all.map(field => field.channel === channel ? { ...field, [key]: value, ...(key === 'fixed' && value.trim() ? { amount: value } : {}) } : field)) }
  function toggleDetails(channel: string) { setOpenChannels(all => all.includes(channel) ? all.filter(value => value !== channel) : [...all, channel]) }
  function toggleFixed(field: Field) {
    if (field.fixed.trim()) { update(field.channel, 'fixed', ''); notify(`${field.channel} 已解除固定金额，当前分配保留。`); return }
    const amount = parseMoneyInput(field.amount)
    if (amount.kind !== 'valid') { setError(`先为 ${field.channel} 填写明确金额，再将这笔金额固定。`); setOpenChannels(all => all.includes(field.channel) ? all : [...all, field.channel]); return }
    update(field.channel, 'fixed', centsToAmount(amount.cents)); notify(`${field.channel} 已按你填写的金额固定；历史份额起草也会保留它。`)
  }
  function constraintError(field: Field) {
    const min = parseMoneyInput(field.minimum), max = parseMoneyInput(field.maximum), fixed = parseMoneyInput(field.fixed)
    if ([min, max, fixed].some(value => value.kind === 'invalid')) return `${field.channel} 的金额约束格式无效，请检查最低额、上限与固定额。`
    if (min.kind === 'valid' && max.kind === 'valid' && min.cents > max.cents) return `${field.channel} 的最低金额不能超过上限。`
    if (fixed.kind === 'valid' && (min.kind === 'valid' && fixed.cents < min.cents || max.kind === 'valid' && fixed.cents > max.cents)) return `${field.channel} 的固定额须在最低金额和上限之间。`
    return ''
  }
  function validationError() {
    if (!supported) return '当前草案只支持已采集的飞书周报。'
    if (!currency) return '请先在“证据与接入”确认人民币元口径。'
    if (totalParsed.kind !== 'valid') return totalParsed.kind === 'invalid' ? totalParsed.error : '请先填写大于零的计划总预算。'
    if (!fields.length) return '当前筛选没有可分配工具。'
    if (allocated.invalid.length) return '部分工具金额无效。请使用非负金额、最多两位小数，单项不超过 10 亿元。'
    for (const field of fields) { const invalid = constraintError(field); if (invalid) return invalid }
    if (maxChange.trim()) { const value = parseMoneyInput(maxChange); if (value.kind !== 'valid' || value.cents > 10_000n) return '相对历史变动提示阈值需为 0–100%，最多两位小数。' }
    if (start && !validDate(start) || end && !validDate(end)) return '目标日期格式无效，请选择有效日期。'
    if (start && end && start > end) return '目标结束日期不能早于开始日期。'
    return ''
  }
  async function run(mode: 'custom' | 'historical_share') {
    const invalid = validationError(); if (invalid) { setError(invalid); return }
    setBusy(true); setError(''); setVerification(null)
    const id = ++request.current, submittedSignature = signature, abort = new AbortController()
    controller.current?.abort(); controller.current = abort
    const threshold = parseMoneyInput(maxChange)
    const limits = fields.filter(field => field.minimum.trim() || field.maximum.trim() || field.fixed.trim()).map(field => ({ channel: field.channel, ...(field.minimum.trim() ? { minAmount: field.minimum.trim() } : {}), ...(field.maximum.trim() ? { maxAmount: field.maximum.trim() } : {}), ...(field.fixed.trim() ? { fixedAmount: field.fixed.trim() } : {}) }))
    try {
      const body = { datasetId: rootId, filters: activeFilters(filters), totalBudget: total.trim(), mode, planning, ...(mode === 'custom' ? { allocations: fields.filter(field => field.amount.trim()).map(field => ({ channel: field.channel, amount: field.amount.trim(), reason: field.reason.trim() })) } : {}), ...(threshold.kind === 'valid' ? { maxChange: `${threshold.cents / 10_000n}.${String(threshold.cents % 10_000n).padStart(4, '0')}` } : {}), ...(limits.length ? { limits } : {}), ...(sourcePeriod.start && sourcePeriod.end ? { period: sourcePeriod } : {}) }
      const draft = await api<Draft>('/api/budget-draft', { ...jsonPost(body), signal: abort.signal })
      if (id !== request.current || abort.signal.aborted) return
      const expected = activeFilters(filters)
      if (draft.datasetId !== rootId || draft.source !== summary.source || !draft.scope || Object.keys(draft.scope).length !== Object.keys(expected).length || Object.entries(expected).some(([key, value]) => draft.scope[key] !== value) || draft.evidence?.datasetId !== summary.datasetId || draft.status !== 'draft' || draft.executed !== false) throw new Error('草案对应的数据版本或范围已变化，请刷新后重新校验。')
      if (draft.allocations.some(allocation => allocation.amountCents != null && (!Number.isSafeInteger(allocation.amountCents) || allocation.amountCents < 0))) throw new Error('返回金额超出安全分币范围，未填入草案。')
      if (mode === 'historical_share') {
        const nextFields = fields.map(field => { const allocation = draft.allocations.find(value => value.channel === field.channel); const cents = knownCents(allocation?.amountCents); return { ...field, amount: cents == null ? '' : centsToAmount(cents) } })
        invalidate(); setUndo(fields); setFields(nextFields)
        notify('已保留固定额与最低额，在上限内按历史份额填入；检查理由后重新校验。')
      } else setVerification({ draft, signature: submittedSignature })
    } catch (reason) { if (id === request.current && !abort.signal.aborted) setError(reason instanceof Error ? reason.message : '草案校验未完成。') }
    finally { if (id === request.current) setBusy(false) }
  }
  function useReference(allocations: { channel: string; amountCents: number }[]) {
    if (allocations.length !== fields.length || allocations.some(row => !Number.isSafeInteger(row.amountCents) || row.amountCents < 0 || !fields.some(field => field.channel === row.channel))) { setError('参考方案与当前工具不一致，请重新核对。'); return }
    invalidate(); setUndo(fields)
    setFields(all => all.map(field => ({ ...field, amount: centsToAmount(BigInt(allocations.find(row => row.channel === field.channel)!.amountCents)) })))
    notify('参考金额已填入，原有理由保留。请核对调整理由后重新校验。')
  }
  function fillRemainder(field: Field) {
    const invalid = constraintError(field)
    if (invalid) { setError(invalid); return }
    if (field.fixed.trim() || remainder == null || remainder <= 0n || allocated.invalid.length) return
    const current = parseMoneyInput(field.amount), cap = parseMoneyInput(field.maximum), minimum = parseMoneyInput(field.minimum)
    const currentCents = current.kind === 'valid' ? current.cents : 0n
    const capacity = cap.kind === 'valid' ? cap.cents - currentCents : remainder
    if (capacity <= 0n) { setError(`${field.channel} 当前已达到或超过你声明的上限，未继续分配。`); return }
    const addition = remainder < capacity ? remainder : capacity
    if (minimum.kind === 'valid' && currentCents + addition < minimum.cents) { setError(`${field.channel} 的剩余可分配金额不足以达到最低额，未修改金额。`); return }
    const next = centsToAmount(currentCents + addition)
    if (parseMoneyInput(next).kind !== 'valid') { setError('本项金额将超过允许上限，未继续分配。'); return }
    invalidate(); setUndo(fields); setFields(all => all.map(value => value.channel === field.channel ? { ...value, amount: next } : value))
    notify(`已由你将 ${formatPlan(addition)} 分配给 ${field.channel}${addition < remainder ? '，达到上限后保留其余余额' : ''}；需重新校验。`)
  }
  function resetUnfixed() { invalidate(); setUndo(fields); setFields(all => all.map(field => ({ ...field, amount: field.fixed.trim() ? field.fixed : '' }))); notify('已清空未固定工具的分配；固定金额与约束保留。') }
  function undoAmounts() { if (!undo) return; invalidate(); setFields(undo); setUndo(null); notify('已撤销上一次金额批量修改；需重新校验。') }
  function focusReason(channel: string) { setOpenChannels(all => all.includes(channel) ? all : [...all, channel]); requestAnimationFrame(() => { const input = document.getElementById(`planning-reason-${fields.findIndex(field => field.channel === channel)}`); input?.focus({ preventScroll: true }); input?.scrollIntoView({ block: 'center', behavior: window.matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth' }) }) }
  function exportDraft() {
    if (!result) return
    downloadCsv('AdMatrix-下一期人工预算草案.csv', ['工具', '人工草案金额', '人工草案分币', '草案份额', '历史花费参考_约数', '相对源参考变化金额_约数', '相对源参考变化比例_约数', '变化比较状态', '最低额', '最低额分币', '上限', '上限分币', '固定额', '固定额分币', '低于最低额', '超上限', '固定额不符', '超历史变动提示阈值', '工具调整理由', '理由待补', '计划总预算', '计划总预算分币', '历史参考开始', '历史参考结束', '目标开始', '目标结束', '本期目标', '分配依据', '复核人', '金额约束校验', '复核资料齐备', '资料待补', '已分配分币', '未分配分币', '超额分币', '总体状态', '复核警告', 'datasetId', '筛选范围', 'source_url', 'source_precision', '源期间天数', '目标期间天数', '比较说明', '草案性质', 'measurement_note'], result.allocations.map(allocation => [allocation.channel, allocation.amount, allocation.amountCents, allocation.share, allocation.currentSpend, allocation.change, allocation.changeRate, allocation.changeComparisonStatus, allocation.lowerLimit, allocation.lowerLimitCents, allocation.upperLimit, allocation.upperLimitCents, allocation.fixedAmount, allocation.fixedAmountCents, allocation.belowMinimum, allocation.overLimit, allocation.fixedMismatch, allocation.maxChangeExceeded, allocation.reason, allocation.reasonMissing, result.totalBudget, result.totalBudgetCents, result.sourcePeriod?.start, result.sourcePeriod?.end, result.targetPeriod?.start, result.targetPeriod?.end, result.planning?.objective, result.planning?.basisNote, result.planning?.reviewOwner, result.checks, result.planningReadiness?.readyForReview, result.planningReadiness?.missing.join('；'), result.allocatedCents, result.unallocatedCents, result.overAllocatedCents, result.status, result.warnings.join('；'), result.evidence.datasetId, result.scope, summary.provenance?.url, summary.provenance?.precision, result.periodComparison?.sourceDays, result.periodComparison?.targetDays, result.periodComparison?.explanation, '人工讨论草案；未批准；需人工复核；未执行；不预测收益', measurementNote(summary)]))
  }
  return <section className="desk budget-desk planning-desk"><header className="desk-heading product-desk-heading"><div><div className="eyebrow">BUDGET / NEXT PERIOD</div><h1>预算草案</h1><p>填写目标、固定费用和分配金额，核对后交业务人员复核。</p></div><span className="status-badge"><i />人工草案 · 未执行</span></header>
    {needsPeriod ? <div className="budget-period-choice"><div><strong>先选一周作为参考</strong><p>当前包含多个周期。选择一个完整周报，再与下一期预算比较。</p></div><div>{[...(summary.periodSeries || [])].reverse().map(period=><button className="button" key={period.period_start} onClick={()=>onSelectPeriod(period.period_start,period.period_end)}>{period.period_start} 至 {period.period_end}<ArrowRight size={13}/></button>)}</div></div> : !supported && <p className="small-notice planning-unsupported">本页使用完整周报起草预算。可回工作台体验独立合成周报，或查看自己的来源底稿。</p>}
    <div className="planning-reference-strip"><div><span>历史参考期</span><strong>{sourcePeriod.start && sourcePeriod.end ? periodLabel(sourcePeriod) : '当前没有完整参考期'}</strong><small>{fields.length} 项当前筛选工具 · 花费 {money(summary.kpis.spend, summary)}</small></div><ArrowRight size={18} /><div><span>本次计划期</span><strong>{periodLabel(planning.targetPeriod)}</strong><small>独立填写，不把历史周报日期自动当作下一期</small></div></div>
    <p className={`planning-session-note ${retained ? '' : 'retention-unavailable'}`} role="status">{retained ? `${initial ? '已找回这个范围的填写内容，返回后仍需重新校验。' : '切换工作区后，返回同一数据范围可继续填写。'} 内容仅在本次页面会话内保留，刷新或更换数据版本会清除。` : '填写内容超过本次页面的保留容量，或会话已重置。当前内容仍可编辑；离开页面前请先核对并导出草案。'}</p>
    <div className="budget-board"><section className="budget-total-card"><div className="section-heading"><h2>计划总预算</h2><span>{currency ? '人民币 · 元' : '金额单位待确认'}</span></div><label className="budget-total-input"><span>{currency ? '¥' : ''}</span><input aria-label="计划总预算" type="text" inputMode="decimal" autoComplete="off" placeholder="输入金额" value={total} aria-invalid={totalParsed.kind === 'invalid'} onChange={event => { invalidate(); setTotal(event.target.value) }} /></label>{totalParsed.kind === 'invalid' && <p className="planning-input-error">{totalParsed.error}</p>}<div className="budget-balance"><span>已分配<strong>{formatPlan(allocated.cents)}</strong><small>{allocated.assigned} / {fields.length} 项已填写</small></span><span className={remainder != null && remainder < 0n ? 'negative' : ''}>{remainder != null && remainder < 0n ? '超出预算' : '待分配'}<strong>{formatPlan(remainder == null ? null : remainder < 0n ? -remainder : remainder)}</strong><small>{allocated.invalid.length ? '先修正无效金额再计算余额' : '按分核对，不补未知金额'}</small></span></div><div className={`allocation-meter ${allocated.invalid.length ? 'invalid-meter' : ''}`} aria-label={allocated.invalid.length ? '金额无效，暂不显示比例' : '预算分配比例'}>{!allocated.invalid.length && fields.map((field, index) => { const amount = parseMoneyInput(field.amount), share = centShare(amount.kind === 'valid' ? amount.cents : null, totalCents); return <i key={field.channel} style={{ width: `${share.width}%`, background: colors[index % colors.length] }} /> })}</div>
      <div className="planning-period-inputs"><h3>这份草案用在哪一期</h3><div><label>目标开始<input aria-label="目标开始日期" type="date" value={start} onChange={event => { invalidate(); setStart(event.target.value) }} /></label><label>目标结束<input aria-label="目标结束日期" type="date" min={start || undefined} value={end} onChange={event => { invalidate(); setEnd(event.target.value) }} /></label></div><label className="planning-objective">本期目标<input aria-label="本期目标" type="text" maxLength={180} placeholder="如：新品种草与搜索承接，分别复盘" value={objective} onChange={event => { invalidate(); setObjective(event.target.value) }} /></label></div>
      <details className="planning-notes"><summary>分配依据与复核人<span>{metadataMissing ? `${metadataMissing} 项资料待补` : '资料已填写'}<ChevronDown size={13} /></span></summary><label>分配依据<textarea aria-label="分配依据" maxLength={1000} rows={3} placeholder="写清素材安排、已知费用或业务判断，方便同事接着讨论。" value={basisNote} onChange={event => { invalidate(); setBasisNote(event.target.value) }} /></label><label>复核人<input aria-label="复核人" type="text" maxLength={120} placeholder="填写负责复核的同事；不会发送通知" value={reviewOwner} onChange={event => { invalidate(); setReviewOwner(event.target.value) }} /></label></details>
      <div className="budget-seed-actions"><button className="button" disabled={busy || !supported || !currency || !fields.length} onClick={() => void run('historical_share')}><RotateCcw size={14} />在约束内按历史份额起草</button><button className="text-button planning-reset" disabled={busy || !fields.length} onClick={resetUnfixed}>清空未固定分配</button>{undo && <button className="text-button planning-undo" onClick={undoAmounts}><Undo2 size={13} />撤销上次金额修改</button>}</div><p className="draft-hint"><CircleHelp size={13} />固定额和最低额先保留，剩余再按历史权重分配。历史份额只是你选择的起点，不使用 ROI 排名。</p><button className="text-button planning-threshold-toggle" aria-expanded={advanced} onClick={() => setAdvanced(value => !value)}><SlidersHorizontal size={14} />历史变动提示阈值<ChevronDown size={13} /></button>{advanced && <div className="draft-advanced"><label>相对历史花费的变动提示（%）<input aria-label="相对历史变动提示阈值" type="text" inputMode="decimal" value={maxChange} onChange={event => { invalidate(); setMaxChange(event.target.value) }} placeholder="可选，0–100；留空不设" /></label><small>若目标期与历史期长短不同，将暂停比例阈值比较；它也不能解释效果好坏。</small></div>}</section>
      <section className="budget-allocation-board"><div className="section-heading"><h2>逐项讨论分配</h2><span>{fields.length} 个当前工具 · 未填写和 0 元分开保留</span></div><div className="budget-channel-cards">{fields.map((field, index) => { const historical = summary.channels.find(channel => channel.channel === field.channel), historicalShare = ratio(historical?.spend, summary.kpis.spend), parsed = parseMoneyInput(field.amount), plannedShare = centShare(parsed.kind === 'valid' ? parsed.cents : null, totalCents), locked = !!field.fixed.trim(), opened = openChannels.includes(field.channel), constraintCount = [field.minimum.trim(), field.maximum.trim(), field.fixed.trim()].filter(Boolean).length; return <article key={field.channel} className={`budget-channel-card ${locked ? 'planning-locked' : ''}`} style={{ '--channel-color': colors[index % colors.length] } as React.CSSProperties}>
        <div className="allocation-channel-heading"><span><i />{field.channel}</span><button className={`planning-lock-button ${locked ? 'locked' : ''}`} aria-label={`${locked ? '解除' : '设置'} ${field.channel} 固定金额`} aria-pressed={locked} onClick={() => toggleFixed(field)}>{locked ? <LockKeyhole size={12} /> : <UnlockKeyhole size={12} />}{locked ? '已固定' : '固定金额'}</button></div><label className="allocation-input"><span>{currency ? '¥' : ''}</span><input aria-label={`${field.channel} 人工草案金额`} aria-invalid={parsed.kind === 'invalid'} aria-describedby={locked ? `fixed-note-${index}` : undefined} type="text" inputMode="decimal" autoComplete="off" readOnly={locked} placeholder="待分配" value={field.amount} onChange={event => update(field.channel, 'amount', event.target.value)} /><small>{plannedShare.text}</small></label>{locked && <p id={`fixed-note-${index}`} className="planning-fixed-note">你设置的固定额。可在下方修改，或点“已固定”解除。</p>}{parsed.kind === 'invalid' && <p className="planning-input-error">{parsed.error}</p>}<div className="share-comparison"><div><i style={{ width: `${Math.max(0, Math.min(100, (historicalShare || 0) * 100))}%` }} /></div><div><i style={{ width: `${plannedShare.width}%` }} /></div></div><div className="allocation-reference"><span>历史花费 {money(historical?.spend, summary)}</span><strong>≈ {percent(historicalShare, 1)}</strong></div>
        {!locked && remainder != null && remainder > 0n && !allocated.invalid.length && <button className="planning-fill-remainder" onClick={() => fillRemainder(field)}>把剩余分配到此项 <ArrowRight size={12} /></button>}
        <button className="planning-constraints-toggle" aria-expanded={opened} aria-controls={`constraints-${index}`} onClick={() => toggleDetails(field.channel)}><span>约束与调整理由<small>{constraintCount ? `${constraintCount} 项金额约束` : '金额约束未声明'}{field.reason.trim() ? ' · 已填理由' : ''}</small></span><ChevronDown size={14} /></button>{opened && <div id={`constraints-${index}`} className="planning-tool-details"><div className="planning-bound-inputs"><label>最低金额<input aria-label={`${field.channel} 最低金额`} type="text" inputMode="decimal" placeholder="未声明" value={field.minimum} onChange={event => update(field.channel, 'minimum', event.target.value)} /></label><label>金额上限<input aria-label={`${field.channel} 金额上限`} type="text" inputMode="decimal" placeholder="未声明" value={field.maximum} onChange={event => update(field.channel, 'maximum', event.target.value)} /></label></div>{locked && <label className="planning-fixed-editor">固定金额<input aria-label={`${field.channel} 固定金额`} type="text" inputMode="decimal" value={field.fixed} onChange={event => update(field.channel, 'fixed', event.target.value)} /><small>编辑后同步更新本项分配。固定费用由你明确填写。</small></label>}<label>这项调整的理由<textarea id={`planning-reason-${index}`} aria-label={`${field.channel} 调整理由`} maxLength={500} rows={2} placeholder="如：已确认合作费用，或根据素材追投安排调整。" value={field.reason} onChange={event => update(field.channel, 'reason', event.target.value)} /></label></div>}
      </article> })}{!fields.length && <div className="empty-inline">当前范围没有工具，可先调整全局筛选。</div>}</div><div className="allocation-legend"><span><i />历史份额</span><span><i />人工草案份额</span><span>份额对照，不表示收益预测</span></div><div className="budget-check-action"><p>金额可先核对；目标、依据、复核人及调整理由另列资料。修改后需重新校验。</p><button className="button primary" disabled={busy || !supported || !currency || !fields.length} onClick={() => void run('custom')}>{busy ? <Loader2 size={15} className="spin" /> : <FileCheck2 size={15} />}{busy ? '校验中' : '核对金额与资料'}<ArrowRight size={14} /></button></div>{!currency && <p className="small-notice">先在“证据与接入”核对金额单位，之后可校验人民币预算草案。</p>}{error && <p className="error-banner" role="alert">{error}</p>}</section>
    </div>
    {result && <section className="draft-result planning-result"><div className="section-heading"><h2><FileCheck2 size={17} />这份草案核对到了哪一步</h2><button className="button" onClick={exportDraft}><ArrowDownToLine size={14} />导出讨论草案</button></div><div className="planning-readiness"><div className={result.checks.arithmeticReady ? 'checked' : 'pending'}><span>金额与约束</span><strong>{result.checks.arithmeticReady ? '金额约束已核对' : '金额约束待修正'}</strong><small>总额与已声明的最低额、上限、固定额</small></div><div className={result.planningReadiness?.readyForReview ? 'checked' : 'pending'}><span>讨论资料</span><strong>{result.planningReadiness?.readyForReview ? '复核资料齐备' : '还有资料待补'}</strong><small>{result.planningReadiness?.missing.filter(value => value !== 'amountConstraints').map(missingLabel).join('、') || (result.checks.arithmeticReady ? '资料已登记，仍待人工复核' : '先修正金额与约束，再交复核')}</small></div></div><div className="planning-result-period"><span>历史参考 {periodLabel(result.sourcePeriod || sourcePeriod)}</span><ArrowRight size={14} /><strong>目标 {periodLabel(result.targetPeriod)}</strong>{result.periodComparison?.sameDuration === false && <small>期间长短不同，比例阈值比较已暂停；不能直接作环比。</small>}</div><div className="draft-check-values"><span>计划总额<strong>{formatPlan(knownCents(result.totalBudgetCents))}</strong></span><span>已分配<strong>{formatPlan(knownCents(result.allocatedCents))}</strong></span><span>未分配<strong>{formatPlan(knownCents(result.unallocatedCents))}</strong></span><span className={result.overAllocatedCents > 0 ? 'negative' : ''}>超额<strong>{formatPlan(knownCents(result.overAllocatedCents))}</strong></span></div><div className="draft-checks">{result.allocations.map(allocation => { const checks = [allocation.assigned === false ? '尚未分配' : '', allocation.belowMinimum ? '低于最低额' : '', allocation.overLimit ? '超过上限' : '', allocation.fixedMismatch ? '固定额不符' : '', allocation.maxChangeExceeded ? '历史变化提示需复核' : '', allocation.reasonMissing ? '调整理由待补' : ''].filter(Boolean); return <div key={allocation.channel}><strong>{allocation.channel}{allocation.reason && <small>{allocation.reason}</small>}</strong><span>{checks.join(' · ') || '金额已登记'}{allocation.reasonMissing && <button className="planning-fix-reason" onClick={() => focusReason(allocation.channel)}>补充理由 <ArrowRight size={11} /></button>}</span><span>{formatPlan(knownCents(allocation.amountCents))}</span></div> })}</div>{result.warnings?.length > 0 && <details className="technical-details"><summary>复核时一并注意（{result.warnings.length}）</summary><ul>{result.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul></details>}<p className="draft-result-foot">待人工复核，未批准、未向广告平台写入。历史变化提示仍需复核。未声明约束不等于实际没有约束；库存、权限与审批仍需业务核对。</p><details className="technical-details"><summary>查看校验证据</summary><pre>{JSON.stringify({ checks: result.checks, sourcePeriod: result.sourcePeriod, targetPeriod: result.targetPeriod, planning: result.planning, planningReadiness: result.planningReadiness, evidence: result.evidence, method: result.method, status: result.status, executed: result.executed }, null, 2)}</pre></details></section>}
    {result?.scenarioComparison && <BudgetScenarios key={signature} comparison={result.scenarioComparison} onUse={useReference} />}
  </section>
}
