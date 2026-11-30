import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ArrowRight, Check, ChevronDown, FileText, Loader2, RefreshCw, X } from 'lucide-react'
import type { Filters, Summary } from './models'
import { activeFilters, filterQuery, jsonPost, timeLabel } from './models'
import type { ReviewNote, ReviewNoteEditor, ReviewNoteFields, ReviewNoteRequest, ReviewNoteSeed, ReviewNotesData, ReviewNotesSession } from './reviewNotesModels'
import { blankReviewFields, reviewContextKey, reviewEditorDirty, reviewEditorSignature, ReviewNotesError, reviewNotesRequest, reviewScopeKey, reviewScopeLabel, reviewStatusLabels, shouldVerifyReviewSaveError } from './reviewNotesModels'
import './review-notes.css'

type Props = { summary: Summary; rootId: string; filters: Filters; seed: ReviewNoteSeed | null; onSeedConsumed: (key: number) => void; session: ReviewNotesSession }
type Conflict = { category: string; note: ReviewNote | null; loading: boolean; error: string; absent?: boolean }
const validDate = (value: string) => !value || /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`)) && new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value
const newEditor = (request: ReviewNoteRequest): ReviewNoteEditor => {
  const editor = { id: null, revision: null, requestId: crypto.randomUUID(), target: request.target, title: request.title, contextNote: request.contextNote || '', note: null, fields: blankReviewFields(), baseline: '' }
  editor.baseline = reviewEditorSignature(editor)
  return editor
}
const existingEditor = (note: ReviewNote): ReviewNoteEditor => {
  const editor: ReviewNoteEditor = { id: note.id, revision: note.revision, requestId: null, target: { kind: 'manual', title: note.target.title }, title: note.target.title, contextNote: note.target.description, note, fields: { ...note.fields }, baseline: '' }
  editor.baseline = reviewEditorSignature(editor)
  return editor
}

export default function ReviewNotes(props: Props) {
  const contextKey = reviewContextKey(props.rootId, props.summary.source, props.filters)
  return <ReviewNotesWorkspace key={contextKey} {...props} contextKey={contextKey} />
}

function ReviewNotesWorkspace({ summary, rootId, filters, seed, onSeedConsumed, session, contextKey }: Props & { contextKey: string }) {
  const [includeOther, setIncludeOther] = useState(false), [retry, setRetry] = useState(0), [visible, setVisible] = useState(6)
  const [listing, setListing] = useState<{ key: string; data: ReviewNotesData | null; error: string }>({ key: '', data: null, error: '' })
  const [editor, setEditor] = useState<ReviewNoteEditor | null>(() => session.get(contextKey))
  const [opened, setOpened] = useState(false), [busy, setBusy] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('')
  const [conflict, setConflict] = useState<Conflict | null>(null), [pending, setPending] = useState<ReviewNoteRequest | null>(null), [discarding, setDiscarding] = useState(false)
  const [retained, setRetained] = useState(true)
  const dialog = useRef<HTMLDialogElement>(null), explanation = useRef<HTMLTextAreaElement>(null), heading = useRef<HTMLHeadingElement>(null)
  const comparisonHeading = useRef<HTMLHeadingElement>(null), comparisonButton = useRef<HTMLButtonElement>(null)
  const latest = useRef(editor), request = useRef(0), saving = useRef<AbortController | null>(null), comparing = useRef<AbortController | null>(null)
  const scope = reviewScopeKey(activeFilters(filters)), query = filterQuery(filters)
  const listKey = JSON.stringify([contextKey, includeOther, retry])
  const current = listing.key === listKey ? listing : null
  const dirty = reviewEditorDirty(editor)
  const editable = (note: ReviewNote) => note.currentVersion && note.inCurrentScope && note.context.datasetId === rootId && note.context.source === summary.source && reviewScopeKey(note.context.scope) === scope
  const readOnly = !!editor?.note && !editable(editor.note)
  const listUrl = (others = includeOther) => `/api/review-notes?${new URLSearchParams([...new URLSearchParams(query), ...(others ? [['includeOther', '1']] : [])]).toString()}`
  function checkedList(data: ReviewNotesData) {
    if (data.datasetId !== rootId || data.source !== summary.source || reviewScopeKey(data.scope) !== scope || data.storage !== 'local_private' || !Array.isArray(data.items)) throw new Error('数据版本或范围已变化，请刷新本地视图后再核对记录。')
    return data
  }
  useEffect(() => {
    const abort = new AbortController()
    setListing({ key: listKey, data: null, error: '' })
    reviewNotesRequest<ReviewNotesData>(listUrl(), { signal: abort.signal }).then(data => {
      if (!abort.signal.aborted) setListing({ key: listKey, data: checkedList(data), error: '' })
    }).catch(reason => { if (!abort.signal.aborted) setListing({ key: listKey, data: null, error: reason instanceof Error ? reason.message : '本机核对记录未读取成功。' }) })
    return () => abort.abort()
  }, [listKey])
  useLayoutEffect(() => { latest.current = editor; setRetained(session.set(contextKey, editor)) }, [session, contextKey, editor])
  useLayoutEffect(() => () => { session.set(contextKey, latest.current) }, [session, contextKey])
  useEffect(() => () => { request.current += 1; saving.current?.abort(); comparing.current?.abort() }, [])
  useEffect(() => {
    if (!dirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  useEffect(() => {
    if (!seed || seed.rootId !== rootId || seed.source !== summary.source || reviewScopeKey(seed.scope) !== scope) return
    if (reviewEditorDirty(latest.current)) setPending({ target: seed.target, title: seed.title, contextNote: seed.contextNote })
    else setEditor(newEditor(seed))
    setOpened(true); setError(''); setNotice(''); setDiscarding(false)
    onSeedConsumed(seed.key)
  }, [seed?.key])
  useEffect(() => {
    const panel = dialog.current
    if (!opened || !panel) return
    const previous = document.activeElement as HTMLElement | null
    panel.showModal()
    explanation.current?.focus({ preventScroll: true })
    if (!explanation.current || explanation.current.disabled) panel.querySelector<HTMLButtonElement>('button')?.focus({ preventScroll: true })
    return () => {
      panel.close()
      const target = previous?.isConnected ? previous : heading.current?.isConnected ? heading.current : document.getElementById('workspace-main')
      target?.focus({ preventScroll: true })
    }
  }, [opened])
  function closeEditor() { if (busy) return; if (readOnly || editor?.id && !dirty && !conflict) clearEditor(); setOpened(false); setDiscarding(false); setPending(null) }
  function beginManual() {
    setError(''); setNotice(''); setDiscarding(false)
    if (!editor || readOnly) setEditor(newEditor({ target: { kind: 'manual', title: '' }, title: '' }))
    setOpened(true)
  }
  function openRecord(note: ReviewNote) {
    if (reviewEditorDirty(editor)) { setNotice('还有未保存文字。先继续或放弃这份草稿，再打开其他记录。'); setOpened(true); return }
    setEditor(existingEditor(note)); setConflict(null); setError(''); setNotice(''); setDiscarding(false); setOpened(true)
  }
  function change(key: keyof ReviewNoteFields, value: string) {
    setEditor(valueEditor => valueEditor ? { ...valueEditor, fields: { ...valueEditor.fields, [key]: value } } : null)
    setError(''); setNotice('')
  }
  function clearEditor() { latest.current = null; session.set(contextKey, null); setEditor(null); setConflict(null); setPending(null); setDiscarding(false) }
  function discard() {
    if (pending) { const next = pending; clearEditor(); setEditor(newEditor(next)); setOpened(true) }
    else { clearEditor(); setOpened(false) }
    setError(''); setNotice('')
  }
  async function compareSaved() {
    if (!editor) return
    const id = ++request.current, abort = new AbortController()
    const sameEditor = () => latest.current?.id === editor.id && latest.current?.requestId === editor.requestId && latest.current?.revision === editor.revision
    const trigger = comparisonButton.current
    let movedElsewhere = document.activeElement !== trigger
    const trackFocus = (event: FocusEvent) => {
      if (event.target !== trigger && event.target !== document.body && event.target !== document.documentElement && event.target !== dialog.current) movedElsewhere = true
    }
    document.addEventListener('focusin', trackFocus, true)
    comparing.current?.abort(); comparing.current = abort
    const category = conflict?.category || 'revision_conflict'
    setConflict({ category, note: null, loading: true, error: '' })
    try {
      const data = checkedList(await reviewNotesRequest<ReviewNotesData>(listUrl(true), { signal: abort.signal }))
      if (id !== request.current || abort.signal.aborted || !sameEditor()) return
      const found = data.items.find(note => note.id === (editor.id || editor.requestId))
      setConflict({ category, note: found || null, loading: false, absent: !found, error: !found ? '这次重读没有找到对应记录。你的文字和原请求编号仍保留，不会自动另建或覆盖。' : !editable(found) ? '对应记录已不属于当前版本或范围，暂不能覆盖。你的文字仍保留在本次页面。' : '' })
    } catch (reason) { if (id === request.current && !abort.signal.aborted && sameEditor()) setConflict({ category, note: null, loading: false, error: reason instanceof Error ? reason.message : '重读未完成，未改变记录版本。' }) }
    finally {
      document.removeEventListener('focusin', trackFocus, true)
      requestAnimationFrame(() => {
        if (movedElsewhere || id !== request.current || abort.signal.aborted || !sameEditor() || !dialog.current?.open) return
        const active = document.activeElement
        if (active === document.body || active === document.documentElement || active === dialog.current || active === comparisonButton.current) comparisonHeading.current?.focus({ preventScroll: true })
      })
    }
  }
  function resolveConflict(keepMine: boolean) {
    const saved = conflict?.note
    if (!editor || !saved || !editable(saved)) return
    const remote = existingEditor(saved)
    setEditor(keepMine ? { ...remote, fields: { ...editor.fields }, baseline: remote.baseline } : remote)
    setConflict(null); setError(''); setRetry(value => value + 1); setNotice(keepMine ? '已保留你的文字并对照最新版本。再检查一次，确认后点击保存。' : '已采用本机最新保存的内容。')
  }
  async function save() {
    if (!editor || busy || readOnly || conflict) return
    if (!editor.id && editor.target.kind === 'manual' && !editor.title.trim()) { setError('给这条记录写一个简短标题，方便下次找到。'); return }
    if (editor.fields.status === 'documented' && (!editor.fields.outcome.trim() || !editor.fields.evidenceNote.trim())) { setError('记录结论前，请同时写清结论和文字依据。'); return }
    if (!validDate(editor.fields.dueDate)) { setError('请填写有效日期，或先留空。'); return }
    const id = ++request.current, abort = new AbortController(), submitted = editor
    saving.current?.abort(); saving.current = abort
    setBusy(true); setError(''); setNotice('')
    try {
      const body = { datasetId: rootId, filters: activeFilters(filters), fields: submitted.fields, ...(submitted.id ? { id: submitted.id, expectedRevision: submitted.revision } : { requestId: submitted.requestId, target: submitted.target.kind === 'manual' ? { kind: 'manual', title: submitted.title } : submitted.target }) }
      const note = await reviewNotesRequest<ReviewNote>('/api/review-notes', { ...jsonPost(body), signal: abort.signal })
      if (id !== request.current || abort.signal.aborted) return
      if (note.id !== (submitted.id || submitted.requestId) || !editable(note) || !Number.isSafeInteger(note.revision) || note.revision < 1) throw new Error('保存响应的版本或范围无法确认。文字仍保留，请重读保存结果后核对。')
      clearEditor(); setOpened(false); setNotice('已保存到本机，下次周会可以接着核对。'); setRetry(value => value + 1)
    } catch (reason) {
      if (id !== request.current || abort.signal.aborted) return
      setError(reason instanceof Error ? reason.message : '保存结果未确认，文字仍保留。')
      if (reason instanceof ReviewNotesError && reason.status === 409) setConflict({ category: reason.category, note: null, loading: false, error: '' })
      else if (shouldVerifyReviewSaveError(reason)) setConflict({ category: 'save_unconfirmed', note: null, loading: false, error: '' })
    } finally { if (id === request.current) setBusy(false) }
  }
  const items = current?.data?.items || []
  const fields = editor?.fields || blankReviewFields()
  return <section className="review-notes" aria-labelledby="review-notes-title">
    <header className="review-notes-heading"><div><span className="review-notes-kicker">WEEKLY WORKING NOTES</span><h2 id="review-notes-title" ref={heading} tabIndex={-1}><FileText size={18} />把解释留下，下次接着核对</h2><p>记下业务解释、待补材料和讨论结论。仅保存到本机，刷新后可恢复已保存记录。</p></div><button className="button" onClick={beginManual}><FileText size={14} />{editor ? '继续填写' : '记一条'}</button></header>
    <div className="review-notes-toolbar"><span>{reviewScopeLabel(activeFilters(filters))}</span><label><input type="checkbox" checked={includeOther} onChange={event => { setIncludeOther(event.target.checked); setVisible(6) }} />也看其他范围和旧版本</label><button className="text-button" onClick={() => setRetry(value => value + 1)} aria-label="重读本机核对记录"><RefreshCw size={13} />重读</button></div>
    {current?.data && <div className="review-notes-counts"><span>当前范围 <strong>{current.data.counts.currentScope}</strong></span><span>当前版本 <strong>{current.data.counts.currentVersion}</strong></span><span>旧版本 <strong>{current.data.counts.otherVersions}</strong></span><small>本机共 {current.data.counts.total} / {current.data.maxItems} 条</small></div>}
    {(notice || editor && dirty) && <p className="review-notes-notice" role="status">{notice || '还有未保存文字，可点“继续填写”。关闭编辑会保留草稿；刷新只能恢复已保存记录。'}</p>}
    {!retained && <p className="review-notes-error" role="alert">未保存文字超出页面保留容量。当前仍可编辑，请先保存再切换工作区。</p>}
    {!current || !current.data && !current.error ? <p className="review-notes-empty" role="status"><Loader2 size={16} className="spin" />正在读取本机核对记录。</p> : current.error ? <p className="review-notes-error" role="alert">{current.error} 文字不会写入原表，可稍后重读。</p> : !items.length ? <div className="review-notes-empty"><FileText size={21} /><p>这个范围还没有核对记录。可以从来源疑点、诊断观察记起，也可以直接写一条。</p></div> : <div className="review-notes-list">{items.slice(0, visible).map(note => <button type="button" className="review-note-row" key={note.id} onClick={() => openRecord(note)}><span className={`review-note-status ${note.fields.status}`}>{reviewStatusLabels[note.fields.status]}</span><span className="review-note-summary"><strong>{note.target.title}</strong><span>{note.fields.explanation || note.fields.nextStep || note.fields.outcome || '尚未填写解释，可在周会上继续核对。'}</span><small>{reviewScopeLabel(note.context.scope)}{!note.currentVersion ? ' · 旧版本，只读' : !note.inCurrentScope ? ' · 其他范围，只读' : ''}{note.target.sourceRows?.length ? ` · 源行 ${note.target.sourceRows.join('、')}` : ''}</small></span><span className="review-note-meta"><span>{note.fields.owner || '未记负责人'}{note.fields.dueDate && ` · ${note.fields.dueDate}`}</span><small>{timeLabel(note.updatedAt)}</small></span><ArrowRight size={14} /></button>)}</div>}
    {items.length > visible && <button className="text-button review-notes-more" onClick={() => setVisible(value => value + 12)}>再看 {Math.min(12, items.length - visible)} 条<ChevronDown size={13} /></button>}
    <p className="review-notes-boundary">人工工作记录，不代表审计或审批；不会发送消息，也不改变原表、预算或财务口径。未保存草稿仅在本次页面保留。</p>
    {opened && editor && <dialog ref={dialog} className="review-note-dialog" aria-labelledby="review-note-editor-title" onCancel={event => { event.preventDefault(); closeEditor() }} onKeyDown={event => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); event.stopPropagation() }
      if (event.key !== 'Tab') return
      const all = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), summary, [tabindex="0"]') || [])].filter(node => node.getClientRects().length > 0)
      const first = all[0], last = all.at(-1)
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
    }}><div className="review-note-dialog-heading"><div><span className="review-notes-kicker">LOCAL REVIEW NOTE</span><h2 id="review-note-editor-title">{readOnly ? '查看已有核对记录' : editor.id ? '继续核对这条记录' : '记下这次待核对'}</h2></div><button className="icon-button" aria-label="关闭并保留未保存文字" disabled={busy} onClick={closeEditor}><X size={18} /></button></div>
      <div className="review-note-context"><strong>{editor.title || '一条新的人工记录'}</strong><p>{reviewScopeLabel(editor.note?.context.scope || activeFilters(filters))}{editor.note && !editor.note.currentVersion ? ' · 旧版本，只读' : readOnly ? ' · 其他范围，只读' : ' · 当前数据版本'}</p>{editor.note ? <small>{editor.note.target.description}{editor.note.target.sourceRows?.length ? ` · 源行 ${editor.note.target.sourceRows.join('、')}` : ''}</small> : <small>{editor.contextNote || (editor.target.kind === 'manual' ? '由你补充讨论背景。' : '保存时由当前来源关联对象与对应来源行，不改变已纳入计算的范围。')}</small>}</div>
      {pending && <div className="review-note-pending"><p>已有一份未保存草稿。先保存或继续当前文字，再记录“{pending.title}”。</p><button className="text-button" onClick={() => setDiscarding(true)}>放弃当前未保存文字，记新对象</button></div>}
      {readOnly && <p className="review-notes-notice">这条记录保留原版本与范围。首期仅在对应的当前范围编辑，可查看已有解释。</p>}
      <form onSubmit={event => { event.preventDefault(); void save() }}>
        {!editor.id && editor.target.kind === 'manual' && <label>给这件事一个标题<input aria-label="核对记录标题" value={editor.title} maxLength={180} disabled={busy || readOnly} placeholder="如：本周曝光缺口，待回原表确认" onChange={event => setEditor(value => value ? { ...value, title: event.target.value } : value)} /></label>}
        <label>目前怎样理解这件事<textarea ref={explanation} aria-label="业务解释" value={fields.explanation} maxLength={2000} rows={4} disabled={busy || readOnly} placeholder="写下业务背景、同事的解释，或目前还不能确定的地方。" onChange={event => change('explanation', event.target.value)} /></label>
        <label>下一步还要核对什么<textarea aria-label="下一步待补材料" value={fields.nextStep} maxLength={1000} rows={2} disabled={busy || readOnly} placeholder="如：补素材批次和合作费用，回原表确认重复行。" onChange={event => change('nextStep', event.target.value)} /></label>
        <div className="review-note-inline"><label>目前记到哪一步<select aria-label="核对记录状态" value={fields.status} disabled={busy || readOnly} onChange={event => change('status', event.target.value)}>{Object.entries(reviewStatusLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label><label>跟进人<input aria-label="核对记录跟进人" value={fields.owner} maxLength={120} disabled={busy || readOnly} placeholder="可选，不发送通知" onChange={event => change('owner', event.target.value)} /></label><label>下次核对日期<input aria-label="下次核对日期" type="date" value={fields.dueDate} disabled={busy || readOnly} onChange={event => change('dueDate', event.target.value)} /></label></div>
        <details className="review-note-conclusion" open={fields.status === 'documented' || undefined}><summary>需要时，把结论和依据一起留下<ChevronDown size={14} /></summary><label>讨论得到的结论<textarea aria-label="核对结论" value={fields.outcome} maxLength={2000} rows={2} disabled={busy || readOnly} placeholder="描述已知事实与仍有保留的判断。" onChange={event => change('outcome', event.target.value)} /></label><label>结论依据<textarea aria-label="结论文字依据" value={fields.evidenceNote} maxLength={2000} rows={2} disabled={busy || readOnly} placeholder="写清对应材料、原表位置或核对过程；此处只记文字，不上传附件。" onChange={event => change('evidenceNote', event.target.value)} /></label></details>
        {conflict && <section className="review-note-conflict" aria-label="保存版本冲突"><h3 ref={comparisonHeading} tabIndex={-1}>{conflict.category === 'idempotency_conflict' || conflict.category === 'save_unconfirmed' ? '先查明上次是否已保存' : '另一处已更新这条记录'}</h3><p>你的文字仍在。重读后比较两份内容，再决定采用哪一份；不会静默覆盖。</p><button ref={comparisonButton} type="button" className="button" disabled={conflict.loading} onClick={() => void compareSaved()}>{conflict.loading ? <Loader2 size={13} className="spin" /> : <RefreshCw size={13} />}重读已保存内容</button>{conflict.error && <p className="review-notes-error" role="alert">{conflict.error}</p>}{conflict.absent && !editor.id && conflict.category === 'save_unconfirmed' && <button type="button" className="button" onClick={() => { setConflict(null); setError(''); setNotice('已保留原请求编号和文字。确认后再点保存，避免重复创建。') }}>保留原请求，再次尝试保存</button>}{conflict.note && <><div className="review-note-compare"><div><h4>本机最新保存 · 第 {conflict.note.revision} 版</h4><Comparison fields={conflict.note.fields} /></div><div><h4>我还未保存的文字</h4><Comparison fields={fields} /></div></div>{editable(conflict.note) && <div className="review-note-conflict-actions"><button type="button" className="button" onClick={() => resolveConflict(false)}>采用已保存内容</button><button type="button" className="button" onClick={() => resolveConflict(true)}>保留我的编辑，继续核对</button></div>}</>}</section>}
        {error && <p className="review-notes-error" role="alert">{error}</p>}{notice && <p className="review-notes-notice" role="status">{notice}</p>}
        {discarding && <div className="review-note-discard"><p>放弃后，这份尚未保存的文字会清除。已有本机记录不变。</p><button type="button" className="button" onClick={() => setDiscarding(false)}>继续保留文字</button><button type="button" className="text-button" onClick={discard}>确认放弃未保存文字</button></div>}
        <footer className="review-note-editor-footer"><p>{readOnly ? '仅查看原版本记录。' : '点击保存才写入本机。关闭保留草稿，刷新会丢失未保存文字。'}</p><div>{!readOnly && <button type="button" className="text-button" disabled={busy} onClick={() => setDiscarding(true)}>放弃未保存修改</button>}<button type="button" className="button" disabled={busy} onClick={closeEditor}>{readOnly ? '关闭' : '先关闭，保留文字'}</button>{!readOnly && <button className="button primary" type="submit" disabled={busy || !!conflict}>{busy ? <Loader2 size={14} className="spin" /> : <Check size={14} />}{busy ? '正在保存' : '保存到本机'}</button>}</div></footer>
      </form>
    </dialog>}
  </section>
}

function Comparison({ fields }: { fields: ReviewNoteFields }) {
  return <dl>{([['status', '状态'], ['explanation', '业务解释'], ['nextStep', '下一步'], ['outcome', '结论'], ['evidenceNote', '依据'], ['owner', '跟进人'], ['dueDate', '日期']] as const).map(([key, label]) => <div key={key}><dt>{label}</dt><dd>{key === 'status' ? reviewStatusLabels[fields.status] : fields[key] || '尚未填写'}</dd></div>)}</dl>
}
