import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(new URL('../web/package.json', import.meta.url))
const ts = require('typescript')
const directory = await mkdtemp(join(tmpdir(), 'admatrix-review-notes-models-'))
const originalFetch = globalThis.fetch
let passed = 0
async function check(name, run) {
  try { await run(); passed += 1 } catch (error) { error.message = `${name}: ${error.message}`; throw error }
}
try {
  const source = await readFile(new URL('../web/src/reviewNotesModels.ts', import.meta.url), 'utf8')
  await writeFile(join(directory, 'models.mjs'), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText)
  const { blankReviewFields, reviewContextKey, reviewScopeKey, reviewEditorSignature, reviewEditorDirty, ReviewNotesSession, ReviewNotesError, reviewNotesRequest, shouldVerifyReviewSaveError } = await import(pathToFileURL(join(directory, 'models.mjs')).href)
  const requestId = '00000000-0000-4000-8000-000000000001'
  const makeEditor = () => {
    const editor = { id: null, revision: null, requestId, target: { kind: 'manual', title: '' }, title: 'Synthetic note', contextNote: '', note: null, fields: blankReviewFields(), baseline: '' }
    editor.baseline = reviewEditorSignature(editor)
    return editor
  }
  const filters = { start: '2026-01-01', end: '2026-01-07', channel: 'Synthetic tool', product: '' }

  await check('Blank fields are independent strings', () => {
    const first = blankReviewFields(), second = blankReviewFields()
    assert.equal(first.status, 'open')
    assert.ok(Object.values(first).every(value => typeof value === 'string'))
    first.explanation = 'changed'
    assert.equal(second.explanation, '')
  })
  await check('An unchanged baseline is clean', () => assert.equal(reviewEditorDirty(makeEditor()), false))
  await check('Explanation edits and manual titles become dirty', () => {
    const editor = makeEditor(); editor.fields.explanation = 'synthetic explanation'
    assert.equal(reviewEditorDirty(editor), true)
    const renamed = makeEditor(); renamed.title = 'another synthetic title'
    assert.equal(reviewEditorDirty(renamed), true)
    assert.equal(reviewEditorDirty(null), false)
  })
  await check('Exact input text survives restoration', () => {
    const editor = makeEditor(), session = new ReviewNotesSession()
    editor.fields = { status: 'waiting', explanation: '  exact text\nsecond line\t', nextStep: '', outcome: '0', evidenceNote: ' unresolved ', owner: ' synthetic owner ', dueDate: 'invalid-date' }
    assert.equal(session.set('synthetic-scope', editor), true)
    assert.deepEqual(session.get('synthetic-scope').fields, editor.fields)
  })
  await check('A new draft retains its fixed request UUID', () => {
    const editor = makeEditor(), session = new ReviewNotesSession()
    session.set('synthetic-scope', editor)
    const restored = session.get('synthetic-scope')
    restored.fields.explanation = 'edited after returning'
    session.set('synthetic-scope', restored)
    assert.equal(session.get('synthetic-scope').requestId, requestId)
  })
  await check('Input mutations do not change retained drafts', () => {
    const editor = makeEditor(), session = new ReviewNotesSession()
    session.set('synthetic-scope', editor)
    editor.fields.owner = 'changed after set'; editor.target.title = 'changed after set'
    assert.equal(session.get('synthetic-scope').fields.owner, '')
    assert.equal(session.get('synthetic-scope').target.title, '')
  })
  await check('Returned mutations do not change retained drafts', () => {
    const session = new ReviewNotesSession(); session.set('synthetic-scope', makeEditor())
    const restored = session.get('synthetic-scope'); restored.fields.explanation = 'changed after get'; restored.target.title = 'changed after get'
    assert.equal(session.get('synthetic-scope').fields.explanation, '')
    assert.equal(session.get('synthetic-scope').target.title, '')
  })
  await check('Scope key ordering and empty filter values are canonical', () => {
    assert.equal(reviewScopeKey(filters), reviewScopeKey({ product: '', channel: 'Synthetic tool', end: '2026-01-07', start: '2026-01-01' }))
    assert.equal(reviewScopeKey({ channel: 'Synthetic tool', product: '' }), reviewScopeKey({ channel: 'Synthetic tool' }))
  })
  await check('Root, source and scope boundaries isolate drafts', () => {
    const session = new ReviewNotesSession(), key = reviewContextKey('synthetic-root', 'synthetic-source', filters)
    session.set(key, makeEditor())
    for (const other of [reviewContextKey('other-root', 'synthetic-source', filters), reviewContextKey('synthetic-root', 'other-source', filters), reviewContextKey('synthetic-root', 'synthetic-source', { ...filters, channel: 'Other synthetic tool' })]) assert.equal(session.get(other), null)
    assert.equal(session.get(key).requestId, requestId)
  })
  await check('Eight draft contexts use least-recently-used eviction', () => {
    const session = new ReviewNotesSession()
    for (let index = 0; index < 8; index += 1) session.set(`synthetic-${index}`, makeEditor())
    session.get('synthetic-0'); session.set('synthetic-8', makeEditor())
    assert.equal(session.get('synthetic-1'), null)
    assert.equal(session.get('synthetic-0').requestId, requestId)
    assert.equal(session.get('synthetic-8').requestId, requestId)
  })
  await check('Oversize replacement is rejected without stale restoration', () => {
    const session = new ReviewNotesSession(); session.set('synthetic-scope', makeEditor())
    assert.equal(session.set('synthetic-scope', { ...makeEditor(), contextNote: 'x'.repeat(140_000) }), false)
    assert.equal(session.get('synthetic-scope'), null)
  })
  await check('Clearing one draft preserves other contexts', () => {
    const session = new ReviewNotesSession(); session.set('synthetic-a', makeEditor()); session.set('synthetic-b', makeEditor())
    assert.equal(session.set('synthetic-a', null), true)
    assert.equal(session.get('synthetic-a'), null)
    assert.equal(session.get('synthetic-b').requestId, requestId)
  })
  const respond = (status, value, contentType = 'application/json') => {
    globalThis.fetch = async () => new Response(typeof value === 'string' ? value : JSON.stringify(value), { status, headers: { 'Content-Type': contentType } })
  }
  await check('Revision conflict preserves HTTP status and category', async () => {
    respond(409, { error: 'Synthetic revision conflict', category: 'revision_conflict' })
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.status === 409 && error.category === 'revision_conflict' && error.message === 'Synthetic revision conflict')
  })
  await check('Idempotency conflict stays distinct from revision conflict', async () => {
    respond(409, { error: 'Synthetic request conflict', category: 'idempotency_conflict' })
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.status === 409 && error.category === 'idempotency_conflict')
  })
  await check('Validation and platform failures retain controlled categories', async () => {
    for (const [status, category] of [[400, 'validation_error'], [503, 'platform_unavailable']]) {
      respond(status, { error: 'Synthetic controlled error', category })
      await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.status === status && error.category === category)
    }
  })
  await check('Malformed JSON never echoes the raw response', async () => {
    respond(200, 'synthetic invalid response body')
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.category === 'invalid_response' && !error.message.includes('invalid response body') && !error.message.includes('Unexpected'))
  })
  await check('Non-JSON responses produce a controlled unavailable error', async () => {
    respond(502, 'synthetic server page', 'text/html')
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.status === 502 && error.category === 'unavailable' && !error.message.includes('server page'))
  })
  await check('Network failures use Chinese copy and never echo the browser error', async () => {
    globalThis.fetch = async () => { throw new TypeError('Failed to fetch: synthetic raw error') }
    await assert.rejects(reviewNotesRequest('/synthetic', { method: 'POST' }), error => error instanceof ReviewNotesError && error.status === 0 && error.category === 'network_error' && error.message === '保存连接中断，结果尚未确认，请重读后核对。' && !error.message.includes('Failed to fetch'))
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error instanceof ReviewNotesError && error.category === 'network_error' && error.message === '本机记录暂时未连通，请保留文字后重读。' && !error.message.includes('synthetic raw error'))
  })
  await check('AbortError remains unchanged during fetch and response parsing', async () => {
    const abort = new DOMException('Synthetic aborted request', 'AbortError')
    globalThis.fetch = async () => { throw abort }
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error === abort)
    globalThis.fetch = async () => ({ status: 200, ok: true, headers: new Headers({ 'Content-Type': 'application/json' }), json: async () => { throw abort } })
    await assert.rejects(reviewNotesRequest('/synthetic'), error => error === abort)
  })
  await check('Unconfirmed network and unreadable successful responses require save verification', () => {
    for (const [status, category] of [[0, 'network_error'], [0, 'request_failed'], [200, 'invalid_response'], [200, 'unavailable'], [500, 'storage_failure']]) assert.equal(shouldVerifyReviewSaveError(new ReviewNotesError('Synthetic controlled error', status, category)), true, `${status}:${category}`)
  })
  await check('Controlled validation and conflicts keep their separate save paths', () => {
    for (const [status, category] of [[400, 'validation_error'], [409, 'revision_conflict'], [409, 'idempotency_conflict']]) assert.equal(shouldVerifyReviewSaveError(new ReviewNotesError('Synthetic controlled error', status, category)), false, `${status}:${category}`)
  })
  await check('Unknown save errors require verification while cancellation does not', () => {
    assert.equal(shouldVerifyReviewSaveError(new Error('Synthetic response mismatch')), true)
    assert.equal(shouldVerifyReviewSaveError(new DOMException('Synthetic cancellation', 'AbortError')), false)
  })
  await check('Successful responses and request options pass through unchanged', async () => {
    const payload = { id: requestId, revision: 1 }, abort = new AbortController()
    let received
    globalThis.fetch = async (url, options) => { received = { url, options }; return new Response(JSON.stringify(payload), { status: 200, headers: { 'Content-Type': 'application/json' } }) }
    const options = { method: 'POST', signal: abort.signal, body: 'synthetic body' }
    assert.deepEqual(await reviewNotesRequest('/synthetic', options), payload)
    assert.equal(received.url, '/synthetic'); assert.equal(received.options, options)
  })
  console.log(`Review note models: ${passed} synthetic checks passed; no network or private storage used.`)
} finally { globalThis.fetch = originalFetch; await rm(directory, { recursive: true, force: true }) }
