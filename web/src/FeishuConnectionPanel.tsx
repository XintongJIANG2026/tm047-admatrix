import { useEffect, useRef, useState } from 'react'
import { Check, Database, KeyRound, Loader2, RefreshCw } from 'lucide-react'
import type { Summary } from './models'
import { api, jsonPost, money, timeLabel } from './models'
import './feishu-connection.css'

type Settings={title:string;url:string;year:number;onlyPeriod:string;documentId:string;blockId:string;spreadsheetToken:string;sheetId:string;range:string;tokenKind:'tenant'|'user'}
export type FeishuStatus={configured:boolean;tokenConfigured:boolean;state:string;settings:Settings|null;lastRead:{readAt:string;verified:boolean;requestCount:number}|null}
type Preview={runId:string;fetchedAt:string;canActivate:boolean;summary:Summary|null;blocker:string|null;range:string;rowCount:number;sourceRevision:string|null;complete:boolean;consistencyVerified:boolean;warningCodes:string[]}

export default function FeishuConnectionPanel({catalog,onActivated}:{catalog:Summary;onActivated:(summary:Summary)=>void}) {
  const [status,setStatus]=useState<FeishuStatus|null>(null)
  const [settings,setSettings]=useState<Settings>({title:catalog.provenance?.title||'营销投放周报',url:catalog.provenance?.url||'',year:new Date().getFullYear(),onlyPeriod:'',documentId:'',blockId:'',spreadsheetToken:'',sheetId:'',range:'',tokenKind:'tenant'})
  const [token,setToken]=useState(''),[busy,setBusy]=useState(''),[error,setError]=useState(''),[notice,setNotice]=useState(''),[dirty,setDirty]=useState(false)
  const [preview,setPreview]=useState<Preview|null>(null),[confirmed,setConfirmed]=useState(false)
  const request=useRef(0)
  useEffect(()=>{let stale=false;api<FeishuStatus>('/api/feishu/connection').then(value=>{if(!stale){setStatus(value);if(value.settings)setSettings(value.settings)}}).catch(e=>{if(!stale)setError(e.message)});return()=>{stale=true;request.current+=1}},[])
  useEffect(()=>{request.current+=1;setPreview(null);setConfirmed(false);setBusy('')},[catalog.datasetId])
  function change(key:keyof Settings,value:string){setDirty(true);setSettings(s=>({...s,[key]:key==='year'?Number(value):value}));setPreview(null);setConfirmed(false)}
  async function run(kind:'configure'|'read'|'activate'){
    if(busy)return
    const id=++request.current;setBusy(kind);setError('');setNotice('')
    try{
      if(kind==='configure'){
        const next=await api<FeishuStatus>('/api/feishu/connection',jsonPost({settings,accessToken:token}))
        if(id!==request.current)return
        setStatus(next);setDirty(false);setToken('');setPreview(null);setConfirmed(false);setNotice('读取配置已保存到本机私有目录。可以读取并预览源表。')
      }else if(kind==='read'){
        setPreview(null);setConfirmed(false)
        const next=await api<Preview>('/api/feishu/read',jsonPost({datasetId:catalog.datasetId}))
        if(id!==request.current)return
        setPreview(next);setStatus(await api<FeishuStatus>('/api/feishu/connection'))
      }else if(preview&&confirmed){
        const next=await api<Summary>('/api/feishu/activate',jsonPost({datasetId:catalog.datasetId,runId:preview.runId,confirmed:true}))
        if(id!==request.current)return
        setPreview(null);setConfirmed(false);onActivated(next)
      }
    }catch(e){if(id===request.current){setError(e instanceof Error?e.message:'飞书操作未完成。');if(kind==='read'){try{const next=await api<FeishuStatus>('/api/feishu/connection');if(id===request.current)setStatus(next)}catch{/* Keep the original controlled error. */}}}}
    finally{if(id===request.current)setBusy('')}
  }
  return <section className="feishu-connection-panel" aria-labelledby="feishu-connection-heading">
    <header><div><span className="eyebrow">FEISHU / READ-ONLY CONNECTION</span><h2 id="feishu-connection-heading"><Database size={18}/>从飞书读取周报</h2><p>先预览来源和完整周期，核对后再更新工作底稿。</p></div><span className="status-badge">{status?.state==='read_verified'?'最近读取已核验':status?.configured?'读取凭据已配置':'等待读取授权'}</span></header>
    <div className="feishu-read-actions"><button className="button primary" disabled={!status?.configured||!!busy||dirty} onClick={()=>void run('read')}>{busy==='read'?<Loader2 size={15} className="spin"/>:<RefreshCw size={15}/>}读取源表并预览</button><span>{dirty?'配置有修改，请先保存再读取。':status?.lastRead?`最近读取：${timeLabel(status.lastRead.readAt)}`:'使用已获准的飞书应用或用户读取身份；与火山模型 Key 分开配置。'}</span></div>
    <details className="feishu-settings"><summary><KeyRound size={14}/>配置飞书只读连接</summary><form onSubmit={e=>{e.preventDefault();void run('configure')}}>
      <div className="feishu-settings-grid"><label>来源名称<input value={settings.title} maxLength={300} onChange={e=>change('title',e.target.value)} required/></label><label>原表链接<input type="url" value={settings.url} onChange={e=>change('url',e.target.value)} placeholder="https://企业域名.feishu.cn/..." required/></label><label>电子表格标识<input value={settings.spreadsheetToken} onChange={e=>change('spreadsheetToken',e.target.value)} placeholder="由获准的源表提供" required/></label><label>工作表标识<input value={settings.sheetId} onChange={e=>change('sheetId',e.target.value)} required/></label><label>读取范围<input value={settings.range} onChange={e=>change('range',e.target.value)} placeholder="完整表头及记录，例如 A7:S64" required/></label><label>核对周期<input value={settings.onlyPeriod} onChange={e=>change('onlyPeriod',e.target.value)} placeholder="按源表原文填写，例如 11.9-11.15" required/></label><label>报表年份<input type="number" min={2000} max={2100} value={settings.year} onChange={e=>change('year',e.target.value)} required/></label><label>读取身份<select value={settings.tokenKind} onChange={e=>change('tokenKind',e.target.value)}><option value="tenant">应用授权 Token</option><option value="user">用户授权 Token</option></select></label></div>
      <details className="feishu-embedded-settings"><summary>数据嵌在普通云文档中</summary><div className="feishu-settings-grid"><label>父文档标识<input value={settings.documentId} onChange={e=>change('documentId',e.target.value)}/></label><label>对应文档块标识<input value={settings.blockId} onChange={e=>change('blockId',e.target.value)}/></label></div><p>嵌入表需要这两个标识一起填写；独立电子表格同时留空。</p></details>
      <label className="feishu-token-field">已获准的读取 Token<input type="password" autoComplete="off" spellCheck={false} value={token} onChange={e=>{setToken(e.target.value);setDirty(true)}} placeholder={status?.tokenConfigured?'留空保留已有凭据':'只在这台电脑输入，不要贴到聊天里'}/></label><p className="feishu-private-note">凭据保存在项目外的本机私有目录，不返回到页面，也不进入交付包。请由 IT 提供明确源表的只读授权和范围。</p><button className="button" disabled={!!busy}>{busy==='configure'?<Loader2 size={14} className="spin"/>:<Check size={14}/>}保存读取配置</button>
    </form></details>
    {error&&<p className="error-banner" role="alert">{error}</p>}{notice&&<p className="small-notice" role="status">{notice}</p>}
    {preview&&<section className="feishu-read-preview"><header><div><span className="eyebrow">SOURCE PREVIEW</span><h3>本次读取预览</h3></div><span>{timeLabel(preview.fetchedAt)}</span></header><dl><div><dt>范围</dt><dd>{preview.range}</dd></div><div><dt>源表版本</dt><dd>{preview.sourceRevision??'未确认'}</dd></div><div><dt>读取行数</dt><dd>{preview.rowCount} 行，含表头</dd></div><div><dt>完整性与版本</dt><dd>{preview.complete&&preview.consistencyVerified?'已核验':'需重新核对'}</dd></div></dl>{preview.summary&&<><h3>{preview.summary.provenance?.title}</h3><p>{preview.summary.dateRange.join(' 至 ')} · {preview.summary.rows} 条源记录</p><div className="feishu-preview-table"><table className="data-table"><thead><tr><th>投放工具</th><th>广告花费</th><th>带搜成交</th></tr></thead><tbody>{preview.summary.channels.map(c=><tr key={c.channel}><td>{c.channel}</td><td>{money(c.spend,preview.summary)}</td><td>{money(c.revenue,preview.summary)}</td></tr>)}</tbody></table></div><label className="feishu-confirm"><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)}/>我已与源表核对完整周期、金额单位及披露情况。</label><button className="button primary" disabled={!confirmed||!!busy} onClick={()=>void run('activate')}>{busy==='activate'?<Loader2 className="spin" size={14}/>:<Check size={14}/>}启用这份工作底稿</button></>}{preview.blocker&&<p className="error-banner">{preview.blocker}</p>}</section>}
  </section>
}
