/** Budget inputs only. Source report precision and other screens are unchanged. */
export const MAX_MONEY_CENTS = 100_000_000_000n // Same single-amount ceiling as the API: 1 billion yuan.
export const MAX_SAFE_TOTAL_CENTS = 9_007_199_254_740_991n
export type MoneyInput = { kind: 'empty'; cents: null } | { kind: 'invalid'; cents: null; error: string } | { kind: 'valid'; cents: bigint }

export function parseMoneyInput(value: string, positive = false): MoneyInput {
  const text = value.trim()
  if (!text) return { kind: 'empty', cents: null }
  if (text.length > 20 || !/^\d+(?:\.\d{1,2})?$/.test(text)) return { kind: 'invalid', cents: null, error: '金额须为非负数，最多两位小数。' }
  const [whole, decimal = ''] = text.split('.')
  const cents = BigInt(whole) * 100n + BigInt(decimal.padEnd(2, '0'))
  if (cents > MAX_MONEY_CENTS) return { kind: 'invalid', cents: null, error: '单项金额不得超过 10 亿元。' }
  if (positive && cents <= 0n) return { kind: 'invalid', cents: null, error: '计划总预算须大于零。' }
  return { kind: 'valid', cents }
}

export function centsToAmount(cents: bigint): string {
  const absolute = cents < 0n ? -cents : cents
  return `${cents < 0n ? '-' : ''}${absolute / 100n}.${String(absolute % 100n).padStart(2, '0')}`
}

export function displayCents(cents: bigint | null): string {
  if (cents == null) return '—'
  const absolute = cents < 0n ? -cents : cents
  return `${cents < 0n ? '-' : ''}${new Intl.NumberFormat('zh-CN').format(absolute / 100n)}.${String(absolute % 100n).padStart(2, '0')}`
}

export function sumMoneyInputs(values: string[]): { cents: bigint | null; assigned: number; invalid: number[] } {
  let total = 0n, assigned = 0
  const invalid: number[] = []
  values.forEach((value, index) => { const parsed = parseMoneyInput(value); if (parsed.kind === 'invalid') invalid.push(index); else if (parsed.kind === 'valid') { total += parsed.cents; assigned += 1 } })
  if (total > MAX_SAFE_TOTAL_CENTS) return { cents: null, assigned, invalid: [...invalid, -1] }
  return { cents: invalid.length ? null : total, assigned, invalid }
}

/** Rounded display basis points only; the cent amounts never pass through Number. */
export function centShare(part: bigint | null, total: bigint | null): { text: string; width: number } {
  if (part == null || total == null || total <= 0n || part < 0n) return { text: '—', width: 0 }
  const points = (part * 10_000n + total / 2n) / total
  return { text: `${points / 100n}.${String(points % 100n).padStart(2, '0')}%`, width: Number(points > 10_000n ? 10_000n : points) / 100 }
}
