import FeishuConnectionPanel from './FeishuConnectionPanel'
import { useEffect, useRef, useState } from 'react'
import { ArrowDownToLine, ArrowUpRight, Check, ChevronRight, Database, FileSpreadsheet, Fingerprint, FolderInput, Link2, Loader2, Plug, RefreshCw, ShieldCheck, Upload } from 'lucide-react'
import ContractForm from './ContractForm'
import type { ContractPayload } from './ContractForm'
import type { ConnectionData, Filters, Summary } from './models'
import { api, filterQuery, measurementNote, snapshot, sourceLabel, timeLabel, weekly } from './models'
import SourceAudit from './SourceAudit'
import type { SourceAuditData } from './SourceAudit'
import ReviewNotes from './ReviewNotes'
import type { ReviewNoteRequest, ReviewNoteSeed, ReviewNotesSession } from './reviewNotesModels'

const missingNames: Record<string, string> = { revenue: '成交金额（部分记录）', orders: '订单数', clicks: '点击数', daily: '日级明细', attributionWindow: '归因窗口', impressions: '曝光量' }
export default function SourcesDesk({ summary, catalog, filters, connections, uploading, upload, refresh, saveContract, onNote, reviewSeed, onReviewSeedConsumed, reviewSession, onActivated }: { summary: Summary; catalog: Summary; filters: Filters; connections: ConnectionData | null; uploading: boolean; upload: (file: File) => Promise<void>; refresh: () => void; saveContract: (payload: ContractPayload) => Promise<void>; onNote: (request: ReviewNoteRequest) => void; reviewSeed: ReviewNoteSeed | null; onReviewSeedConsumed: (key: number) => void; reviewSession: ReviewNotesSession; onActivated:(value:Summary)=>void }) {
  const file = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [auditRequest, setAuditRequest] = useState<{ key: string; audit: SourceAuditData | null; loading: boolean; error: string }>({ key: '', audit: null, loading: true, error: '' })
  const [auditVersion, setAuditVersion] = useState(0)
  const scope = filterQuery(filters)
  const auditKey = JSON.stringify([catalog.datasetId, scope, auditVersion])
  const currentAudit = auditRequest.key === auditKey ? auditRequest : null
  useEffect(() => {
    let stale = false
    setAuditRequest({ key: auditKey, audit: null, loading: true, error: '' })
    api<SourceAuditData>(`/api/source-audit${scope ? '?' + scope : ''}`).then(result => {
      if (stale) return
      if (result.datasetId !== catalog.datasetId) throw new Error('来源版本已变化，请刷新本地视图后核对。')
      setAuditRequest({ key: auditKey, audit: result, loading: false, error: '' })
    }).catch(e => { if (!stale) setAuditRequest({ key: auditKey, audit: null, loading: false, error: e instanceof Error ? e.message : '采集选区核验未完成。' }) })
    return () => { stale = true }
  }, [catalog, scope, auditKey])
  const p = summary.provenance
  return <section className="desk sources-desk"><header className="desk-heading"><div><div className="eyebrow">SOURCES & CONNECTIONS</div><h1>来源与接入状态</h1><p>查看当前文件和数据期间，核对来源、质量及接口配置。</p></div><button className="button" onClick={refresh}><RefreshCw size={14} />刷新本地视图</button></header><div className="source-workspace"><section className="source-record"><div className="section-heading"><h2><FileSpreadsheet size={17} />当前数据来源</h2><span className="source-state"><i />{sourceLabel(summary)}</span></div><h3>{p?.title || summary.filename}</h3><div className="source-record-fields"><div><span>采集时间</span><strong>{p ? timeLabel(p.capturedAt) : '本地导入文件'}</strong></div><div><span>期间 / 粒度</span><strong>{summary.dateRange.join(' — ') || '无记录'}<small>{weekly(summary) ? '按周报原周期保留，未拆为每日' : '按导入日期字段'}</small></strong></div><div><span>源记录 / 当前范围</span><strong>{catalog.rows} / {summary.rows} 条</strong></div><div><span>展示精度</span><strong>{p?.precision === 'display_rounded' ? '源表显示精度约数（≈）' : p?.precision && typeof p.precision === 'string' ? p.precision : '按文件原始值'}</strong></div><div><span>金额单位</span><strong>{summary.contract?.currency === 'CNY' && summary.contract.amountUnit === 'yuan' ? '人民币 CNY · 元' : '待人工核对'}</strong></div><div><span>归因窗口</span><strong>{summary.contract?.attributionWindow || '未确认'}</strong></div></div>{p?.url && /^https?:\/\//.test(p.url) && <a className="button source-original" href={p.url} target="_blank" rel="noreferrer">打开飞书来源原表 <ArrowUpRight size={15} /></a>}{p?.coverageNote && <p className="source-coverage-note">{p.coverageNote}</p>}<div className="source-contract-note"><ShieldCheck size={18} /><p>{measurementNote(summary)}{snapshot(summary) && ' 金额单位确认仅代表已按源表 ¥ / 万格式转换，不代表归因窗口已确认。'}</p></div>{p?.missingMetrics?.length ? <div className="source-missing"><strong>数据缺口</strong>{p.missingMetrics.map(k => <span key={k}>{missingNames[k] || k}</span>)}</div> : null}<details className="technical-details"><summary><Fingerprint size={14} />版本与采集校验</summary><dl><dt>数据版本</dt><dd><code>{catalog.datasetId}</code></dd>{p?.rawFileSha256 && <><dt>原始快照 SHA-256</dt><dd><code>{p.rawFileSha256}</code></dd></>}</dl></details>{summary.quality.warnings?.length > 0 && <details className="technical-details"><summary>当前数据质量说明（{summary.quality.warnings.length}）</summary><ul>{summary.quality.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul></details>}</section>
      <section className="import-station"><div className="section-heading"><h2><FolderInput size={17} />添加工作数据</h2></div><div className={`file-drop ${dragging ? 'dragging' : ''}`} onDragOver={e => { e.preventDefault(); setDragging(true) }} onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (!uploading && e.dataTransfer.files[0]) void upload(e.dataTransfer.files[0]) }}><div className="file-icon"><FileSpreadsheet size={31} strokeWidth={1.2} /><PlusMark /></div><h3>放入 Excel 或 CSV</h3><p>支持 .xlsx / .csv · 最大 15 MB<br />按导入字段保留缺失值与数据口径。</p><button className="button primary" disabled={uploading} onClick={() => file.current?.click()}>{uploading ? <Loader2 className="spin" size={15} /> : <Upload size={15} />}{uploading ? '正在导入' : '选择文件'}</button><input ref={file} className="visually-hidden" type="file" accept=".csv,.xlsx" aria-label="选择 Excel 或 CSV 文件" disabled={uploading} onChange={e => { if (e.target.files?.[0]) void upload(e.target.files[0]); e.target.value = '' }} /></div><p className="import-note">导入会替换当前本地工作数据，原文件和飞书原表不受修改。新文件不会沿用旧数据的口径确认。</p><a className="button full-width" href="/api/template.csv"><ArrowDownToLine size={14} />下载规范化导入模板</a><div className="local-connection-state"><Check size={14} /><span>当前本地数据 API 已连接<strong>刷新只重读本地数据，不表示飞书实时同步</strong></span></div></section></div>
    <FeishuConnectionPanel catalog={catalog} onActivated={onActivated}/>
    <SourceAudit key={auditKey} audit={currentAudit?.audit || null} loading={currentAudit?.loading ?? true} error={currentAudit?.error || ''} onRetry={() => setAuditVersion(v => v + 1)} onNote={onNote} />
    <ReviewNotes summary={summary} rootId={catalog.datasetId} filters={filters} seed={reviewSeed} onSeedConsumed={onReviewSeedConsumed} session={reviewSession} />
    {!snapshot(summary) && <ContractForm summary={catalog} onSave={saveContract} />}
    <section className="connection-section"><div className="section-heading"><h2><Plug size={17} />接口与模型状态</h2><span>以实际配置为准</span></div><div className="connection-grid">{connections?.items.map(c => <article key={c.id}><div><Link2 size={18} /><span className="connector-status">{c.status === 'ready' ? '可用' : c.status === 'pending' ? '待配置' : c.status}</span></div><h3>{c.name}</h3><p>{c.description}</p>{c.docs && /^https?:\/\//.test(c.docs) && <a className="text-button" href={c.docs} target="_blank" rel="noreferrer">接口文档 <ArrowUpRight size={13} /></a>}</article>)}{!connections && <p className="muted">接入状态尚未读取。</p>}</div><div className="model-connection"><Database size={18} /><div><strong>{connections?.llm.configured ? '模型已接入 · 按需调用' : '模型尚未配置 · 规则查询可用'}</strong><p>当前解析方式：{connections?.llm.mode || '等待接口状态'}。{connections?.llm.configured ? `模型：${connections?.llm.model || '已配置'}。仅在问数页选择模型理解时调用，报表数值仍在本地计算。` : '当前问数由本地规则解析，不消耗模型 Token。'}</p>{connections?.llm.configured && <p>首次连通验证：{connections.llm.lastVerifiedAt ? new Date(connections.llm.lastVerifiedAt).toLocaleString('zh-CN', { hour12: false }) : '未记录'}。最近成功调用：{connections.llm.usage?.lastSuccessAt ? timeLabel(connections.llm.usage.lastSuccessAt) : '本服务尚无成功调用记录'}。账户剩余额度未读取。</p>}</div><span><ChevronRight size={17} /></span></div></section>
  </section>
}
function PlusMark() { return <span className="file-plus">+</span> }
