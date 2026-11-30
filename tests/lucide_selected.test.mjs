import { strict as assert } from 'node:assert'
import { readFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { dirname, isAbsolute, join } from 'node:path'
import { collectLucideRuntimeImports, createLucideVirtualModule, parseLucideExports, selectedLucideModule } from '../web/lucide-selected.mjs'

assert.deepEqual(collectLucideRuntimeImports(`
  // import { ShouldNotExist } from 'lucide-react'
  const text = "import { AlsoNotAnImport } from 'lucide-react'";
  import type { LucideIcon } from 'lucide-react';
  import type * as LucideTypes from 'lucide-react';
  import { ArrowUp as Up, type IconNode, Check, type LucideProps } from 'lucide-react';
  import { Check as Confirm } from 'lucide-react';
  export type { LucideIcon as IconType } from 'lucide-react';
  export { type LucideProps } from 'lucide-react';
  type LazyType = import('lucide-react').LucideIcon;
  import { Other } from 'another-package';
`, 'imports.tsx'), ['ArrowUp', 'Check'])
assert.deepEqual(collectLucideRuntimeImports("import { type LucideIcon } from 'lucide-react'", 'types.ts'), [])
for (const [source, kind] of [
  ["import Lucide from 'lucide-react'", 'default import'],
  ["import * as Lucide from 'lucide-react'", 'namespace import'],
  ["import 'lucide-react'", 'side-effect import'],
  ["export { Check } from 'lucide-react'", 'runtime re-export'],
  ["export * from 'lucide-react'", 'runtime re-export'],
  ["const icons = import('lucide-react')", 'dynamic import'],
  ["const icons = require('lucide-react')", 'require call'],
  ["import icons = require('lucide-react')", 'require import'],
]) assert.throws(() => collectLucideRuntimeImports(source, 'unsupported.ts'), new RegExp(kind))

const barrelFile = fileURLToPath(new URL('../web/node_modules/lucide-react/dist/esm/lucide-react.js', import.meta.url))
const syntheticBarrel = join(dirname(barrelFile), 'synthetic-barrel.js')
const map = parseLucideExports(`
  export { default as ActualName, default as AliasIcon } from './icons/non-obvious-filename.js';
  export { Factory as FactoryAlias } from './helpers/actual-factory.js';
  export type { DeclaredType } from './types.js';
  import * as index from './icons/index.js'; export { index as icons };
`, syntheticBarrel)
assert.deepEqual(map.get('AliasIcon'), { imported: 'default', path: join(dirname(barrelFile), 'icons/non-obvious-filename.js').replaceAll('\\', '/') })
assert.equal(map.get('FactoryAlias').imported, 'Factory')
assert.equal(map.has('DeclaredType'), false)
assert.equal(map.has('icons'), false)
assert.equal(createLucideVirtualModule(['AliasIcon', 'FactoryAlias', 'AliasIcon'], map), `export { default as AliasIcon } from ${JSON.stringify(map.get('AliasIcon').path)};\nexport { Factory as FactoryAlias } from ${JSON.stringify(map.get('FactoryAlias').path)};\n`)
assert.equal(createLucideVirtualModule([], map), 'export {};\n')
assert.throws(() => createLucideVirtualModule(['UnknownIcon'], map), /No direct runtime export for UnknownIcon/)
assert.throws(() => createLucideVirtualModule(['LucideIcon'], map), /Type-only names must use import type/)
assert.throws(() => parseLucideExports("export { default as Icon } from './../outside.js';", syntheticBarrel), /outside its ESM directory/)
assert.throws(() => parseLucideExports("export { default as Icon } from './a.js'; export { default as Icon } from './b.js';", syntheticBarrel), /Conflicting package export/)

const actual = await selectedLucideModule({ sourceDirectory: fileURLToPath(new URL('../web/src', import.meta.url)), barrelFile })
const actualMap = parseLucideExports(await readFile(barrelFile, 'utf8'), barrelFile)
assert.ok(actual.names.length > 0)
assert.equal(actual.code.trim().split('\n').length, actual.names.length)
for (const name of actual.names) {
  assert.ok(actualMap.has(name), `Actual source icon ${name} is a verified package export`)
  assert.ok(isAbsolute(actualMap.get(name).path), `Absolute ESM path for ${name}`)
  assert.equal(actualMap.get(name).path.includes('\\'), false)
}
assert.equal(actualMap.get('AlertCircle').path, actualMap.get('CircleAlert').path, 'Package alias preserved rather than guessing alert-circle.js')
assert.equal(actual.code.includes('icons/index.js'), false, 'Never import the all-icons index')
assert.equal(actual.code.includes('LucideIcon'), false, 'Types do not enter the runtime virtual module')
console.log(`Lucide selected exports: AST import/type/alias handling, unsupported-import errors, pinned export paths, and ${actual.names.length} actual runtime names across ${actual.files.length} source files passed.`)
