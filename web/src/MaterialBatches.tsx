import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowDownToLine, ChevronDown, ChevronLeft, ChevronRight, FileSpreadsheet, Loader2, RefreshCw, Search, Upload, X } from 'lucide-react'
import type { Filters, Summary } from './models'
import { api, downloadCsv, filterQuery } from './models'
import { assertMaterialView, eligibleMaterialCost, filterMaterialRows, hasMaterialConflict, MATERIAL_PAGE_SIZE, materialCount, materialExportColumns, materialExportRow, materialMoney, materialStats, materialText } from './materialBatchModels'
import type { MaterialLane, MaterialPreview, MaterialRow, MaterialView } from './materialBatchModels'
import './material-batches.css'

type PreviewState = { file: File; value: MaterialPreview; mainKey: string }
type ReadState = { key: string; value: MaterialView | null; loading: boolean; error: string }
const message = (error: unknown) => error instanceof Error ? /Failed to fetch|Load failed|NetworkError/i.test(error.message) ? '暂时无法连接本地数据服务。' : error.message : '请求未完成，请重新尝试。'
const aborted = (error: unknown) => error instanceof DOMException && error.name === 'AbortError'

function RowDetails({ row }: { row: MaterialRow }) {
  return <div className="material-row-details"><dl>
    <div><dt>来源报表</dt><dd>{materialText(row.sourceTitle)}</dd></div><div><dt>原文件行号</dt><dd>{row.fileRow}</dd></div><div><dt>用户填写的来源行</dt><dd>{materialText(row.sourceRow)}</dd></div>
    <div><dt>账户或来源空间</dt><dd>{materialText(row.namespace)}</dd></div><div><dt>发布时间</dt><dd>{materialText(row.publishedAt)}</dd></div><div><dt>数据截止时间</dt><dd>{materialText(row.dataAsOf)}</dd></div>
    <div><dt>费用包含关系</dt><dd>{row.costRelation}</dd></div><div><dt>素材身份</dt><dd>{row.identityStatus === 'complete' ? '身份字段齐全' : '身份字段待补，暂不能可靠关联素材'}</dd></div><div><dt>缺口说明</dt><dd>{materialText(row.gapNote)}</dd></div>
  </dl>{row.issues.length > 0 && <div className="material-row-issues"><strong>待核对事项</strong><ul>{row.issues.map((issue, index) => <li key={index}>{issue}</li>)}</ul></div>}<p>金额为人民币元。费用按已确认的包含关系保留；看后搜成交与平台归因成交分别观察，不相加，也不代表投流增量。</p></div>
}

