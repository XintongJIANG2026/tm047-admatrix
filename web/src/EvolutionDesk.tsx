import { useState } from 'react'
import { ArrowRight, CheckCircle2, RotateCcw, XCircle } from 'lucide-react'

type Interval = {mean:number;low:number;high:number;n:number}
type Generation = {generation:number;version:string;checkpoint:string;trainingTransitions:number;diagnostics:{acquisition:string;meanAbsolutePredictionError?:number};decision:{accepted:boolean;versusIncumbent:Interval;constraintViolations:number}}
export type Evolution = {date:string;selectedVersion:string;selectedCheckpoint:string;primaryEpisodes:number;trainingTransitions:number;history:Generation[];
  primaryPolicies:{policy:string;utility:Interval;violations:number}[];primaryComparisons:Record<string,Interval>;
  stress:{scenario:string;deltaVersusGreedy:Interval;constraintViolations:number}[];
  ablations:{updateEffectAtSameHorizon:Interval;planningEffectAtSameModel:Interval;totalEffect:Interval}|null}
const names:Record<string,string>={development_selected_static:'开发集选出的静态分配',learned_immediate_greedy:'学得模型的即时贪心',accepted_evolving_policy:'通过验证的学习策略',known_model_MPC_reference:'已知模型的 MPC 参考'}
const stressNames:Record<string,string>={fast_context_switch:'需求场景更快切换',slower_carryover:'记忆效应更快衰减',shifted_channel_response:'渠道响应发生变化'}
const f=(n:number)=>n.toFixed(2)

