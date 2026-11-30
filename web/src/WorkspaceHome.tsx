import { ArrowRight, ArrowUpRight, Check, CircleAlert, Database, FileText, Layers3, MessageSquareText, Network, ShieldCheck, SlidersHorizontal, Sparkles } from 'lucide-react'
import type { ConnectionData, KnowledgeGraph, Summary } from './models'
import { LiveGraphPreview } from './SpatialMap'
import { count, money, number, snapshot, sourceLabel, scopeLabel } from './models'

export default function WorkspaceHome({ summary, connections, graph, onDemo, onNavigate, onAsk }: { summary: Summary; connections: ConnectionData | null; graph: KnowledgeGraph|null; onDemo:()=>void; onNavigate: (view: 'ledger' | 'draft' | 'sources' | 'map' | 'lab') => void; onAsk: (text: string) => void }) {
  const total = summary.kpis.spend
  const coverage = summary.kpis.revenueCoverage
  const missingRows = coverage && !coverage.complete ? coverage.totalRows - coverage.knownRows : 0
  const missingChannels = summary.channels.filter(channel =>
    channel.revenueCoverage ? !channel.revenueCoverage.complete : channel.revenue == null,
  )
  const tasks = [
    { title: '核对数据', detail: '导入周报，检查周期和字段', icon: Database, action: () => onNavigate('sources') },
    { title: '复盘投放', detail: '比较工具，核对素材与追投', icon: Layers3, action: () => onNavigate('ledger') },
    { title: '直接问数', detail: '答案带上口径和来源', icon: MessageSquareText, action: () => onAsk(snapshot(summary) ? '哪些渠道缺失成交金额？' : '各渠道的花费是多少？') },
    { title: '比较预算', detail: '同总额、固定费与上下限', icon: SlidersHorizontal, action: () => onNavigate('draft') },
  ]
  return <section className="home-desk">
    <header className="home-heading"><div><span className="eyebrow">ADMATRIX / MARKETING WORKSPACE</span><h1>投放工作台</h1><p>周报、素材与预算，在这里核对。</p></div><button className="button primary" onClick={() => onNavigate('sources')}><Database size={15} />导入与核对</button></header>
    <div className="home-hero"><div className="hero-copy"><span><Sparkles size={14} />全域营销证据与智能决策</span><h2>看清这次投放，<br />安排下一步预算。</h2><p>从一份周报开始，沿着来源核对数字，<br />把素材复盘和预算讨论接起来。</p><button onClick={() => onNavigate('ledger')}>打开投放复盘 <ArrowRight size={16} /></button></div><div className="hero-visual"><img src="/art/marketing-workspace.png" alt="团队共同查看营销资料的工作场景构想" /><div className="hero-source"><FileText size={17}/><span><strong>当前工作底稿</strong><small>{scopeLabel(summary)} · {summary.rows} 条记录</small></span><Check size={16}/></div><span className="hero-caption">协作场景构想</span></div></div>
    {summary.source === 'demo' && <div className="home-demo-invite"><span><strong>先用一份周报走完整流程</strong><small>载入独立合成样本，即可体验周期核查、图谱、问数与预算比较。</small></span><button className="button" onClick={onDemo}>载入周报示例 <ArrowRight size={14}/></button></div>}
    {summary.source !== 'demo' && summary.rows > 0 && <section className="home-weekly" aria-labelledby="home-weekly-title">
      <span className="home-weekly-icon">{missingRows > 0 ? <CircleAlert size={22}/> : <FileText size={22}/>}</span>
      <div>
        <h2 id="home-weekly-title">{missingRows > 0 ? '本期先核对未披露的成交' : '本期投放从这里开始核对'}</h2>
        <p>{missingRows > 0
          ? `${missingRows} 条记录待核${missingChannels.length ? `，涉及 ${missingChannels.length} 个工具或渠道` : ''}。对照原表后再比较下一轮预算。`
          : '核对花费与来源，再用同一总额比较下一轮预算。'}</p>
      </div>
      <div className="home-weekly-actions">
        <button className="button primary" onClick={() => onAsk(missingRows > 0 ? '哪些渠道缺失成交金额？' : '各渠道的花费是多少？')}>{missingRows > 0 ? '查哪些渠道缺成交' : '查各渠道花费'} <ArrowRight size={15}/></button>
        <button className="button" onClick={() => onNavigate('ledger')}>打开投放明细</button>
      </div>
    </section>}
    <div className="home-kpis" aria-label="当前范围指标">
      <button onClick={() => onNavigate('ledger')}><span>投放消耗</span><strong>{money(total, summary)}</strong><small>{summary.channels.length} 个{snapshot(summary) ? '投放工具' : '渠道'} · {summary.rows} 条记录 <ArrowUpRight size={13}/></small></button>
      <button onClick={() => onNavigate('ledger')}><span>{snapshot(summary) ? '加热曝光' : '曝光量'}</span><strong>{count(summary.kpis.impressions, summary)}</strong><small>按当前范围汇总 <ArrowUpRight size={13}/></small></button>
      <button onClick={() => onNavigate('ledger')}><span>{snapshot(summary) ? '带搜成交金额' : '归因成交金额'}</span><strong>{money(summary.kpis.revenue, summary)}</strong><small>{coverage && !coverage.complete ? `${coverage.knownRows}/${coverage.totalRows} 条披露 · 总额保持未知` : '源表归因口径'} <ArrowUpRight size={13}/></small></button>
      <button onClick={() => onNavigate('sources')}><span>数据与来源</span><strong className="kpi-source">{snapshot(summary) ? '周报快照' : /demo/i.test(summary.source) ? '合成演示' : '文件导入'}</strong><small>{sourceLabel(summary)} <ArrowUpRight size={13}/></small></button>
    </div>
    <div className="home-actions" aria-label="工作流程">{tasks.map(({title, detail, icon: Icon, action}) => <button key={title} onClick={action}><span className="action-icon"><Icon size={20}/></span><span><strong>{title}</strong><em>{detail}</em></span><ArrowRight size={15}/></button>)}</div>
    <section className="home-graph-card"><div className="home-graph-copy"><span className="eyebrow">CONNECTED EVIDENCE</span><h2>数字之间，有据可查。</h2><p>周报、工具、商品与指标在同一张关系图里。点进节点，查看数字来自哪一行。</p><div><span><strong>{graph?.nodes.length ?? '—'}</strong>资料节点</span><span><strong>{graph?.edges.length ?? '—'}</strong>结构关系</span></div><button className="button" onClick={()=>onNavigate('map')}>探索动态图谱 <ArrowRight size={14}/></button><small>当前快照的关系动效，随底稿与筛选更新。</small></div><button className="home-graph-visual" onClick={()=>onNavigate('map')} aria-label="打开完整动态关系图谱"><LiveGraphPreview graph={graph}/></button></section>
    <div className="home-bottom"><section className="home-panel"><header><div><span className="eyebrow">CURRENT SCOPE</span><h2>本期投放分布</h2></div><button className="text-button" onClick={() => onNavigate('ledger')}>查看明细 <ArrowRight size={14}/></button></header><div className="home-channel-table"><div className="home-table-head"><span>工具 / 渠道</span><span>消耗与占比</span><span>成交披露</span></div>{summary.channels.map(c => <button key={c.channel} onClick={() => onNavigate('ledger')}><span><i/>{c.channel}</span><span><strong>{money(c.spend, summary)}</strong><i className="home-bar"><b style={{width:`${total > 0 ? Math.max(0, Math.min(100, c.spend / total * 100)) : 0}%`}}/></i></span><span>{c.revenue == null ? <em>待补数据</em> : money(c.revenue, summary)}</span></button>)}</div><p className="home-caption">缺失成交保留未知；预算比较沿用同一份底稿。</p></section>
      <aside className="home-panel home-next"><header><div><span className="eyebrow">NEXT STEP</span><h2>从这里继续</h2></div></header><button onClick={() => onAsk(snapshot(summary) ? '哪些渠道缺失成交金额？' : '各渠道的花费是多少？')}><MessageSquareText size={18}/><span><strong>先查一个具体问题</strong><small>查花费、指标与缺失数据</small></span><ArrowRight size={14}/></button><button onClick={() => onNavigate('map')}><Network size={18}/><span><strong>沿关系找到数字出处</strong><small>周期、工具、指标与源表行</small></span><ArrowRight size={14}/></button><button onClick={() => onNavigate('lab')}><ShieldCheck size={18}/><span><strong>查看模型与策略验证</strong><small>独立合成实验与运行记录</small></span><ArrowRight size={14}/></button><div className="home-status"><i/><span>{connections?.llm.configured ? '模型服务已配置' : '本地规则可用'}<small>{connections?.feishu?.state === 'read_verified' ? '飞书 API 读取已核验' : '业务 API：待授权'} · {number(summary.rows)} 条当前记录</small></span></div></aside></div>
  </section>
}
