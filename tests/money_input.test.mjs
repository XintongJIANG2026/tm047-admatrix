import { strict as assert } from 'node:assert'
import { mkdtemp, readFile, writeFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'

const require = createRequire(new URL('../web/package.json', import.meta.url))
const ts = require('typescript')
const directory = await mkdtemp(join(tmpdir(), 'admatrix-money-input-'))
try {
  const source = await readFile(new URL('../web/src/moneyInput.ts', import.meta.url), 'utf8')
  await writeFile(join(directory, 'money.mjs'), ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText)
  const { parseMoneyInput, centsToAmount, displayCents, sumMoneyInputs, centShare } = await import(pathToFileURL(join(directory, 'money.mjs')).href)
  assert.equal(parseMoneyInput('').kind, 'empty')
  assert.equal(parseMoneyInput(' \t ').kind, 'empty')
  assert.equal(parseMoneyInput('0').cents, 0n)
  assert.equal(parseMoneyInput('0', true).kind, 'invalid')
  assert.equal(parseMoneyInput(' 001.20 ').cents, 120n)
  assert.equal(parseMoneyInput('1000000000.00').cents, 100_000_000_000n)
  for (const value of ['1000000000.01', '-1', '+1', '1e3', 'Infinity', 'NaN', '.5', '1.', '0.001', '1,000', '1 00', '999999999999999999999']) assert.equal(parseMoneyInput(value).kind, 'invalid', value)
  assert.equal(sumMoneyInputs(['0.10', '0.20', '']).cents, 30n)
  assert.equal(sumMoneyInputs(['0.10', '0.20', '']).assigned, 2)
  assert.equal(sumMoneyInputs(['0', '']).assigned, 1)
  assert.equal(sumMoneyInputs(['1', 'invalid']).cents, null)
  assert.deepEqual(sumMoneyInputs(['1', 'invalid']).invalid, [1])
  assert.equal(sumMoneyInputs(Array(90_072).fill('1000000000.00')).cents, null)
  assert.equal(centsToAmount(1n), '0.01')
  assert.equal(centsToAmount(-1n), '-0.01')
  assert.equal(centsToAmount(100_000_000_000n), '1000000000.00')
  assert.equal(displayCents(30n), '0.30')
  assert.equal(displayCents(null), '—')
  assert.equal(displayCents(-123456n), '-1,234.56')
  assert.equal(centShare(1n, 3n).text, '33.33%')
  assert.equal(centShare(3n, 2n).text, '150.00%')
  assert.equal(centShare(3n, 2n).width, 100)
  assert.equal(centShare(0n, 0n).text, '—')
  assert.equal(centShare(null, 10n).text, '—')
  console.log('Budget money inputs: exact cents, zero/missing, invalid formats, limits and display checks passed.')
} finally { await rm(directory, { recursive: true, force: true }) }