export default function EvolutionDesk({result:r,mode}:{result:Evolution;mode:'policy'|'harness'}) {
  const [selected,setSelected]=useState(r.history.reduce((current,g,i)=>g.decision.accepted?i:current,0))
  const generation=r.history[selected]
  const learned=r.primaryPolicies.find(p=>p.policy==='accepted_evolving_policy')!
  const base=r.primaryPolicies.find(p=>p.policy==='development_selected_static')!
  const gain=(learned.utility.mean/base.utility.mean-1)*100
  return mode==='policy'?<>
    <span className="lab-eyebrow">跨期状态仿真 v2 · 模型驱动强化学习</span>
    <h2>投放的影响留到下一期，策略才需要往前看</h2>
    <p>模拟器保留三种渠道状态的积累与衰减。系统从投放轨迹训练三个响应与状态转移模型，再在预算可行域内比较后续分配。每次只执行第一步，看到新状态后重新规划。模型集成分歧用作不确定性惩罚，不被当作校准的概率保证。</p>
    <div className="lab-result-pair"><div><strong>+{f(gain)}%</strong><span>相对静态分配的仿真效用</span></div><div><strong>{r.primaryEpisodes} 轮</strong><span>未参与候选选择的留出场景</span></div><div><strong>0 次</strong><span>总额、上下限或调仓越界</span></div></div>
    <div className="evolution-flow">{['采集状态与反馈','学习响应和延迟','约束内滚动规划','新状态再次决策'].map((name,i)=><div key={name}><span>{String(i+1).padStart(2,'0')}</span><strong>{name}</strong>{i<3&&<ArrowRight size={16}/>}</div>)}</div>
    <div className="evolution-results"><div className="evolution-axis"><span>效用（任意仿真单位）</span><div>{[40,50,60,70].map(v=><span key={v} style={{left:`${(v-40)/30*100}%`}}>{v}</span>)}</div></div>{r.primaryPolicies.map(p=><div className="evolution-result-row" key={p.policy}><span>{names[p.policy]}</span><div className="evolution-whisker" role="img" aria-label={`${names[p.policy]}平均效用${f(p.utility.mean)}，区间${f(p.utility.low)}至${f(p.utility.high)}`}><i style={{left:`${(p.utility.low-40)/30*100}%`,width:`${(p.utility.high-p.utility.low)/30*100}%`}}/><b style={{left:`${(p.utility.mean-40)/30*100}%`}}/></div><strong>{f(p.utility.mean)}</strong></div>)}</div>
    <p>对静态参考的配对效用差为 {f(r.primaryComparisons.development_selected_static.mean)}，近似 95% 区间 [{f(r.primaryComparisons.development_selected_static.low)}, {f(r.primaryComparisons.development_selected_static.high)}]。与已知真实动态的有限搜索 MPC 参考的差异区间包含 0；这不证明等价或达到理论最优。</p>
    <h3>再看环境改变时的表现</h3><div className="lab-table"><table><caption>三个独立压力场景，每个 60 轮；比较对象为即时贪心策略</caption><thead><tr><th>场景</th><th>配对效用差</th><th>近似 95% 区间</th><th>越界</th></tr></thead><tbody>{r.stress.map(s=><tr key={s.scenario}><td>{stressNames[s.scenario]}</td><td>+{f(s.deltaVersusGreedy.mean)}</td><td>{f(s.deltaVersusGreedy.low)}–{f(s.deltaVersusGreedy.high)}</td><td>{s.constraintViolations}</td></tr>)}</tbody></table></div>
    <details className="evolution-disclosure"><summary>这轮结果能说明什么</summary><p>这些结果属于单独设计的延迟响应模拟器；没有公司真实投放收益、业界领先或数学最优保证。v1 的历史影响项是固定总额的常数，旧结果留档，不能直接与 v2 数字相减。仿真仍采用人工设计的状态、特征和规划器。</p></details>
  </>:<>
    <span className="lab-eyebrow">反馈驱动的模型与策略迭代 · 三代运行记录</span><h2>新反馈改变模型，验证决定保留哪个版本</h2>
    <p>第一代从随机探索轨迹开始。后续轮次自动回放开发场景，找到预测误差与模型分歧较大的状态，补采沙箱反馈，再重训模型、生成规划策略。候选通过独立新场景的比较后，才更新沙箱版本指针；业务预算保持原状。</p>
    <div className="evolution-generations" aria-label="选择查看迭代记录">{r.history.map((g,i)=><button key={g.generation} aria-pressed={selected===i} onClick={()=>setSelected(i)}><span>第 {g.generation} 代</span><strong>{g.decision.accepted?'采用到沙箱':'保留上一版本'}</strong><small>训练样本 {g.trainingTransitions.toLocaleString()}</small>{g.decision.accepted?<CheckCircle2 size={18}/>:<XCircle size={18}/>}</button>)}</div>
    <div className="lab-gate"><RotateCcw size={23}/><div><h3>第 {generation.generation} 代：{generation.decision.accepted?'通过本代验证':'未通过，不替换当前策略'}</h3><p>相对当时当前版本的效用差 {f(generation.decision.versusIncumbent.mean)}，保守区间 [{f(generation.decision.versusIncumbent.low)}, {f(generation.decision.versusIncumbent.high)}]。使用较保守的阈值处理最多六项升级比较。</p></div></div>
    <dl className="lab-ledger"><dt>候选</dt><dd>{generation.version}</dd><dt>反馈来源</dt><dd>{generation.diagnostics.acquisition==='initial_random_logging'?'随机探索轨迹':'开发场景预测误差与模型分歧驱动的补采'}</dd><dt>检查点</dt><dd>{generation.checkpoint}</dd><dt>当前采用</dt><dd>{r.selectedVersion}</dd><dt>版本范围</dt><dd>仅独立沙箱；内容寻址检查点、原子版本指针与可验证回滚。</dd></dl>
    {r.ablations&&<><h3>收益有多少来自重训，又有多少来自更深规划</h3><p>额外 100 轮探索性消融使用另一个场景集合，不参与候选选择。保持六步规划时，更新数据和模型的效用差为 +{f(r.ablations.updateEffectAtSameHorizon.mean)}，近似区间 [{f(r.ablations.updateEffectAtSameHorizon.low)}, {f(r.ablations.updateEffectAtSameHorizon.high)}]；保持初始模型、把规划从四步加到六步，差为 +{f(r.ablations.planningEffectAtSameModel.mean)}。本轮主要收益来自更深规划，重训也有较小的正向贡献。这些是未作多重比较校正的诊断区间。</p></>}
    <p className="lab-note">这实现了策略和世界模型的反馈自迭代。算法代码与特征仍由人设计，没有自主修改源代码或大模型权重，也没有证明通用递归自我提升。失败状态的重置补采仅在模拟器可用，真实广告账户不具备此能力。</p>
  </>
}
