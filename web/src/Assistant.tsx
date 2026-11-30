import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, Sparkles, X } from 'lucide-react'
import QuestionDesk from './QuestionDesk'
import type { ConnectionData, Filters, Summary } from './models'
import { scopeLabel } from './models'

export default function Assistant({summary, filters, connections, notify, seed, onExpand}: {summary: Summary; filters: Filters; connections: ConnectionData | null; notify: (m:string)=>void; seed: {text:string;key:number}|null; onExpand:()=>void}) {
  const [open,setOpen]=useState(false), [mounted,setMounted]=useState(false)
  const button=useRef<HTMLButtonElement>(null), panel=useRef<HTMLElement>(null)
  useEffect(()=>{if(seed){setMounted(true);setOpen(true)}},[seed?.key])
  useEffect(()=>{if(!open)return;const escape=(e:KeyboardEvent)=>{if(e.key==='Escape'){setOpen(false);button.current?.focus()}};document.addEventListener('keydown',escape);return()=>document.removeEventListener('keydown',escape)},[open])
  return <><button ref={button} className={`assistant-fab ${open?'is-open':''}`} aria-label={open?'关闭星衡助手':'打开星衡助手'} aria-expanded={open} aria-controls="admatrix-assistant" onClick={()=>{setMounted(true);setOpen(v=>!v)}}><Sparkles size={20}/><span>星衡助手</span><i/></button>{mounted&&<aside id="admatrix-assistant" ref={panel} className="assistant-panel" role="dialog" aria-label="星衡助手" hidden={!open}><header><span className="assistant-emblem"><Sparkles size={21}/></span><div><strong>星衡助手</strong><small>{scopeLabel(summary)} · 当前筛选范围</small></div><button className="icon-button" aria-label="打开完整问数工作区" onClick={()=>{onExpand();setOpen(false)}}><ArrowUpRight size={17}/></button><button className="icon-button" aria-label="收起助手" onClick={()=>{setOpen(false);button.current?.focus()}}><X size={18}/></button></header><div className="assistant-scroll"><QuestionDesk summary={summary} filters={filters} connections={connections} seed={seed} notify={notify}/></div></aside>}</>
}
