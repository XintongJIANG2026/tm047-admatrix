import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(new URL('../web/package.json', import.meta.url))
const ts = require('typescript')
const directory = await mkdtemp(join(tmpdir(), 'admatrix-csv-export-'))
try {
  const source = await readFile(new URL('../web/src/csv.ts', import.meta.url), 'utf8')
  await writeFile(join(directory, 'csv.mjs'), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText)
  const { csvCell, encodeCsv } = await import(pathToFileURL(join(directory, 'csv.mjs')).href)
  for (const note of ['=1+1', '  =1+1', '\t@SUM(1)', '\r\n+1', '\uFEFF-1', ' @SUM(1)']) {
    assert.equal(csvCell(note), '"\'' + note + '"', 'Free-text notes remain literal spreadsheet cells')
  }
  assert.equal(csvCell(-1.25), '"-1.25"', 'Numeric negative amounts stay numeric')
  assert.equal(csvCell(0), '"0"')
  assert.equal(csvCell(null), '""')
  assert.equal(csvCell(undefined), '""')
  assert.equal(csvCell('  普通复核依据'), '"  普通复核依据"', 'Ordinary whitespace is preserved')
  assert.equal(csvCell('理由含"引号",逗号\n下一行'), '"理由含""引号"",逗号\n下一行"')
  assert.equal(encodeCsv(['工具', '说明'], [['AD', '先核对,再调整'], ['合约', null]]), '\uFEFF"工具","说明"\r\n"AD","先核对,再调整"\r\n"合约",""')
  assert.equal(csvCell({ start: '2026-01-12', end: '2026-01-18' }), '"{""start"":""2026-01-12"",""end"":""2026-01-18""}"')
  console.log('CSV export: literal free-text notes, formula prefixes, numbers, quoting and UTF-8 row format passed.')
} finally { await rm(directory, { recursive: true, force: true }) }