function BatchRows({ rows, lane, idPrefix, expanded, onToggle }: { rows: MaterialRow[]; lane: MaterialLane; idPrefix: string; expanded: Set<string>; onToggle: (id: string) => void }) {
  return <>
    <div className="material-table-scroll" tabIndex={0} aria-label="可横向滚动的素材批次表"><table className="material-table"><caption className="visually-hidden">素材与投放批次。费用及成交各自保留原口径，缺失值显示为横线。</caption><thead><tr><th scope="col">素材 / 批次</th><th scope="col">平台 / 投放工具</th><th scope="col">统计期间</th><th scope="col">基础消耗</th><th scope="col">追投消耗</th><th scope="col">可核对费用</th>{lane === 'seeding' ? <><th scope="col">曝光次数</th><th scope="col">看后搜成交</th></> : <th scope="col">平台归因成交</th>}<th scope="col">覆盖 / 核对</th></tr></thead><tbody>{rows.map(row => {
      const open = expanded.has(row.rowId), detailId = `${idPrefix}-desktop-${row.rowId}`
      return <Fragment key={row.rowId}><tr className={open ? 'material-open-row' : undefined}><th scope="row"><button className="material-identity" aria-expanded={open} aria-controls={detailId} onClick={() => onToggle(row.rowId)}><ChevronDown size={14} className={open ? 'is-open' : ''} /><span><strong>{row.creativeName || row.creativeId || '素材身份待补'}</strong><small>{row.creativeId || 'ID待补'} · {row.batchId || '批次待补'}</small><small>{row.creativeType || '类型未记录'}{row.product ? ` · ${row.product}` : ''}</small></span></button></th><td><strong>{materialText(row.platform)}</strong><small>{materialText(row.tool)}</small></td><td className="material-period">{row.periodStart || '未记录'}<small>至 {row.periodEnd || '未记录'}</small></td><td className="material-number">{materialMoney(row.baseSpend)}</td><td className="material-number">{materialMoney(row.reheatSpend)}</td><td className="material-number"><strong>{materialMoney(eligibleMaterialCost(row))}</strong><small>{row.costRelation}</small></td>{lane === 'seeding' ? <><td className="material-number">{materialCount(row.impressions)}</td><td className="material-number">{materialMoney(row.searchRevenue)}</td></> : <td className="material-number">{materialMoney(row.attributedRevenue)}</td>}<td><span className={`material-coverage ${row.coverage === '已覆盖' ? 'covered' : 'gap'}`}>{row.coverage}</span>{hasMaterialConflict(row) ? <small className="material-attention">有冲突待核对</small> : row.identityStatus !== 'complete' ? <small className="material-attention">身份待补</small> : row.issues.length > 0 ? <small className="material-attention">有待核对事项</small> : null}</td></tr><tr id={detailId} hidden={!open} className="material-detail-row"><td colSpan={lane === 'seeding' ? 9 : 8}>{open && <RowDetails row={row} />}</td></tr></Fragment>
    })}</tbody></table></div>
    <div className="material-mobile-cards">{rows.map(row => { const open = expanded.has(row.rowId), detailId = `${idPrefix}-mobile-${row.rowId}`; return <article key={row.rowId}><button className="material-card-toggle" aria-expanded={open} aria-controls={detailId} onClick={() => onToggle(row.rowId)}><span><strong>{row.creativeName || row.creativeId || '素材身份待补'}</strong><small>{row.creativeId || 'ID待补'} · {row.batchId || '批次待补'}</small></span><ChevronDown size={17} className={open ? 'is-open' : ''} /></button><div className="material-card-context"><span>{materialText(row.platform)} · {materialText(row.tool)}</span><span className={`material-coverage ${row.coverage === '已覆盖' ? 'covered' : 'gap'}`}>{row.coverage}</span></div>{(hasMaterialConflict(row) || row.identityStatus !== 'complete' || row.issues.length > 0) && <p className="material-card-attention">{hasMaterialConflict(row) ? '有冲突待核对' : row.identityStatus !== 'complete' ? '身份待补' : '有待核对事项'}</p>}<p className="material-card-period">{row.periodStart || '未记录'} — {row.periodEnd || '未记录'}</p><dl className="material-card-metrics"><div><dt>基础消耗</dt><dd>{materialMoney(row.baseSpend)}</dd></div><div><dt>追投消耗</dt><dd>{materialMoney(row.reheatSpend)}</dd></div><div><dt>可核对费用</dt><dd>{materialMoney(eligibleMaterialCost(row))}</dd></div>{lane === 'seeding' ? <><div><dt>曝光次数</dt><dd>{materialCount(row.impressions)}</dd></div><div><dt>看后搜成交</dt><dd>{materialMoney(row.searchRevenue)}</dd></div></> : <div><dt>平台归因成交</dt><dd>{materialMoney(row.attributedRevenue)}</dd></div>}</dl><div id={detailId} hidden={!open}>{open && <RowDetails row={row} />}</div></article> })}</div>
  </>
}

