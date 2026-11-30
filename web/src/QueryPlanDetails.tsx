import type { Answer } from './models'
import './decision-comparison.css'

const groups = { channel: '投放工具', product: '商品', period: '原报表周期' }
export default function QueryPlanDetails({ answer }: { answer: Answer }) {
  const plan = answer.queryPlan
  if (!plan) return null
  if (plan.status === 'refused') return <div className="semantic-plan"><h3>这次问题尚未执行</h3><p>请按提示确认对象、周期或指标，再运行查询。</p></div>
  const sourceRows = [...new Set(answer.table.flatMap(row => Array.isArray(row.sourceRows) ? row.sourceRows as number[] : []))].sort((a, b) => a - b)
  return <section className="semantic-plan" aria-label="本次计算口径"><h3>本次计算口径</h3><dl><dt>查询动作</dt><dd>{plan.intent === 'missing' ? '检查原字段缺失' : '汇总与比较'} · 按{plan.groupBy ? groups[plan.groupBy] : '当前范围'}</dd><dt>结果范围</dt><dd>{Object.keys(plan.scope).length ? Object.entries(plan.scope).map(([key, value]) => `${({ start: '开始', end: '结束', channel: '工具', product: '商品' } as Record<string, string>)[key] || key}：${String(value)}`).join('；') : '当前报表范围'}，与页面筛选取交集</dd><dt>原表记录</dt><dd>{sourceRows.length ? `第 ${sourceRows.join('、')} 行` : plan.intent === 'missing' ? '没有发现符合条件的缺失记录' : '见下方数据证据'}</dd></dl>{plan.metricDefinitions.map(metric => <div className="metric-definition" key={metric.id}><strong>{metric.label} · {metric.unit}</strong><div>{metric.formula}</div><div>{metric.missingPolicy}</div></div>)}<details className="technical-details"><summary>逐组查看来源与覆盖率</summary>{answer.table.map((row, i) => <div key={i}><strong>{String(row.channel || row.product || row.dateLabel || `结果 ${i + 1}`)}</strong><pre>{JSON.stringify({ sourceRows: row.sourceRows, coverageByMetric: row.coverageByMetric }, null, 2)}</pre></div>)}</details></section>
}
