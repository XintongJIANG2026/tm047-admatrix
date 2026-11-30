import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUpRight, CalendarDays, Check, ChevronDown, Database, FileText, Filter, FlaskConical, House, Layers3, MessageSquareText, Network, RefreshCw, RotateCcw, Search, SlidersHorizontal, Table2, X } from 'lucide-react'
import WorkspaceHome from './WorkspaceHome'
import Assistant from './Assistant'
import SpatialMap from './SpatialMap'
import Ledger from './Ledger'
import BudgetDraft from './BudgetDraft'
import QuestionDesk from './QuestionDesk'
import SourcesDesk from './SourcesDesk'
import ResearchLab from './ResearchLab'
import { BudgetSessionCache } from './budgetSession'
import { ReviewNotesSession } from './reviewNotesModels'
import type { ReviewNoteRequest, ReviewNoteSeed } from './reviewNotesModels'
import type { ContractPayload } from './ContractForm'
import type { ConnectionData, Filters, KnowledgeGraph, Summary } from './models'
import { activeFilters, api, blankFilters, filterQuery, jsonPost, scopeLabel, snapshot, sourceLabel, weekly } from './models'
export type { RevenueCoverage, Metrics, DataContract, PeriodMetric, Provenance, Summary } from './models'

type View = 'home' | 'map' | 'ledger' | 'draft' | 'ask' | 'sources' | 'lab'
const navigation = [{ id: 'home', label: '工作台', icon: House }, { id: 'ledger', label: '投放复盘', icon: Table2 }, { id: 'draft', label: '预算比较', icon: SlidersHorizontal }, { id: 'map', label: '关系图谱', icon: Network }, { id: 'ask', label: '问数', icon: MessageSquareText }, { id: 'sources', label: '数据来源', icon: FileText }, { id: 'lab', label: '验证台', icon: FlaskConical }] as const

