import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(new URL('../web/package.json', import.meta.url))
const ts = require(process.env.ADMATRIX_TYPESCRIPT || 'typescript')
const directory = await mkdtemp(join(tmpdir(), 'admatrix-material-models-'))
try {
  const source = await readFile(new URL('../web/src/materialBatchModels.ts', import.meta.url), 'utf8')
  await writeFile(join(directory, 'materials.mjs'), ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  }).outputText)
  const m = await import(pathToFileURL(join(directory, 'materials.mjs')).href)
  const row = (changes = {}) => ({
    rowId: 'synthetic', fileRow: 2, platform: '合成平台', namespace: '合成账户', tool: '合成工具', product: '',
    creativeId: 'c1', creativeName: '合成素材', creativeType: '', batchId: 'b1', publishedAt: '',
    periodStart: '2026-10-01', periodEnd: '2026-10-07', baseSpend: .10, reheatSpend: .20,
    costRelation: '互斥可相加', impressions: 0, searchRevenue: null, attributedRevenue: 0,
    coverage: '已覆盖', gapNote: '', dataAsOf: '2026-10-08', sourceTitle: '合成源表', sourceRow: '53',
    identityStatus: 'complete', issues: [], totalCost: .30, conflictCandidate: false, eligible: true,
    currency: 'CNY', amountUnit: 'yuan', ...changes,
  })
  assert.equal(m.materialMoney(null), '—')
  assert.equal(m.materialMoney(0), '¥0.00')
  assert.equal(m.materialCount(null), '—')
  assert.equal(m.materialCount(0), '0')
  assert.equal(m.materialAmountCents(90071992547409.90), 9007199254740990n)
  for (const amount of [NaN, Infinity, .001, 1e-7, .30000000000000004, 90071992547410])
    assert.equal(m.materialAmountCents(amount), null)
  assert.equal(m.materialStats([row({ totalCost: .1 }), row({ totalCost: .2 })]).knownCostSubtotal, .3)
  assert.equal(m.materialStats([]).knownCostSubtotal, null)
  assert.equal(m.materialStats([row({ totalCost: 0 })]).knownCostSubtotal, 0)
  const conflict = row({ conflictCandidate: true, eligible: false })
  const missing = row({ totalCost: null, eligible: false, coverage: '部分覆盖', gapNote: '合成缺口' })
  assert.equal(m.eligibleMaterialCost(conflict), null)
  assert.equal(m.materialStats([conflict, missing]).knownCostSubtotal, null)
  const huge = m.materialStats([row({ totalCost: 90071992547409.90 }), row({ totalCost: .01 })])
  assert.equal(huge.knownCostSubtotal, null)
  assert.equal(huge.eligibleRows, 2)
  const overflow = m.materialStats(Array(3).fill(row({ totalCost: 40000000000000 })))
  assert.equal(overflow.knownCostSubtotal, null)
  assert.equal(overflow.eligibleRows, 3)
  const rows = [row(), conflict, missing, row({ creativeId: 'other', creativeName: '别的合成素材', reheatSpend: 0 })]
  assert.equal(m.filterMaterialRows(rows, 'c1', true, false).length, 2)
  assert.equal(m.filterMaterialRows(rows, 'other', false, true).length, 0)
  const view = { schemaVersion: 1, datasetId: 'root', mainSource: 'import', mainFilename: 'synthetic.csv', contextId: 'ctx', attachmentId: 'attachment', rows }
  assert.equal(m.assertMaterialView(view, { datasetId: 'root', source: 'import', filename: 'synthetic.csv' }), view)
  assert.throws(() => m.assertMaterialView(view, { datasetId: 'root', source: 'import', filename: 'other.csv' }))
  const exported = m.materialExportRow(conflict, view, 'orders')
  assert.equal(exported.length, m.materialExportColumns.length)
  assert.equal(exported[m.materialExportColumns.indexOf('按包含关系重算的费用（未代表可计）')], .3)
  assert.equal(exported[m.materialExportColumns.indexOf('可核对费用')], null)
  assert.equal(exported[m.materialExportColumns.indexOf('数据版本')], 'root')
  console.log('Material models: exact cents, unknown/zero, conflict, search scope and export provenance passed.')
} finally { await rm(directory, { recursive: true, force: true }) }
