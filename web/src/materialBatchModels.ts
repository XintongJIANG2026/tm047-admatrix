export type MaterialCostRelation = '互斥可相加' | '基础已含追投' | '待核对'
export type MaterialCoverage = '已覆盖' | '部分覆盖' | '不可得' | '待核对'
export type MaterialRow = {
  rowId: string; fileRow: number; platform: string; namespace: string; tool: string; product: string
  creativeId: string; creativeName: string; creativeType: string; batchId: string; publishedAt: string
  periodStart: string; periodEnd: string; baseSpend: number | null; reheatSpend: number | null
  costRelation: MaterialCostRelation; impressions: number | null; searchRevenue: number | null
  attributedRevenue: number | null; coverage: MaterialCoverage; gapNote: string; dataAsOf: string
  sourceTitle: string; sourceRow: string | number; identityStatus: 'complete' | 'incomplete'
  issues: string[]; totalCost: number | null; conflictCandidate: boolean; eligible: boolean; publishedAfterPeriodStart?: boolean; currency: 'CNY'; amountUnit: 'yuan'
}
export type MaterialView = {
  schemaVersion: 1; datasetId: string; available: boolean; attachmentId?: string; filename?: string
  contextId: string; mainSource: string; mainFilename: string
  storage: 'process_memory'; rows: MaterialRow[]; counts: Record<string, number>
  totals: { knownCostSubtotal: number | null; eligibleRows: number; totalRows: number }; notices: string[]
}
export type MaterialPreview = MaterialView & { canCommit: boolean; replaceAttachmentId: string | null; previewToken: string }
export type MaterialLane = 'seeding' | 'orders'
export const MATERIAL_PAGE_SIZE = 30
const amountFormatter = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const countFormatter = new Intl.NumberFormat('zh-CN')
export const materialMoney = (value: number | null | undefined) => value == null || !Number.isFinite(value) ? '—' : `¥${amountFormatter.format(value)}`
export const materialCount = (value: number | null | undefined) => value == null || !Number.isFinite(value) ? '—' : countFormatter.format(value)
export const materialText = (value: string | number | null | undefined) => value == null || String(value).trim() === '' ? '未记录' : String(value)
export const hasMaterialConflict = (row: MaterialRow) => row.conflictCandidate
export const materialNeedsReview = (row: MaterialRow) => !row.eligible || row.identityStatus !== 'complete' || row.costRelation === '待核对' || row.coverage !== '已覆盖' || row.issues.length > 0
export function materialAmountCents(value: number): bigint | null {
  if (!Number.isFinite(value)) return null
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/.exec(value.toString())
  if (!match) return null
  const fraction = match[3] || ''
  let cents = BigInt(match[2] + fraction)
  const shift = Number(match[4] || 0) - fraction.length + 2
  if (shift >= 0) cents *= 10n ** BigInt(shift)
  else {
    const divisor = 10n ** BigInt(-shift)
    if (cents % divisor !== 0n) return null
    cents /= divisor
  }
  if (match[1]) cents = -cents
  return cents >= BigInt(Number.MIN_SAFE_INTEGER) && cents <= BigInt(Number.MAX_SAFE_INTEGER) ? cents : null
}
function representableMaterialTotal(cents: bigint): number | null {
  if (cents < BigInt(Number.MIN_SAFE_INTEGER) || cents > BigInt(Number.MAX_SAFE_INTEGER)) return null
  const digits = (cents < 0n ? -cents : cents).toString().padStart(3, '0')
  const amount = Number(`${cents < 0n ? '-' : ''}${digits.slice(0, -2)}.${digits.slice(-2)}`)
  return materialAmountCents(amount) === cents ? amount : null
}
export const eligibleMaterialCost = (row: MaterialRow) => !row.eligible || row.costRelation === '待核对' || row.conflictCandidate || row.totalCost == null || materialAmountCents(row.totalCost) == null ? null : row.totalCost
export function materialStats(rows: MaterialRow[]) {
  const eligible = rows.map(eligibleMaterialCost).filter((cost): cost is number => cost != null)
  const totalCents = eligible.reduce((sum, cost) => sum + materialAmountCents(cost)!, 0n)
  return {
    totalRows: rows.length,
    incompleteIdentityRows: rows.filter(row => row.identityStatus !== 'complete').length,
    unresolvedCostRows: rows.filter(row => eligibleMaterialCost(row) == null).length,
    conflictRows: rows.filter(hasMaterialConflict).length,
    coverageGapRows: rows.filter(row => row.coverage !== '已覆盖').length,
    eligibleRows: eligible.length,
    knownCostSubtotal: eligible.length ? representableMaterialTotal(totalCents) : null,
  }
}
export function filterMaterialRows(rows: MaterialRow[], query: string, issuesOnly: boolean, reheatOnly: boolean) {
  const term = query.trim().toLocaleLowerCase('zh-CN')
  return rows.filter(row => (!term || [row.creativeId, row.creativeName, row.batchId].some(value => value.toLocaleLowerCase('zh-CN').includes(term))) && (!issuesOnly || materialNeedsReview(row)) && (!reheatOnly || (row.reheatSpend != null && row.reheatSpend > 0)))
}
export function assertMaterialView(value: MaterialView, expected: { datasetId: string; source: string; filename: string }) {
  if (value.schemaVersion !== 1 || value.datasetId !== expected.datasetId || value.mainSource !== expected.source || value.mainFilename !== expected.filename || !value.contextId || !Array.isArray(value.rows)) throw new Error('素材附件对应的数据来源或版本已变化，请重新读取后核对。')
  return value
}
export const materialExportColumns = ['素材行标识', '原文件行号', '平台', '账户或来源空间', '投放工具', '商品', '素材ID', '素材名称', '素材类型', '批次ID', '素材发布时间', '期间开始', '期间结束', '基础消耗', '追投消耗', '费用包含关系', '按包含关系重算的费用（未代表可计）', '可核对费用', '曝光次数', '看后搜成交金额', '平台归因成交金额', '覆盖状态', '缺口说明', '数据截止时间', '来源报表', '用户填写的来源行', '身份完整性', '发布时间晚于统计开始', '存在冲突候选', '费用可计', '待核对事项', '币种', '金额单位', '数据版本', '主数据来源', '主数据文件', '主数据上下文', '附件标识', '当前复盘视角', '费用含义', '成交含义']
export function materialExportRow(row: MaterialRow, view: MaterialView, lane: MaterialLane): unknown[] {
  return [row.rowId, row.fileRow, row.platform, row.namespace, row.tool, row.product, row.creativeId, row.creativeName, row.creativeType, row.batchId, row.publishedAt, row.periodStart, row.periodEnd, row.baseSpend, row.reheatSpend, row.costRelation, row.totalCost, eligibleMaterialCost(row), row.impressions, row.searchRevenue, row.attributedRevenue, row.coverage, row.gapNote, row.dataAsOf, row.sourceTitle, row.sourceRow, row.identityStatus === 'complete' ? '身份字段齐全' : '身份字段待补', row.publishedAfterPeriodStart == null ? null : row.publishedAfterPeriodStart ? '是' : '否', row.conflictCandidate ? '是' : '否', eligibleMaterialCost(row) != null ? '是' : '否', row.issues.join('；'), row.currency, row.amountUnit, view.datasetId, view.mainSource, view.mainFilename, view.contextId, view.attachmentId, lane === 'seeding' ? '种草与加热' : '订单与成交', '仅按已确认的费用包含关系计算；待核对或冲突记录不计入可核对费用；缺失不补零', '看后搜与平台归因成交分别保留；不相加，不代表投流增量或因果效果']
}
