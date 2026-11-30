export type BudgetSessionContext = {
  rootId: string
  datasetId: string
  source: string
  filterQuery: string
  channels: string[]
  referencePeriods: { start: string; end: string }[]
}

export type BudgetSessionField = { channel: string; amount: string; minimum: string; maximum: string; fixed: string; reason: string }
export type BudgetSessionDraft = {
  total: string
  fields: BudgetSessionField[]
  maxChange: string
  start: string
  end: string
  objective: string
  basisNote: string
  reviewOwner: string
}

const compare = (a: string, b: string) => a < b ? -1 : a > b ? 1 : 0
const membership = (channels: string[]) => [...new Set(channels)].sort(compare)

export function budgetSessionKey(context: BudgetSessionContext): string {
  const query = [...new URLSearchParams(context.filterQuery)].sort(([ak, av], [bk, bv]) => compare(ak, bk) || compare(av, bv))
  const periods = context.referencePeriods.map(period => [period.start, period.end]).sort(([as, ae], [bs, be]) => compare(as, bs) || compare(ae, be))
  return JSON.stringify([context.rootId, context.datasetId, context.source, new URLSearchParams(query).toString(), membership(context.channels), periods])
}

// Only editor inputs cross navigation. Verification, API responses and history never enter the cache.
function inputCopy(draft: BudgetSessionDraft): BudgetSessionDraft | null {
  const { total, maxChange, start, end, objective, basisNote, reviewOwner } = draft
  if (![total, maxChange, start, end, objective, basisNote, reviewOwner].every(value => typeof value === 'string') || !Array.isArray(draft.fields)) return null
  const fields: BudgetSessionField[] = []
  for (const field of draft.fields) {
    if (!field || ![field.channel, field.amount, field.minimum, field.maximum, field.fixed, field.reason].every(value => typeof value === 'string')) return null
    fields.push({ channel: field.channel, amount: field.amount, minimum: field.minimum, maximum: field.maximum, fixed: field.fixed, reason: field.reason })
  }
  return { total, fields, maxChange, start, end, objective, basisNote, reviewOwner }
}

export class BudgetSessionCache {
  private readonly entries = new Map<string, string>()
  private characters = 0
  private currentGeneration = 0

  constructor(private readonly maxEntries = 12, private readonly maxCharacters = 1_048_576) {
    if (!Number.isInteger(maxEntries) || maxEntries < 1 || maxEntries > 128 || !Number.isSafeInteger(maxCharacters) || maxCharacters < 1 || maxCharacters > 16_777_216) throw new RangeError('Invalid budget session cache bounds.')
  }

  get size(): number { return this.entries.size }
  get generation(): number { return this.currentGeneration }

  get(context: BudgetSessionContext): BudgetSessionDraft | null {
    const key = budgetSessionKey(context), entry = this.entries.get(key)
    if (entry === undefined) return null
    this.entries.delete(key); this.entries.set(key, entry)
    return JSON.parse(entry) as BudgetSessionDraft
  }

  set(context: BudgetSessionContext, draft: BudgetSessionDraft, generation = this.currentGeneration): boolean {
    if (generation !== this.currentGeneration) return false
    const key = budgetSessionKey(context), copy = inputCopy(draft), previous = this.entries.get(key)
    // A rejected replacement must not leave stale earlier text available for restoration.
    if (previous !== undefined) { this.entries.delete(key); this.characters -= key.length + previous.length }
    if (!copy || copy.fields.length !== membership(context.channels).length || JSON.stringify(membership(copy.fields.map(field => field.channel))) !== JSON.stringify(membership(context.channels))) return false
    const entry = JSON.stringify(copy)
    if (key.length + entry.length > this.maxCharacters) return false
    while (this.entries.size >= this.maxEntries || this.characters + key.length + entry.length > this.maxCharacters) {
      const oldest = this.entries.keys().next().value as string | undefined
      if (oldest === undefined) break
      this.characters -= oldest.length + this.entries.get(oldest)!.length
      this.entries.delete(oldest)
    }
    this.entries.set(key, entry); this.characters += key.length + entry.length
    return true
  }

  clear(): void {
    this.entries.clear(); this.characters = 0; this.currentGeneration += 1
  }
}
