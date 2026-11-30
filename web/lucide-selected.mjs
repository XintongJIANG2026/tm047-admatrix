import { readFile, readdir } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { dirname, isAbsolute, join, normalize, relative, resolve } from 'node:path'
import ts from 'typescript'

const virtualId = '\0admatrix:lucide-selected'
const sourceExtensions = /\.(?:[cm]?[jt]s|[jt]sx)$/i
const identifier = /^[A-Za-z_$][\w$]*$/
const normalizedAbsolute = value => normalize(resolve(value)).replaceAll('\\', '/')
const namesFrom = names => [...new Set(names)].sort()
const isLucide = node => node && ts.isStringLiteral(node) && node.text === 'lucide-react'

function sourceFile(source, filename) {
  const file = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true)
  if (file.parseDiagnostics.length) {
    const message = ts.flattenDiagnosticMessageText(file.parseDiagnostics[0].messageText, '\n')
    throw new Error(`[lucide-selected] Cannot parse ${filename}: ${message}`)
  }
  return file
}

/** Read explicit runtime named imports, keeping exported names rather than local aliases. */
export function collectLucideRuntimeImports(source, filename = 'source.tsx') {
  const file = sourceFile(source, filename)
  const names = new Set()
  const unsupported = kind => { throw new Error(`[lucide-selected] Unsupported ${kind} from lucide-react in ${filename}. Use explicit named runtime imports; mark type imports with import type or inline type.`) }
  for (const statement of file.statements) {
    if (ts.isImportDeclaration(statement) && isLucide(statement.moduleSpecifier)) {
      const clause = statement.importClause
      if (!clause) unsupported('side-effect import')
      if (clause.isTypeOnly) continue
      if (clause.name) unsupported('default import')
      if (!clause.namedBindings || !ts.isNamedImports(clause.namedBindings)) unsupported('namespace import')
      for (const specifier of clause.namedBindings.elements) {
        if (specifier.isTypeOnly) continue
        const name = (specifier.propertyName || specifier.name).text
        if (!identifier.test(name)) unsupported(`named import ${JSON.stringify(name)}`)
        names.add(name)
      }
    }
    if (ts.isExportDeclaration(statement) && isLucide(statement.moduleSpecifier) && !statement.isTypeOnly) {
      if (!statement.exportClause || !ts.isNamedExports(statement.exportClause) || statement.exportClause.elements.some(item => !item.isTypeOnly)) unsupported('runtime re-export')
    }
    if (ts.isImportEqualsDeclaration(statement) && !statement.isTypeOnly && ts.isExternalModuleReference(statement.moduleReference) && isLucide(statement.moduleReference.expression)) unsupported('require import')
  }
  const inspectCalls = node => {
    if (ts.isCallExpression(node) && isLucide(node.arguments[0])) {
      if (node.expression.kind === ts.SyntaxKind.ImportKeyword) unsupported('dynamic import')
      if (ts.isIdentifier(node.expression) && node.expression.text === 'require') unsupported('require call')
    }
    ts.forEachChild(node, inspectCalls)
  }
  inspectCalls(file)
  return namesFrom(names)
}

/** Derive every runtime alias and module path from the installed package barrel. */
export function parseLucideExports(source, barrelFile) {
  const file = sourceFile(source, barrelFile)
  const exports = new Map()
  const esmDirectory = dirname(resolve(barrelFile))
  for (const statement of file.statements) {
    if (!ts.isExportDeclaration(statement) || statement.isTypeOnly || !statement.moduleSpecifier || !ts.isStringLiteral(statement.moduleSpecifier) || !statement.exportClause || !ts.isNamedExports(statement.exportClause)) continue
    const specifier = statement.moduleSpecifier.text
    if (!specifier.startsWith('./')) throw new Error(`[lucide-selected] Unsupported package export path ${JSON.stringify(specifier)} in ${barrelFile}.`)
    const target = resolve(esmDirectory, specifier)
    const within = relative(esmDirectory, target)
    if (within === '..' || within.startsWith('../') || within.startsWith('..\\') || isAbsolute(within)) throw new Error('[lucide-selected] A package export points outside its ESM directory.')
    for (const element of statement.exportClause.elements) {
      if (element.isTypeOnly) continue
      const imported = (element.propertyName || element.name).text
      const exported = element.name.text
      if (!identifier.test(imported) || !identifier.test(exported)) throw new Error('[lucide-selected] The package contains an unsupported runtime export name.')
      const entry = { imported, path: normalizedAbsolute(target) }
      const previous = exports.get(exported)
      if (previous && (previous.imported !== entry.imported || previous.path !== entry.path)) throw new Error(`[lucide-selected] Conflicting package export ${exported}.`)
      exports.set(exported, entry)
    }
  }
  return exports
}

export function createLucideVirtualModule(names, exportMap) {
  const exports = namesFrom(names).map(name => {
    if (!identifier.test(name)) throw new Error(`[lucide-selected] Unsupported runtime import name ${JSON.stringify(name)}.`)
    const entry = exportMap.get(name)
    if (!entry) throw new Error(`[lucide-selected] No direct runtime export for ${name} in the installed lucide-react barrel. Type-only names must use import type; namespace collections are not supported.`)
    return `export { ${entry.imported} as ${name} } from ${JSON.stringify(entry.path)};`
  })
  return exports.length ? exports.join('\n') + '\n' : 'export {};\n'
}

async function sourceFiles(directory) {
  const entries = await readdir(directory, { withFileTypes: true })
  const nested = await Promise.all(entries.filter(entry => !entry.name.startsWith('.')).map(entry => {
    const path = join(directory, entry.name)
    return entry.isDirectory() ? sourceFiles(path) : entry.isFile() && sourceExtensions.test(entry.name) ? [path] : []
  }))
  return nested.flat().sort()
}

export async function selectedLucideModule({ sourceDirectory, barrelFile }) {
  const files = await sourceFiles(sourceDirectory)
  const [barrel, sources] = await Promise.all([readFile(barrelFile, 'utf8'), Promise.all(files.map(file => readFile(file, 'utf8')))])
  const names = namesFrom(sources.flatMap((source, index) => collectLucideRuntimeImports(source, files[index])))
  const exportMap = parseLucideExports(barrel, barrelFile)
  return { code: createLucideVirtualModule(names, exportMap), names, files, barrelFile: normalizedAbsolute(barrelFile) }
}

/** Build only: leave source imports and TypeScript's normal package declarations intact. */
export function lucideSelectedPlugin() {
  let root
  let code
  return {
    name: 'admatrix-lucide-selected',
    apply: 'build',
    enforce: 'pre',
    configResolved(config) { root = config.root },
    async buildStart() {
      const require = createRequire(join(root, 'package.json'))
      const packageFile = require.resolve('lucide-react/package.json')
      const result = await selectedLucideModule({ sourceDirectory: join(root, 'src'), barrelFile: join(dirname(packageFile), 'dist/esm/lucide-react.js') })
      code = result.code
      for (const file of [result.barrelFile, ...result.files]) this.addWatchFile(file)
    },
    resolveId(source) { if (source === 'lucide-react') return virtualId },
    load(id) {
      if (id !== virtualId) return
      if (code === undefined) throw new Error('[lucide-selected] Runtime icon imports were requested before the source scan completed.')
      return code
    },
  }
}
