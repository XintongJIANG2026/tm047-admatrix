/** Preserve note text while keeping spreadsheet exports from executing it. */
export function csvCell(value: unknown): string {
  const text = value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value)
  const safe = typeof value === 'string' && /^[\s\uFEFF]*[=+@-]/u.test(text) ? "'" + text : text
  return `"${safe.replaceAll('"', '""')}"`
}

export function encodeCsv(columns: string[], rows: unknown[][]): string {
  return '\uFEFF' + [columns, ...rows].map(row => row.map(csvCell).join(',')).join('\r\n')
}
