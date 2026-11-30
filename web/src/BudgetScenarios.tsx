import { useState } from 'react'
import { ArrowRight, Check, Copy } from 'lucide-react'
import { displayCents } from './moneyInput'
import { downloadCsv } from './models'
import './decision-comparison.css'

type ScenarioAllocation = { channel: string; amountCents: number; share: number; lowerHeadroomCents: number; upperHeadroomCents: number; activeConstraints: string[] }
type Scenario = { id: string; status: string; message?: string; allocations: ScenarioAllocation[] | null; certificate: { sameTotal: boolean; sameConstraints: boolean; boundsSatisfied: boolean; balanceCents: number } | null; hhi: number | null; comparisonWithCurrent: { turnoverCents: number; turnoverShare: number; deltas: { channel: string; deltaCents: number; shareDelta: number }[] } | null }
export type ScenarioComparison = { status: string; message?: string; totalBudgetCents: number; constraintSetId: string; constraints: { channel: string; lowerLimitCents: number | null; upperLimitCents: number | null; fixedAmountCents: number | null }[]; scenarios: Scenario[]; predictsRevenue: false; executed: false }
const titles: Record<string, string> = { current: '当前草案', historical_share: '历史份额参考', equal_share: '等额参考' }
const descriptions: Record<string, string> = { current: '你填写的分配。', historical_share: '先保留固定额和最低额，剩余按历史消耗分配。', equal_share: '先保留固定额和最低额，剩余在可调工具间等额分配。' }
const constraintLabels: Record<string, string> = { fixed: '固定金额', lower: '最低额', upper: '上限', minimum: '最低额', maximum: '上限', min: '最低额', max: '上限', fixed_amount: '固定金额', lower_bound: '最低额', upper_bound: '上限' }
const amount = (value: number) => `¥${displayCents(BigInt(value))}`

export default function BudgetScenarios({ comparison, onUse }: { comparison: ScenarioComparison; onUse: (allocations: ScenarioAllocation[]) => void }) {
  const [selected, setSelected] = useState('current')
  const scenarios = comparison.scenarios || []
  const scenario = scenarios.find(value => value.id === selected) || scenarios[0]
  const current = scenarios.find(value => value.id === 'current')
  const available = scenario?.allocations && scenario.certificate?.sameTotal && scenario.certificate.sameConstraints && scenario.certificate.boundsSatisfied
  function exportComparison() { downloadCsv('AdMatrix-预算方案对照.csv', ['方案', '工具', '金额_元', '占预算比例', '相对当前差额_元', '共同总预算_元', '约束集合', '说明'], scenarios.flatMap(value => (value.allocations || []).map(row => [titles[value.id], row.channel, (row.amountCents / 100).toFixed(2), row.share, ((row.amountCents - (current?.allocations?.find(item => item.channel === row.channel)?.amountCents || 0)) / 100).toFixed(2), (comparison.totalBudgetCents / 100).toFixed(2), comparison.constraintSetId, '金额结构比较；不预测收益；未执行投放']))) }
  return <section className="scenario-comparison" aria-label="预算方案比较">
    <header><div><span className="eyebrow">ALLOCATION STUDY</span><h2>换一种分法，再看一眼</h2><p>总预算、固定额和上下限保持一致。对照分配差异，再决定采用哪一份。</p></div><span className="scenario-unit">人民币 · 元</span></header>
    {comparison.status === 'unavailable' ? <p className="small-notice">{comparison.message || '先完成总额分配并修正金额约束，再比较方案。'}</p> : <>
      <div className="scenario-tabs" role="tablist" aria-label="选择预算方案">{scenarios.map(value => <button key={value.id} id={`scenario-${value.id}`} role="tab" aria-selected={value.id === selected} aria-controls="scenario-panel" onClick={() => setSelected(value.id)}>{titles[value.id] || value.id}{value.status === 'unavailable' && <small>暂不可用</small>}</button>)}</div>
      {scenario && <div id="scenario-panel" role="tabpanel" aria-labelledby={`scenario-${scenario.id}`}><p className="scenario-explanation">{descriptions[scenario.id]}</p>{!available ? <p className="small-notice">{scenario.message || '当前来源或约束无法形成这个参考方案。'}</p> : <>
        <div className="scenario-statistics"><div><span>计划总额</span><strong>{amount(comparison.totalBudgetCents)}</strong></div><div><span>相对当前草案的调仓额</span><strong>{amount(scenario.comparisonWithCurrent?.turnoverCents || 0)}</strong><small>差额绝对值之和的一半</small></div><div><span>预算集中度 HHI</span><strong>{scenario.hhi == null ? '—' : scenario.hhi.toFixed(3)}</strong><small>份额平方和；更高表示更集中</small></div></div>
        <div className="scenario-chart-legend"><span><i />当前草案</span><span><i />所选方案</span><small>占总预算比例</small></div>
        <div className="scenario-allocation-plot">{scenario.allocations!.map(row => { const prior = current?.allocations?.find(value => value.channel === row.channel); const delta = row.amountCents - (prior?.amountCents || 0); return <div className="scenario-plot-row" key={row.channel}><strong>{row.channel}</strong><div className="scenario-paired-bars"><div style={{ width: `${(prior?.share || 0) * 100}%` }} /><div style={{ width: `${row.share * 100}%` }} /></div><span>{amount(row.amountCents)}<small>{delta > 0 ? '+' : delta < 0 ? '−' : ''}{amount(Math.abs(delta))}</small></span></div> })}</div>
        <div className="scenario-constraint-table" tabIndex={0}><table><caption>所选方案的约束余量</caption><thead><tr><th>工具</th><th>距最低额</th><th>距上限</th><th>已触及约束</th></tr></thead><tbody>{scenario.allocations!.map(row => <tr key={row.channel}><th>{row.channel}</th><td>{comparison.constraints.some(item => item.channel === row.channel && (item.lowerLimitCents != null || item.fixedAmountCents != null)) ? amount(row.lowerHeadroomCents) : '未声明'}</td><td>{comparison.constraints.some(item => item.channel === row.channel && (item.upperLimitCents != null || item.fixedAmountCents != null)) ? amount(row.upperHeadroomCents) : '未声明'}</td><td>{row.activeConstraints.length ? [...new Set(row.activeConstraints.map(value => constraintLabels[value] || value))].join('、') : '无'}</td></tr>)}</tbody></table></div>
        <div className="scenario-certificate"><span><Check size={14} />总额一致</span><span><Check size={14} />约束一致</span><span><Check size={14} />精确到分</span>{scenario.id !== 'current' && <button className="text-button" onClick={() => onUse(scenario.allocations!)}><Copy size={13} />采用这份参考，再填写理由<ArrowRight size={13} /></button>}</div>
      </>}</div>}
      <button className="text-button" onClick={exportComparison}>导出方案对照 <ArrowRight size={13} /></button>
      <p className="scenario-footnote">参考方案用于比较分配结构，不预测收益，也不按历史 ROI 推荐投放。集中度不等于风险或效果。未声明的上下限仍需业务核对。</p>
    </>}
  </section>
}