export default function MaterialBatches({ summary, filters }: { summary: Summary; filters: Filters }) {
  const datasetId = summary.datasetId, mainSource = summary.source, mainFilename = summary.filename, mainKey = JSON.stringify([datasetId, mainSource, mainFilename]), scope = filterQuery(filters), contextKey = JSON.stringify([mainKey, scope])
  const context = useRef({ mainKey, key: contextKey }); context.current = { mainKey, key: contextKey }
  const mounted = useRef(true), operation = useRef(0), mutation = useRef<AbortController | null>(null), fileInput = useRef<HTMLInputElement>(null)
  const [read, setRead] = useState<ReadState>({ key: '', value: null, loading: true, error: '' }), [reload, setReload] = useState(0)
  const [preview, setPreview] = useState<PreviewState | null>(null), [busy, setBusy] = useState<'preview' | 'import' | null>(null), [operationError, setOperationError] = useState(''), [notice, setNotice] = useState('')
  const [query, setQuery] = useState(''), [issuesOnly, setIssuesOnly] = useState(false), [reheatOnly, setReheatOnly] = useState(false), [lane, setLane] = useState<MaterialLane>('seeding'), [page, setPage] = useState(0), [expanded, setExpanded] = useState<Set<string>>(new Set())
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; ++operation.current; mutation.current?.abort() } }, [])
  useEffect(() => { ++operation.current; mutation.current?.abort(); setPreview(null); setBusy(null); setOperationError(''); setNotice(''); setQuery(''); setIssuesOnly(false); setReheatOnly(false); setPage(0); setExpanded(new Set()) }, [mainKey])
  useEffect(() => {
    const controller = new AbortController(), key = contextKey
    setRead(previous => ({ key, value: previous.key === key ? previous.value : null, loading: true, error: '' }))
    api<MaterialView>(`/api/material-batches${scope ? `?${scope}` : ''}`, { signal: controller.signal }).then(value => {
      assertMaterialView(value, { datasetId, source: mainSource, filename: mainFilename })
      if (!controller.signal.aborted && mounted.current && context.current.key === key) setRead({ key, value, loading: false, error: '' })
    }).catch(error => { if (!controller.signal.aborted && mounted.current && context.current.key === key) setRead(previous => ({ key, value: previous.key === key ? previous.value : null, loading: false, error: message(error) })) })
    return () => controller.abort()
  }, [contextKey, datasetId, mainSource, mainFilename, scope, reload])
  const current = read.key === contextKey ? read : null, view = current?.value || null
  const ready = Boolean(view?.contextId && !current?.loading && !current?.error)
  useEffect(() => { if (view?.contextId) setPreview(previous => previous && previous.value.contextId !== view.contextId ? null : previous) }, [view?.contextId])
  const rows = useMemo(() => filterMaterialRows(view?.rows || [], query, issuesOnly, reheatOnly), [view, query, issuesOnly, reheatOnly])
  const stats = useMemo(() => materialStats(rows), [rows])
  const previewStats = useMemo(() => {
    if (!preview) return null
    const local = materialStats(preview.value.rows), counts = preview.value.counts || {}, totals = preview.value.totals
    return { ...local, totalRows: counts.totalRows ?? local.totalRows, incompleteIdentityRows: counts.identityIncompleteRows ?? local.incompleteIdentityRows, unresolvedCostRows: counts.costUnknownRows ?? local.unresolvedCostRows, conflictRows: counts.conflictRows ?? local.conflictRows, coverageGapRows: counts.coverageIncompleteRows ?? local.coverageGapRows, eligibleRows: totals?.eligibleRows ?? local.eligibleRows, knownCostSubtotal: totals ? totals.knownCostSubtotal : local.knownCostSubtotal }
  }, [preview])
  useEffect(() => { setPage(0); setExpanded(new Set()) }, [contextKey, query, issuesOnly, reheatOnly, view?.attachmentId])
  const pages = Math.max(1, Math.ceil(rows.length / MATERIAL_PAGE_SIZE)), currentPage = Math.min(page, pages - 1), pageRows = rows.slice(currentPage * MATERIAL_PAGE_SIZE, (currentPage + 1) * MATERIAL_PAGE_SIZE)
  const toggle = (id: string) => setExpanded(previous => { const next = new Set(previous); if (next.has(id)) next.delete(id); else next.add(id); return next })
  function cancelPreview() { if (busy === 'import') return; ++operation.current; mutation.current?.abort(); setBusy(null); setPreview(null); setOperationError('') }
  async function chooseFile(file: File) {
    if (busy || !ready || !view) return
    const token = ++operation.current, root = datasetId, requestMainKey = mainKey, mainContext = view.contextId, controller = new AbortController(); mutation.current?.abort(); mutation.current = controller
    setBusy('preview'); setOperationError(''); setNotice(''); setPreview(null)
    try {
      const value = await api<MaterialPreview>('/api/material-batches/preview', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(file.name), 'X-Dataset-Id': root, 'X-Main-Context': mainContext }, body: file, signal: controller.signal })
      assertMaterialView(value, { datasetId: root, source: mainSource, filename: mainFilename })
      if (!value.attachmentId || !value.previewToken) throw new Error('预览核对尚未完成，请重新选择文件。')
      if (mounted.current && operation.current === token && context.current.mainKey === requestMainKey) setPreview({ file, value, mainKey: requestMainKey })
    } catch (error) { if (!aborted(error) && mounted.current && operation.current === token && context.current.mainKey === requestMainKey) setOperationError(message(error)) }
    finally { if (mounted.current && operation.current === token && context.current.mainKey === requestMainKey) setBusy(null) }
  }
  async function commitPreview() {
    if (!preview || busy || !preview.value.canCommit || preview.mainKey !== mainKey || !ready || preview.value.contextId !== view?.contextId) return
    const saved = preview, token = ++operation.current, root = datasetId, requestMainKey = mainKey, controller = new AbortController(); mutation.current?.abort(); mutation.current = controller
    setBusy('import'); setOperationError(''); setNotice('')
    try {
      await api<unknown>('/api/material-batches/import', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream', 'X-Filename': encodeURIComponent(saved.file.name), 'X-Dataset-Id': root, 'X-Main-Context': saved.value.contextId, 'X-Preview-Id': saved.value.attachmentId || '', 'X-Preview-Token': saved.value.previewToken, 'X-Replaces-Attachment': saved.value.replaceAttachmentId || '' }, body: saved.file, signal: controller.signal })
      if (mounted.current && operation.current === token && context.current.mainKey === requestMainKey) { setPreview(null); setNotice('素材附件已导入。当前周报保持原样。'); setReload(value => value + 1) }
    } catch (error) {
      if (!aborted(error) && mounted.current && operation.current === token && context.current.mainKey === requestMainKey) {
        try {
          const verified = await api<MaterialView>('/api/material-batches', { signal: controller.signal })
          assertMaterialView(verified, { datasetId: root, source: mainSource, filename: mainFilename })
          if (mounted.current && operation.current === token && context.current.mainKey === requestMainKey) {
            if (verified.contextId !== saved.value.contextId) { setPreview(null); setOperationError('主数据上下文已变化，请重新读取后再预览素材附件。') }
            else if (verified.attachmentId === saved.value.attachmentId) { setPreview(null); setNotice('已重新核对：素材附件已导入，当前周报保持原样。') }
            else setOperationError(`${message(error)} 已核对当前附件，本次文件尚未导入；原附件保持原样，可重新尝试。`)
            setReload(value => value + 1)
          }
        } catch (verificationError) {
          if (!aborted(verificationError) && mounted.current && operation.current === token && context.current.mainKey === requestMainKey) setOperationError(`${message(error)} 暂时无法确认导入结果，请重新读取附件核对；当前周报不受影响。`)
        }
      }
    }
    finally { if (mounted.current && operation.current === token && context.current.mainKey === requestMainKey) setBusy(null) }
  }
  function exportRows() { if (view) downloadCsv('AdMatrix-素材批次复盘.csv', materialExportColumns, rows.map(row => materialExportRow(row, view, lane))) }
  const uploadButton = <button className="button material-upload-button" disabled={Boolean(busy) || !ready} onClick={() => fileInput.current?.click()}>{busy === 'preview' ? <Loader2 size={15} className="spin" /> : <Upload size={15} />}{busy === 'preview' ? '正在预览文件' : view?.available ? '选择新的素材附件' : '选择素材附件'}</button>
  return <section className="material-workspace" aria-labelledby="material-title">
    <header className="material-heading"><div><h2 id="material-title">素材与追投批次</h2><p>分清素材、加热批次和费用包含关系，再讨论下一步怎么投。</p></div><div className="material-heading-actions"><a className="button" href="/api/material-batches/template.csv"><ArrowDownToLine size={15} />下载素材模板</a>{uploadButton}<button className="button material-refresh" aria-label="重新读取素材附件" disabled={Boolean(busy) || current?.loading} onClick={() => setReload(value => value + 1)}><RefreshCw size={15} /></button></div></header>
    <input ref={fileInput} type="file" accept=".csv,.xlsx" className="visually-hidden" aria-label="选择素材与批次 Excel 或 CSV 附件" disabled={Boolean(busy) || !ready} onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void chooseFile(file) }} />
    {notice && <p className="material-notice" role="status">{notice}</p>}{operationError && <p className="material-error" role="alert">{operationError}</p>}
    {preview && preview.mainKey === mainKey && previewStats && <section className="material-preview" aria-labelledby="material-preview-title" aria-busy={busy === 'import'}><header><div><span className="material-kicker">导入前核对</span><h3 id="material-preview-title">{preview.file.name}</h3><p>以下预览覆盖完整文件，不受全局期间、工具或商品筛选影响。导入素材附件不会替换当前周报。</p></div><button className="material-close" aria-label="取消素材附件预览" disabled={busy === 'import'} onClick={cancelPreview}><X size={18} /></button></header><dl className="material-preview-counts"><div><dt>完整文件</dt><dd>{previewStats.totalRows} 行</dd></div><div><dt>身份待补</dt><dd>{previewStats.incompleteIdentityRows} 行</dd></div><div><dt>费用待核对</dt><dd>{previewStats.unresolvedCostRows} 行</dd></div><div><dt>有冲突</dt><dd>{previewStats.conflictRows} 行</dd></div><div><dt>覆盖有缺口</dt><dd>{previewStats.coverageGapRows} 行</dd></div></dl><p className="material-preview-subtotal">附件中可核对费用小计 <strong>{materialMoney(previewStats.knownCostSubtotal)}</strong><span>仅 {previewStats.eligibleRows} / {previewStats.totalRows} 行可计；其余保留待核对，不补零。</span></p>{preview.value.notices?.length > 0 && <ul className="material-notices">{preview.value.notices.map((item, index) => <li key={index}>{item}</li>)}</ul>}<p className="material-preview-sample">先展示前 {Math.min(5, preview.value.rows.length)} 行；每行可展开核对来源。</p>{preview.value.rows.length > 0 && <BatchRows rows={preview.value.rows.slice(0, 5)} lane={lane} idPrefix="material-preview" expanded={expanded} onToggle={toggle} />}<footer><p>附件暂存在当前本地服务中。刷新页面可继续查看，服务重启后需重新导入。</p><div><button className="button" disabled={busy === 'import'} onClick={cancelPreview}>取消</button><button className="button" disabled={Boolean(busy) || !ready} onClick={() => void chooseFile(preview.file)}>重新预览</button><button className="button primary" disabled={Boolean(busy) || !ready || !preview.value.canCommit || preview.value.contextId !== view?.contextId} onClick={() => void commitPreview()}>{busy === 'import' && <Loader2 size={14} className="spin" />}{busy === 'import' ? '正在导入' : preview.value.replaceAttachmentId ? '替换当前素材附件' : '导入此素材附件'}</button></div></footer>{!preview.value.canCommit && <p className="material-error">这份文件还不能导入，请根据提示补齐字段后重新选择。</p>}</section>}
    {(current?.loading ?? true) && <div className="material-loading" role="status"><Loader2 className="spin" size={18} /><span>正在读取当前范围的素材附件</span></div>}
    {current?.error && <div className="material-error" role="alert"><p>{current.error}</p><button className="button" onClick={() => setReload(value => value + 1)}>重新读取</button></div>}
    {view && !view.available && <div className="material-empty"><FileSpreadsheet size={28} strokeWidth={1.4} /><h3>当前周报还不能拆到素材和追投批次</h3><p>工具汇总没有具体素材和批次身份。请使用素材模板，补入获准的源表记录；费用、覆盖缺口和来源会随附件保留。</p><p>没有提供的数据保持未知。这里不会根据工具总额生成素材记录。</p></div>}
    {view?.available && <><div className="material-attachment-line"><span><FileSpreadsheet size={14} />{view.filename || '当前素材附件'}</span><small>当前服务暂存 · 刷新可用，服务重启需重导</small></div><div className="material-toolbar"><div className="material-lanes" role="group" aria-label="素材复盘视角"><button className={lane === 'seeding' ? 'active' : ''} aria-pressed={lane === 'seeding'} onClick={() => setLane('seeding')}>种草与加热</button><button className={lane === 'orders' ? 'active' : ''} aria-pressed={lane === 'orders'} onClick={() => setLane('orders')}>订单与成交</button></div><label className="material-search"><Search size={15} /><input aria-label="搜索素材ID、名称或批次" placeholder="搜索素材 ID、名称或批次" value={query} onChange={event => setQuery(event.target.value)} /></label><label className="material-toggle"><input type="checkbox" checked={issuesOnly} onChange={event => setIssuesOnly(event.target.checked)} />只看待核对</label><label className="material-toggle"><input type="checkbox" checked={reheatOnly} onChange={event => setReheatOnly(event.target.checked)} />仅有追投</label><button className="button" disabled={!rows.length || Boolean(current?.loading)} onClick={exportRows}><ArrowDownToLine size={14} />导出全部匹配行</button></div><div className="material-subtotal"><div><span>附件中可核对费用小计</span><strong>{materialMoney(stats.knownCostSubtotal)}</strong></div><p>当前范围与搜索结果：{stats.eligibleRows} / {stats.totalRows} 行可计。待核对或冲突费用不计入，缺失不补零。</p></div><p className="material-lane-note">{lane === 'seeding' ? '当前查看曝光与看后搜成交。' : '当前查看平台归因成交。'}切换只改变展示指标；不合成效率总榜，也不由短窗口成交直接决定跨目标预算。</p>{view.notices?.length > 0 && <details className="material-view-notices"><summary>附件说明（{view.notices.length}）</summary><ul className="material-notices">{view.notices.map((item, index) => <li key={index}>{item}</li>)}</ul></details>}{pageRows.length > 0 ? <BatchRows rows={pageRows} lane={lane} idPrefix="material-current" expanded={expanded} onToggle={toggle} /> : <div className="material-empty material-filter-empty"><h3>当前范围没有匹配的素材批次</h3><p>这不表示没有投放。可检查全局期间与工具筛选，或清空素材搜索和本页条件。</p>{(query || issuesOnly || reheatOnly) && <button className="button" onClick={() => { setQuery(''); setIssuesOnly(false); setReheatOnly(false) }}>清空本页条件</button>}</div>}<div className="material-pagination"><span>{rows.length ? `${currentPage * MATERIAL_PAGE_SIZE + 1}–${Math.min((currentPage + 1) * MATERIAL_PAGE_SIZE, rows.length)} / ${rows.length} 行` : '0 行'}<small>每页 {MATERIAL_PAGE_SIZE} 行 · 导出包含全部匹配行</small></span><div><button className="button" aria-label="上一页素材批次" disabled={currentPage === 0} onClick={() => { setPage(currentPage - 1); setExpanded(new Set()) }}><ChevronLeft size={16} />上一页</button><span aria-live="polite">{currentPage + 1} / {pages}</span><button className="button" aria-label="下一页素材批次" disabled={currentPage + 1 >= pages} onClick={() => { setPage(currentPage + 1); setExpanded(new Set()) }}>下一页<ChevronRight size={16} /></button></div></div></>}
  </section>
}
