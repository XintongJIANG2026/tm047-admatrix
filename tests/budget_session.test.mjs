import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(new URL('../web/package.json', import.meta.url))
const ts = require('typescript')
const directory = await mkdtemp(join(tmpdir(), 'admatrix-budget-session-'))
try {
  const source = await readFile(new URL('../web/src/budgetSession.ts', import.meta.url), 'utf8')
  await writeFile(join(directory, 'session.mjs'), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText)
  const { BudgetSessionCache, budgetSessionKey } = await import(pathToFileURL(join(directory, 'session.mjs')).href)
  const context = {
    rootId: 'synthetic-root-a', datasetId: 'synthetic-scope-a', source: 'synthetic-source',
    filterQuery: 'product=synthetic+product&end=2026-01-14&start=2026-01-08',
    channels: ['synthetic-beta', 'synthetic-alpha'],
    referencePeriods: [{ start: '2026-01-08', end: '2026-01-14' }, { start: '2026-01-01', end: '2026-01-07' }],
  }
  const draft = {
    total: ' 001.20 ', maxChange: 'invalid%', start: '', end: '2026-02-30',
    objective: '  synthetic objective  ', basisNote: 'first line\nsecond line\t', reviewOwner: ' synthetic reviewer ',
    fields: [
      { channel: 'synthetic-beta', amount: '', minimum: '0', maximum: '1e3', fixed: '', reason: ' exact spacing ' },
      { channel: 'synthetic-alpha', amount: '0', minimum: '', maximum: '', fixed: '0.00', reason: '' },
    ],
  }
  const cache = new BudgetSessionCache()
  assert.equal(cache.get(context), null)
  assert.equal(cache.set(context, draft), true)
  assert.deepEqual(cache.get(context), draft, 'Empty, zero, invalid and whitespace inputs must remain exact.')
  const canonicalContext = {
    ...context, filterQuery: 'start=2026-01-08&product=synthetic%20product&end=2026-01-14',
    channels: [...context.channels].reverse(), referencePeriods: [...context.referencePeriods].reverse(),
  }
  assert.equal(budgetSessionKey(context), budgetSessionKey(canonicalContext))
  assert.deepEqual(cache.get(canonicalContext), draft)
  for (const changed of [
    { rootId: 'synthetic-root-b' }, { datasetId: 'synthetic-scope-b' }, { source: 'synthetic-other-source' },
    { filterQuery: `${context.filterQuery}&channel=synthetic-alpha` },
    { channels: ['synthetic-alpha'] },
    { referencePeriods: [{ start: '2026-01-08', end: '2026-01-15' }] },
  ]) assert.equal(cache.get({ ...context, ...changed }), null, 'Every context boundary must isolate drafts.')

  const modified = structuredClone(draft)
  cache.set(context, modified)
  modified.total = 'changed after set'; modified.fields[0].reason = 'changed after set'
  const returned = cache.get(context)
  returned.total = 'changed after get'; returned.fields[0].amount = 'changed after get'
  assert.deepEqual(cache.get(context), draft, 'Callers must not mutate retained inputs through either direction.')
  cache.set(context, {
    ...draft, verification: { signature: 'old-check', draft: { executed: true } }, busy: true,
    error: 'old request error', undo: draft.fields, advanced: true,
    fields: draft.fields.map(field => ({ ...field, verification: { approved: true } })),
  })
  assert.deepEqual(cache.get(context), draft, 'Only the input whitelist may be retained, never checks or API state.')
  assert.equal(cache.set(context, { ...draft, fields: [draft.fields[0]] }), false, 'Channel membership must match the context.')
  assert.equal(cache.get(context), null, 'A rejected replacement must not leave an older draft available.')

  const lru = new BudgetSessionCache(2)
  const a = { ...context, datasetId: 'synthetic-a' }, b = { ...context, datasetId: 'synthetic-b' }, c = { ...context, datasetId: 'synthetic-c' }
  lru.set(a, draft); lru.set(b, draft); lru.get(a); lru.set(c, draft)
  assert.equal(lru.size, 2)
  assert.equal(lru.get(b), null)
  assert.deepEqual(lru.get(a), draft)
  assert.deepEqual(lru.get(c), draft)

  const footprint = budgetSessionKey(a).length + JSON.stringify(draft).length
  const bounded = new BudgetSessionCache(12, footprint * 2 - 1)
  assert.equal(bounded.set(a, draft), true); assert.equal(bounded.set(b, draft), true)
  assert.equal(bounded.size, 1, 'Serialized character limits also bound retained memory.')
  assert.equal(bounded.get(a), null)
  bounded.set(c, draft)
  assert.equal(bounded.set(c, { ...draft, basisNote: 'x'.repeat(footprint * 3) }), false)
  assert.equal(bounded.get(c), null, 'Oversize replacement must not restore stale earlier text.')
  assert.equal(bounded.size, 0)

  const generation = cache.generation
  cache.clear()
  assert.equal(cache.size, 0)
  assert.equal(cache.get(context), null)
  assert.equal(cache.set(context, draft, generation), false, 'Unmount cleanup from an old version must not repopulate a cleared cache.')
  assert.equal(cache.set(context, draft), true)
  for (const bounds of [[0], [129], [1.5], [12, 0], [12, Infinity]]) assert.throws(() => new BudgetSessionCache(...bounds), RangeError)
  assert.equal(/localStorage|sessionStorage|fetch\(|indexedDB/.test(source), false)
  console.log('Budget session: exact inputs, canonical context isolation, clone safety, input-only retention, bounded eviction and clear generations passed.')
} finally { await rm(directory, { recursive: true, force: true }) }