export default function App() {
  const [view, setView] = useState<View>('home')
  const [catalog, setCatalog] = useState<Summary | null>(null)
  const [summary, setSummary] = useState<Summary | null>(null)
  const [connections, setConnections] = useState<ConnectionData | null>(null)
  const [filters, setFilters] = useState<Filters>(blankFilters)
  const [filterDraft, setFilterDraft] = useState<Filters>(blankFilters)
  const [filterOpen, setFilterOpen] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [graph, setGraph] = useState<KnowledgeGraph | null>(null)
  const [graphError, setGraphError] = useState('')
  const [graphVersion, setGraphVersion] = useState(0)
  const [uploading, setUploading] = useState(false)
  const [toast, setToast] = useState('')
  const [askSeed, setAskSeed] = useState<{ text: string; key: number } | null>(null)
  const [assistantSeed, setAssistantSeed] = useState<{ text: string; key: number } | null>(null)
  const [reviewNoteSeed, setReviewNoteSeed] = useState<ReviewNoteSeed | null>(null)
  const reviewSeedId = useRef(0), reviewNotesSession = useRef(new ReviewNotesSession())
  const refreshId = useRef(0), filterPanel = useRef<HTMLDivElement>(null)
  const budgetSessionCache = useRef<BudgetSessionCache | null>(null)
  if (budgetSessionCache.current === null) budgetSessionCache.current = new BudgetSessionCache()
  const budgetRootIdentity = useRef<string | null>(null)
  const scope = filterQuery(filters)
  const current = summary || catalog
  const activeCount = Object.keys(activeFilters(filters)).length
  function commitCatalog(next: Summary) {
    const identity = JSON.stringify([next.datasetId, next.source])
    if (budgetRootIdentity.current !== null && budgetRootIdentity.current !== identity) { budgetSessionCache.current?.clear(); setReviewNoteSeed(null) }
    budgetRootIdentity.current = identity
    setCatalog(next)
  }
  async function refresh() {
    const id = ++refreshId.current
    setLoading(true); setError('')
    const result = await Promise.allSettled([api<Summary>('/api/summary'), api<ConnectionData>('/api/connectors')])
    if (id !== refreshId.current) return
    if (result[0].status === 'fulfilled') commitCatalog(result[0].value)
    else { setError(result[0].reason instanceof Error ? result[0].reason.message : '无法读取本地数据。'); setSummary(null); setLoading(false) }
    if (result[1].status === 'fulfilled') setConnections(result[1].value)
  }
  useEffect(() => { void refresh() }, [])
  useEffect(() => {
    if (!catalog) return
    let stale = false
    setSummary(null); setLoading(true); setError('')
    if (!scope) { setSummary(catalog); setLoading(false); return }
    api<Summary>(`/api/summary?${scope}`).then(s => { if (!stale) setSummary(s) }).catch(e => { if (!stale) setError(e.message || '无法读取当前筛选。') }).finally(() => { if (!stale) setLoading(false) })
    return () => { stale = true }
  }, [scope, catalog])
  useEffect(() => {
    let stale = false
    setGraph(null); setGraphError('')
    if (!summary) return
    api<KnowledgeGraph>(`/api/knowledge-graph${scope ? '?' + scope : ''}`).then(g => { if (!stale) setGraph(g) }).catch(e => { if (!stale) setGraphError(e.message || '图谱服务未连接。') })
    return () => { stale = true }
  }, [summary?.datasetId, scope, graphVersion])
  useEffect(() => { if (!toast) return; const id = setTimeout(() => setToast(''), 4500); return () => clearTimeout(id) }, [toast])
  useEffect(() => { const handler = (e: KeyboardEvent) => { if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setAssistantSeed({ text: '', key: Date.now() }); setFilterOpen(false) } if (e.key === 'Escape') setFilterOpen(false) }; window.addEventListener('keydown', handler); return () => window.removeEventListener('keydown', handler) }, [])
  useEffect(() => {
    if (!filterOpen) return
    const old = document.activeElement as HTMLElement | null, panel = filterPanel.current
    const focusable = () => [...(panel?.querySelectorAll<HTMLElement>('button:not(:disabled),input,select,a[href]') || [])]
    focusable()[0]?.focus()
    const trap = (e: KeyboardEvent) => { if (e.key !== 'Tab') return; const list = focusable(), first = list[0], last = list[list.length - 1]; if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus() } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus() } }
    document.addEventListener('keydown', trap); return () => { document.removeEventListener('keydown', trap); old?.focus() }
  }, [filterOpen])
  useLayoutEffect(() => { window.scrollTo({ top: 0, left: 0, behavior: 'instant' }) }, [view])
  function navigate(next: View) { setView(next); setFilterOpen(false); if (next === 'ask') setAskSeed(null) }
  function ask(text: string) { setAssistantSeed({ text, key: Date.now() }); setFilterOpen(false) }
  async function loadDemo() { if (!catalog) return; try { const next=await api<Summary>('/api/demo-weekly',jsonPost({datasetId:catalog.datasetId})); setFilters(blankFilters); commitCatalog(next); setSummary(next); setToast('已载入独立合成周报，可完整体验；不代表公司业绩。') } catch(e) { setToast(e instanceof Error?e.message:'示例载入未完成。') } }
  function acceptSource(next:Summary) { refreshId.current+=1; setFilters(blankFilters); commitCatalog(next); setSummary(next); void api<ConnectionData>('/api/connectors').then(setConnections).catch(()=>{}); setToast('已启用核对后的飞书 API 周报，所有工作区使用新底稿。') }
  function note(request: ReviewNoteRequest) { if (!catalog) return; setReviewNoteSeed({ ...request, key: ++reviewSeedId.current, rootId: catalog.datasetId, source: catalog.source, scope: activeFilters(filters) }); navigate('sources') }
  function applyFilters(value: Filters) { if (filterQuery(value) === scope) { setFilterOpen(false); return } setSummary(null); setLoading(true); setFilters(value); setFilterOpen(false) }
  async function upload(file: File) {
    if (!/\.(csv|xlsx)$/i.test(file.name)) { setToast('请选择 .csv 或 .xlsx 文件。'); return }
    if (file.size > 15 * 1024 * 1024) { setToast('文件超过 15 MB，请拆分后导入。'); return }
    setUploading(true)
    try { const data = await api<Summary | { summary: Summary }>('/api/import', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name) }, body: file }); const next = 'datasetId' in data ? data : data.summary; refreshId.current += 1; setFilters(blankFilters); commitCatalog(next); setSummary(next); setToast(`已导入 ${file.name}；请核对新文件口径。`) }
    catch (e) { setToast(e instanceof Error ? e.message : '导入未完成。') }
    finally { setUploading(false) }
  }
  async function saveContract(payload: ContractPayload) { if (!catalog) return; const result = await api<Summary>('/api/contract', jsonPost({ ...payload, datasetId: catalog.datasetId })); commitCatalog(result); setToast('已保存你核对的数据口径。') }
  function rowFilter(kind: 'channel' | 'product' | 'period', value: string, end?: string) { applyFilters(kind === 'period' ? { ...filters, start: value, end: end || value } : { ...filters, [kind]: value }) }
  const globalRange = filters.start || filters.end ? `${filters.start || catalog?.dateRange[0] || ''} — ${filters.end || catalog?.dateRange[1] || ''}` : scopeLabel(catalog)
  return <div className={`spatial-app view-${view}`}><a className="skip-link" href="#workspace-main">跳到工作区</a><header className="floating-topbar"><button className="workspace-switch glass" onClick={() => navigate('home')} aria-label="返回星衡工作台"><Layers3 size={17} strokeWidth={1.6} /><strong>星衡<span>AdMatrix</span></strong></button><div className="global-context glass"><button className="period-control" onClick={() => { setFilterDraft(filters); setFilterOpen(true) }} aria-expanded={filterOpen}><CalendarDays size={15} /><span>{globalRange}</span><ChevronDown size={12} /></button><i className="topbar-divider" /><button className="scope-control" aria-label={`全局筛选：${filters.channel || filters.product || '全部数据'}`} onClick={() => { setFilterDraft(filters); setFilterOpen(true) }}><Filter size={14} /><span>{filters.channel || filters.product || '全部数据'}{activeCount > 0 && <b>{activeCount}</b>}</span><ChevronDown size={12} /></button></div><button className={`global-source glass ${snapshot(current) ? 'real' : ''}`} onClick={() => navigate('sources')} aria-label={`查看来源与口径：${sourceLabel(current)}`} title="查看来源与口径"><i /><span>{sourceLabel(current)}</span><ArrowUpRight size={12} /></button><button className="topbar-refresh glass icon-button" aria-label="刷新本地视图" title="刷新本地视图；不是飞书同步" disabled={loading} onClick={() => void refresh()}><RefreshCw size={16} className={loading ? 'spin' : ''} /></button></header>
    <main id="workspace-main" className="workspace-main" tabIndex={-1} aria-busy={loading}>{loading ? <div className="workspace-loading"><div className="loading-orbit"><Database size={25} strokeWidth={1.5} /><i /><i /></div><strong>正在读取本地数据</strong><span>保留当前来源、范围与口径</span></div> : error || !summary || !catalog ? <div className="workspace-error"><Database size={33} strokeWidth={1.2} /><h1>暂时无法读取此范围</h1><p>{error || '没有可用数据。'}</p><div><button className="button primary" onClick={() => void refresh()}><RefreshCw size={14} />重读本地数据</button>{activeCount > 0 && <button className="button" onClick={() => applyFilters(blankFilters)}><RotateCcw size={14} />重置范围</button>}</div></div> : view === 'home' ? <WorkspaceHome summary={summary} connections={connections} graph={graph} onDemo={() => void loadDemo()} onNavigate={navigate} onAsk={ask} /> : view === 'map' ? <SpatialMap graph={graph} summary={summary} error={graphError} onRetry={() => setGraphVersion(v => v + 1)} onAsk={ask} onLedger={() => navigate('ledger')} onBudget={() => navigate('draft')} onSources={() => navigate('sources')} /> : view === 'ledger' ? <Ledger summary={summary} filters={filters} onAsk={ask} onSources={() => navigate('sources')} onFilter={rowFilter} onNote={note} /> : view === 'draft' ? <BudgetDraft key={summary.datasetId} summary={summary} rootId={catalog.datasetId} filters={filters} notify={setToast} sessionCache={budgetSessionCache.current} onSelectPeriod={(start,end)=>applyFilters({...filters,start,end})} /> : view === 'ask' ? <QuestionDesk key={summary.datasetId} summary={summary} filters={filters} connections={connections} seed={askSeed} notify={setToast} /> : view === 'lab' ? <ResearchLab /> : <SourcesDesk summary={summary} catalog={catalog} filters={filters} connections={connections} uploading={uploading} upload={upload} refresh={() => void refresh()} saveContract={saveContract} onNote={note} reviewSeed={reviewNoteSeed} onReviewSeedConsumed={key => setReviewNoteSeed(value => value?.key === key ? null : value)} reviewSession={reviewNotesSession.current} onActivated={acceptSource} />}</main>
    <nav className="floating-dock glass" aria-label="工作区"><div className="dock-items">{navigation.map(({ id, label, icon: Icon }) => <button key={id} className={view === id ? 'active' : ''} aria-current={view === id ? 'page' : undefined} onClick={() => navigate(id)} title={label}><span><Icon size={20} strokeWidth={1.7} /></span><strong>{label}</strong>{view === id && <i />}</button>)}</div><span className="dock-divider" /><button className="dock-search" aria-label="打开问数，快捷键 Command K" title="问数 ⌘K" onClick={() => ask('')}><Search size={18} /><kbd>⌘K</kbd></button></nav>
    {summary && !loading && !error && <Assistant summary={summary} filters={filters} connections={connections} seed={assistantSeed} notify={setToast} onExpand={() => navigate('ask')} />}
    {filterOpen && <div className="filter-layer"><button className="filter-scrim" aria-label="关闭范围筛选" onClick={() => setFilterOpen(false)} /><div ref={filterPanel} className="scope-popover glass" role="dialog" aria-modal="true" aria-label="全局期间与维度筛选"><div className="scope-popover-heading"><span><Filter size={16} />全局数据范围</span><button className="icon-button" aria-label="关闭筛选" onClick={() => setFilterOpen(false)}><X size={17} /></button></div><p>地图、账本、问数和预算草案使用同一范围。</p><div className="scope-date-inputs"><label>开始日期<input type="date" value={filterDraft.start || catalog?.dateRange[0] || ''} onChange={e => setFilterDraft(f => ({ ...f, start: e.target.value }))} /></label><span>—</span><label>结束日期<input type="date" min={filterDraft.start || undefined} value={filterDraft.end || catalog?.dateRange[1] || ''} onChange={e => setFilterDraft(f => ({ ...f, end: e.target.value }))} /></label></div>{weekly(catalog) && <div className="scope-weekly-note">周报仅按完整原周期筛选，不拆分成每日。</div>}<label className="scope-select">{snapshot(catalog) ? '投放工具' : '渠道'}<select value={filterDraft.channel} onChange={e => setFilterDraft(f => ({ ...f, channel: e.target.value }))}><option value="">全部{snapshot(catalog) ? '工具' : '渠道'}</option>{catalog?.channels.map(c => <option key={c.channel} value={c.channel}>{c.channel}</option>)}</select></label><label className="scope-select">商品<select value={filterDraft.product} onChange={e => setFilterDraft(f => ({ ...f, product: e.target.value }))}><option value="">全部商品</option>{catalog?.products.map(p => <option key={p.product} value={p.product}>{p.product}</option>)}</select></label><div className="scope-popover-actions"><button className="text-button" onClick={() => setFilterDraft(blankFilters)}><RotateCcw size={13} />清空筛选</button><button className="button primary" onClick={() => applyFilters(filterDraft)}><Check size={14} />应用范围</button></div></div></div>}
    {toast && <div className="toast glass" role="status"><Check size={15} /><span>{toast}</span><button aria-label="关闭提示" onClick={() => setToast('')}><X size={13} /></button></div>}
    <div className="mobile-source-line"><i />{sourceLabel(current)}{snapshot(current) && <span>≈ 源表显示约数</span>}</div>
  </div>
}
