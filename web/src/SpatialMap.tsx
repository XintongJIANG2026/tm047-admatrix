import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, ArrowUpRight, Check, ChevronRight, CircleDot, FileText, Focus, Link2, List, Maximize2, Minus, Move, Pause, Play, Plus, Search, X } from 'lucide-react'
import type { KnowledgeEdge, KnowledgeGraph, KnowledgeNode, Summary } from './models'
import { formatCell, labels, measurementNote } from './models'
import './neural-v3.css'

const typeLabels: Record<string, string> = { source_document: '来源文档', data_source: '数据来源', report_table: '源报表', period: '原始周期', product: '商品', platform: '平台', tool: '投放工具', channel: '渠道', metric: '报表指标', missing_metric: '缺失指标', missing_dimension: '缺失维度', document_index: '人工文档索引', business_need: '人工需求索引' }
const groupOf = (n: KnowledgeNode) => ['source_document', 'data_source', 'report_table'].includes(n.type) ? 'source' : ['document_index', 'business_need'].includes(n.type) ? 'index' : n.type.startsWith('missing') ? 'missing' : n.type === 'metric' ? 'metric' : 'dimension'
const short = (s: string, n = 17) => s.length > n ? s.slice(0, n) + '…' : s
const safeUrl = (url: unknown) => typeof url === 'string' && /^https?:\/\//.test(url) ? url : undefined
const conciseLabel = (n: KnowledgeNode) => n.type === 'source_document' ? n.label.split(' · ')[0] : n.type === 'period' ? n.label.replaceAll('2026-', '').replaceAll('-', '.') : n.label.replace('（源报表口径）', '').replace('源表商品', '商品').replace('展示金额重算', '重算')
type Position = { x: number; y: number; radius: number }
const GRAPH_W = 1180, GRAPH_H = 700

// Position is a visual arrangement only. Every visible node and every curve comes from the API.
function arrange(nodes: KnowledgeNode[], edges: KnowledgeEdge[], category: string) {
  const positions = new Map<string, Position>(), goals = new Map<string, Position>()
  const groups = new Map<string, KnowledgeNode[]>()
  for (const n of nodes) { const key = n.type === 'tool' || n.type === 'channel' ? 'tool' : groupOf(n); groups.set(key, [...(groups.get(key) || []), n]) }
  const primary = nodes.filter(n => !['metric', 'missing', 'index'].includes(groupOf(n)))
  const filteredCategory = category !== 'all'
  const featured = nodes.filter(n => groupOf(n) === category), context = nodes.filter(n => groupOf(n) !== category)
  for (const n of nodes) {
    const group = n.type === 'tool' || n.type === 'channel' ? 'tool' : groupOf(n), family = groups.get(group) || [], i = family.indexOf(n)
    let x = 570, y = 340, radius = 20
    if (filteredCategory) {
      const isContext = featured.length > 0 && groupOf(n) !== category, family = featured.length ? isContext ? context : featured : nodes, index = family.indexOf(n), angle = -Math.PI / 2 + index * Math.PI * 2 / Math.max(family.length, 1), ring = family.length > 12 && index % 2 ? .64 : 1
      if (isContext && ['report_table', 'data_source'].includes(n.type)) { x = 570; y = 340; radius = 38 }
      else if (isContext) { const siblings = context.filter(v => !['report_table', 'data_source'].includes(v.type)), j = siblings.indexOf(n), a = -Math.PI / 2 + j * Math.PI * 2 / Math.max(siblings.length, 1); x = 570 + Math.cos(a) * 155; y = 340 + Math.sin(a) * 110; radius = 24 }
      else { x = 570 + Math.cos(angle) * 365 * ring; y = 355 + Math.sin(angle) * 245 * ring; radius = group === 'metric' || group === 'missing' || group === 'index' ? 20 : 30 }
    } else if (n.type === 'report_table' || n.type === 'data_source') { x = 525; y = 302; radius = 46 }
    else if (n.type === 'source_document') { x = 255 + i * 60; y = 185; radius = 32 }
    else if (n.type === 'product') { x = 385 + i * 55; y = 340; radius = 33 }
    else if (n.type === 'period') { x = 478 + i * 55; y = 120; radius = 24 }
    else if (n.type === 'platform') { const ps = primary.filter(v => v.type === 'platform'); const j = ps.indexOf(n); x = 795 + j * 105; y = 142 + j * 87; radius = 27 }
    else if (group === 'tool') { const angle = -.75 + i * 1.12; x = 817 + Math.cos(angle) * 130; y = 380 + Math.sin(angle) * 133; radius = 29 }
    else if (group === 'metric') { const angle = 2.75 - i * 2.25 / Math.max(family.length - 1, 1); x = 530 + Math.cos(angle) * 300; y = 355 + Math.sin(angle) * 218; radius = 13 }
    else if (group === 'missing') { const angle = -2.5 + i * 1.25 / Math.max(family.length - 1, 1); x = 282 + Math.cos(angle) * 175; y = 464 - Math.sin(angle) * 140; radius = 10 }
    else if (group === 'index') { const angle = -Math.PI / 2 + i * Math.PI * 2 / Math.max(family.length, 1); x = 970 + Math.cos(angle) * 140; y = 540 + Math.sin(angle) * 110; radius = 12 }
    const goal = { x, y, radius }; goals.set(n.id, goal); positions.set(n.id, { ...goal })
  }
  // A restrained relaxation keeps clusters organic without allowing labels to collide.
  for (let step = 0; step < 180; step++) {
    const forces = new Map(nodes.map(n => [n.id, { x: 0, y: 0 }]))
    for (let i = 0; i < nodes.length; i++) for (let j = i + 1; j < nodes.length; j++) {
      const a = positions.get(nodes[i].id)!, b = positions.get(nodes[j].id)!, dx = a.x - b.x, dy = a.y - b.y, distance = Math.max(1, Math.hypot(dx, dy)), minimum = Math.max(a.radius + b.radius + 48, 81)
      if (distance < minimum) { const push = (minimum - distance) * .14; forces.get(nodes[i].id)!.x += dx / distance * push; forces.get(nodes[i].id)!.y += dy / distance * push; forces.get(nodes[j].id)!.x -= dx / distance * push; forces.get(nodes[j].id)!.y -= dy / distance * push }
    }
    for (const n of nodes) { const p = positions.get(n.id)!, goal = goals.get(n.id)!, force = forces.get(n.id)!; p.x = Math.max(85, Math.min(GRAPH_W - 100, p.x + force.x + (goal.x - p.x) * .035)); p.y = Math.max(85, Math.min(GRAPH_H - 75, p.y + force.y + (goal.y - p.y) * .035)) }
  }
  // Edges are not used to invent adjacency: the API edge set is retained exactly.
  void edges
  return positions
}
function curve(a: Position, b: Position, index: number, fiber = 0) {
  const dx = b.x - a.x, dy = b.y - a.y, length = Math.max(1, Math.hypot(dx, dy)), bend = Math.min(85, length * .16) * (index % 2 ? 1 : -1) + fiber
  const sx = a.x + dx / length * (a.radius + 5), sy = a.y + dy / length * (a.radius + 5), ex = b.x - dx / length * (b.radius + 5), ey = b.y - dy / length * (b.radius + 5)
  return `M ${sx} ${sy} C ${sx + dx * .32 - dy / length * bend} ${sy + dy * .32 + dx / length * bend}, ${ex - dx * .32 - dy / length * bend} ${ey - dy * .32 + dx / length * bend}, ${ex} ${ey}`
}
// Stable visual phasing decorates an existing edge. It does not create or weight a relationship.
function edgePhase(id: string) { let hash = 0; for (const character of id) hash = (hash * 31 + character.charCodeAt(0)) >>> 0; return hash }

export function LiveGraphPreview({graph}:{graph:KnowledgeGraph|null}) {
  if (!graph) return <div className="home-network-loading">正在读取当前数据关系</div>
  const nodes=graph.nodes.filter(n=>groupOf(n)!=='index'), positions=arrange(nodes,graph.edges,'all')
  return <svg className="home-live-network" viewBox="90 30 1080 640" role="img" aria-label="当前底稿的动态关系预览"><g>{graph.edges.filter(e=>positions.has(e.source)&&positions.has(e.target)).map(e=>{const phase=edgePhase(e.id),path=curve(positions.get(e.source)!,positions.get(e.target)!,phase);return <g key={e.id}><path d={path} className="preview-thread"/><circle r="2.4" className="preview-signal"><animateMotion dur={`${7+phase%50/10}s`} begin={`${-(phase%100)/10}s`} repeatCount="indefinite" path={path}/></circle></g>})}{nodes.map(n=>{const p=positions.get(n.id)!;return <g key={n.id} transform={`translate(${p.x} ${p.y})`} className={`preview-node ${groupOf(n)}`}><circle r={p.radius+9} className="preview-aura"/><circle r={p.radius} className="preview-pearl"/><circle r={Math.max(2,p.radius*.13)} className="preview-core"/><text textAnchor="middle" y={p.radius+23}>{short(conciseLabel(n),14)}</text></g>})}</g></svg>
}

export default function SpatialMap({ graph, summary, error, onRetry, onAsk, onLedger, onBudget, onSources }: { graph: KnowledgeGraph | null; summary: Summary; error: string; onRetry: () => void; onAsk: (q: string) => void; onLedger: () => void; onBudget: () => void; onSources: () => void }) {
  const [selected, setSelected] = useState(''), [hovered, setHovered] = useState(''), [focused, setFocused] = useState(''), [search, setSearch] = useState(''), [kind, setKind] = useState('all'), [expanded, setExpanded] = useState(false), [focus, setFocus] = useState(false), [paused, setPaused] = useState(false), [listOpen, setListOpen] = useState(false), [inspectorOpen, setInspectorOpen] = useState(false)
  const [transform, setTransform] = useState({ x: 0, y: 0, scale: 1 }), [mobile, setMobile] = useState(() => window.matchMedia('(max-width:760px)').matches), [reduced, setReduced] = useState(() => window.matchMedia('(prefers-reduced-motion:reduce)').matches)
  const canvas = useRef<SVGSVGElement>(null), previewCanvas = useRef<SVGSVGElement>(null), inspector = useRef<HTMLElement>(null), drag = useRef<{ id: number; x: number; y: number; tx: number; ty: number } | null>(null)
  useEffect(() => { const media = window.matchMedia('(max-width:760px)'), motion = window.matchMedia('(prefers-reduced-motion:reduce)'); const changed = () => setMobile(media.matches), reduce = () => setReduced(motion.matches); media.addEventListener('change', changed); motion.addEventListener('change', reduce); return () => { media.removeEventListener('change', changed); motion.removeEventListener('change', reduce) } }, [])
  useEffect(() => { for (const svg of [canvas.current, previewCanvas.current]) { if (paused || reduced) svg?.pauseAnimations(); else svg?.unpauseAnimations() } }, [paused, reduced, graph, kind, expanded, mobile])
  useEffect(() => {
    if (!mobile || !inspectorOpen) return
    const old = document.activeElement as HTMLElement | null, overflow = document.body.style.overflow
    const elements = () => [...(inspector.current?.querySelectorAll<HTMLElement>('button:not(:disabled),a[href],summary,[tabindex="0"]') || [])]
    elements()[0]?.focus(); document.body.style.overflow = 'hidden'
    const keyboard = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); setInspectorOpen(false) } if (e.key !== 'Tab') return; const list = elements(), first = list[0], last = list[list.length - 1]; if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last?.focus() } else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first?.focus() } }
    document.addEventListener('keydown', keyboard); return () => { document.removeEventListener('keydown', keyboard); document.body.style.overflow = overflow; old?.focus() }
  }, [mobile, inspectorOpen])
  useEffect(() => { if (graph && !graph.nodes.some(n => n.id === selected)) { setSelected(graph.nodes.find(n => n.type === 'source_document')?.id || graph.nodes[0]?.id || ''); setFocus(false); setTransform({ x: 0, y: 0, scale: 1 }) } }, [graph, selected])
  useEffect(() => { setHovered(''); setFocused('') }, [graph, mobile, kind])
  useEffect(() => { const close = (e: KeyboardEvent) => { if (e.key === 'Escape') { setInspectorOpen(false); setListOpen(false) } }; window.addEventListener('keydown', close); return () => window.removeEventListener('keydown', close) }, [])
  const allNodes = graph?.nodes || [], allEdges = graph?.edges || []
  const interaction = hovered || focused
  const interactionNeighbors = new Set(allEdges.filter(e => e.source === interaction || e.target === interaction).flatMap(e => [e.source, e.target])); if (interaction) interactionNeighbors.add(interaction)
  const neighbors = new Set(allEdges.filter(e => e.source === selected || e.target === selected).flatMap(e => [e.source, e.target])); neighbors.add(selected)
  const query = search.trim().toLowerCase(), searchMatches = new Set(allNodes.filter(n => `${n.label} ${n.summary || ''} ${typeLabels[n.type] || n.type}`.toLowerCase().includes(query)).map(n => n.id))
  const searchContext = new Set([...searchMatches, ...allEdges.filter(e => searchMatches.has(e.source) || searchMatches.has(e.target)).flatMap(e => [e.source, e.target])])
  const categoryMatches = new Set(allNodes.filter(n => groupOf(n) === kind).map(n => n.id))
  const categoryContext = new Set([...categoryMatches, ...allEdges.filter(e => categoryMatches.has(e.source) || categoryMatches.has(e.target)).flatMap(e => [e.source, e.target])])
  const nodes = allNodes.filter(n => (query ? searchContext.has(n.id) : focus ? true : kind === 'all' ? expanded || groupOf(n) !== 'index' : categoryContext.has(n.id)) && (!focus || neighbors.has(n.id)))
  const matching = new Set(nodes.filter(n => searchMatches.has(n.id)).map(n => n.id))
  const layout = useMemo(() => arrange(nodes, allEdges, query || focus ? 'focus' : kind), [nodes.map(n => n.id).join('|'), kind, query, focus])
  const node = allNodes.find(n => n.id === selected), hoverNode = allNodes.find(n => n.id === interaction), connectedEdges = allEdges.filter(e => e.source === selected || e.target === selected)
  const visibleEdges = allEdges.filter(e => layout.has(e.source) && layout.has(e.target))
  function select(n: KnowledgeNode) { setSelected(n.id); setInspectorOpen(true) }
  function reset() { setTransform({ x: 0, y: 0, scale: 1 }); setFocus(false); setKind('all'); setExpanded(false); setSearch(''); setHovered(''); setFocused(''); setInspectorOpen(false) }
  function zoom(delta: number) { setTransform(t => ({ ...t, scale: Math.min(2.2, Math.max(.55, t.scale + delta)) })) }
  const manualNode = node && groupOf(node) === 'index', sourceUrl = safeUrl(node?.evidence?.url || (!manualNode ? summary.provenance?.url : undefined)), manualPath = node?.path || node?.evidence?.localPath
  const renderNetwork = (preview = false) => <svg ref={preview ? previewCanvas : canvas} viewBox={`0 0 ${GRAPH_W} ${GRAPH_H}`} className={`neural-svg ${paused || reduced ? 'motion-paused' : ''} ${interaction ? 'interaction-active' : ''} ${preview ? 'network-preview-svg' : ''}`} aria-label={preview ? '当前数据关系网络预览' : '可拖动的当前数据证据网络；可用键盘节点列表选择节点'} onPointerDown={preview ? undefined : e => { if ((e.target as Element).closest('[data-node]')) return; e.currentTarget.setPointerCapture(e.pointerId); drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, tx: transform.x, ty: transform.y } }} onPointerMove={preview ? undefined : e => { const d = drag.current; if (!d || d.id !== e.pointerId || !canvas.current) return; const r = canvas.current.getBoundingClientRect(), factor = Math.max(GRAPH_W / r.width, GRAPH_H / r.height); setTransform(t => ({ ...t, x: d.tx + (e.clientX - d.x) * factor, y: d.ty + (e.clientY - d.y) * factor })) }} onPointerUp={preview ? undefined : e => { drag.current = null; if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId) }} onPointerCancel={() => { drag.current = null }}>
    <defs>
      <radialGradient id={preview ? 'pearl-mobile' : 'pearl'} cx="29%" cy="18%" r="92%"><stop offset="0" stopColor="#fcfeff" stopOpacity=".98" /><stop offset=".33" stopColor="#bcdadf" stopOpacity=".9" /><stop offset=".7" stopColor="#668792" stopOpacity=".8" /><stop offset="1" stopColor="#1b3545" stopOpacity=".98" /></radialGradient>
      <radialGradient id={preview ? 'core-mobile' : 'core'} cx="30%" cy="24%" r="85%"><stop offset="0" stopColor="#e7ffff" /><stop offset=".38" stopColor="#abd4d6" /><stop offset="1" stopColor="#366171" /></radialGradient>
      <filter id={preview ? 'signal-mobile' : 'signal'} x="-300%" y="-300%" width="700%" height="700%"><feGaussianBlur stdDeviation="2.5" /></filter>
      <linearGradient id={preview ? 'thread-mobile' : 'thread'} x1="0" y1="0" x2="1" y2="1"><stop stopColor="#688d9a" stopOpacity=".2" /><stop offset=".5" stopColor="#a6dce1" stopOpacity=".75" /><stop offset="1" stopColor="#5a91a5" stopOpacity=".3" /></linearGradient>
      <linearGradient id={preview ? 'fiber-mobile' : 'fiber'} x1="0" y1="0" x2="1" y2="1"><stop stopColor="#9abdc9" stopOpacity=".06" /><stop offset=".4" stopColor="#9dc7d2" stopOpacity=".56" /><stop offset=".78" stopColor="#b7d4cc" stopOpacity=".22" /><stop offset="1" stopColor="#6f98aa" stopOpacity=".08" /></linearGradient>
    </defs>
    <g transform={preview ? undefined : `translate(${GRAPH_W / 2 + transform.x} ${GRAPH_H / 2 + transform.y}) scale(${transform.scale}) translate(${-GRAPH_W / 2} ${-GRAPH_H / 2})`}>
      {visibleEdges.map(e => { const a = layout.get(e.source)!, b = layout.get(e.target)!, phase = edgePhase(e.id), active = e.source === selected || e.target === selected, hover = e.source === interaction || e.target === interaction, related = interaction ? hover || active : !inspectorOpen || active, path = curve(a, b, phase), leftFiber = curve(a, b, phase, -6), rightFiber = curve(a, b, phase, 6), missing = allNodes.some(n => (n.id === e.target || n.id === e.source) && groupOf(n) === 'missing'), duration = 8 + phase % 70 / 10; return <g key={e.id} data-edge={e.id} className={`neural-edge ${active ? 'active' : ''} ${hover ? 'interaction-edge' : ''} ${!related || query && !matching.has(e.source) && !matching.has(e.target) ? 'muted-edge' : ''} ${missing ? 'gap-edge' : ''}`}>
        <title>{e.label}；结构关系，非因果。</title>
        <path className="thread-envelope" d={path} stroke={`url(#${preview ? 'thread-mobile' : 'thread'})`} />
        {!missing && <><path className="thread-fiber fiber-left" d={leftFiber} stroke={`url(#${preview ? 'fiber-mobile' : 'fiber'})`} /><path className="thread-fiber fiber-right" d={rightFiber} stroke={`url(#${preview ? 'fiber-mobile' : 'fiber'})`} /></>}
        <path className="thread-core" d={path} stroke={`url(#${preview ? 'thread-mobile' : 'thread'})`} />
        {!reduced && !missing && <g className={`edge-signals ${related ? '' : 'signals-muted'}`} aria-hidden="true"><circle className="neural-particle-halo" r={active || hover ? 4.4 : 2.6} filter={`url(#${preview ? 'signal-mobile' : 'signal'})`}><animateMotion dur={`${duration}s`} begin={`${-(phase % 130) / 10}s`} repeatCount="indefinite" path={path} /></circle><circle className="neural-particle" r={active || hover ? 1.8 : 1.15}><animateMotion dur={`${duration}s`} begin={`${-(phase % 130) / 10}s`} repeatCount="indefinite" path={path} /></circle><circle className="neural-particle-secondary" r={active || hover ? 1.25 : .75}><animateMotion dur={`${duration * 1.46}s`} begin={`${-(phase % 170) / 10 - 3}s`} repeatCount="indefinite" path={rightFiber} /></circle></g>}
      </g> })}
      {nodes.map(n => { const p = layout.get(n.id)!, active = selected === n.id, interacted = interaction === n.id, interactionLinked = interactionNeighbors.has(n.id), small = ['metric', 'missing', 'index'].includes(groupOf(n)), compact = small && kind === 'all' && !query && !focus, linked = interaction ? interactionLinked || active : !inspectorOpen || neighbors.has(n.id), related = allEdges.filter(e => e.source === n.id || e.target === n.id).length; const displayLabel = conciseLabel(n); return <g key={n.id} data-node={n.id} transform={`translate(${p.x} ${p.y})`} role={preview ? undefined : 'button'} tabIndex={preview ? undefined : 0} aria-label={`${n.label}，${typeLabels[n.type] || '证据节点'}，${related} 条结构关系`} aria-pressed={preview ? undefined : active} className={`neural-node ${groupOf(n)} node-${n.type} ${active ? 'active' : ''} ${interacted ? 'interaction-node' : ''} ${interactionLinked && !interacted ? 'interaction-neighbor' : ''} ${compact ? 'compact' : ''} ${kind !== 'all' && !query && !focus && !categoryMatches.has(n.id) ? 'category-context' : ''} ${!linked || query && !matching.has(n.id) ? 'muted-node' : ''}`} onMouseEnter={() => setHovered(n.id)} onMouseLeave={() => setHovered('')} onFocus={() => setFocused(n.id)} onBlur={() => setFocused('')} onClick={() => select(n)} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(n) } }}>
        <title>{n.label} · {typeLabels[n.type]} · {related} 条结构关系</title>
        {active && <><circle className="neuron-ripple" r={p.radius + 10} /><circle className="neuron-orbit" r={p.radius + 10} /></>}
        <circle className="neuron-aura" r={p.radius + (small ? 10 : 19)} />
        <circle className="neuron-contact" r={p.radius + (small ? 5 : 8)} />
        <circle className="neuron-shell" r={p.radius + 3} />
        <circle className="neuron-body" r={p.radius} fill={groupOf(n) === 'missing' ? undefined : `url(#${n.type === 'report_table' ? preview ? 'core-mobile' : 'core' : preview ? 'pearl-mobile' : 'pearl'})`} />
        {!small && <><path className="neuron-highlight" d={`M ${-p.radius * .56} ${-p.radius * .45} Q 0 ${-p.radius * .9} ${p.radius * .49} ${-p.radius * .46}`} /><path className="neuron-rim-light" d={`M ${p.radius * .77} ${-p.radius * .3} Q ${p.radius * .95} ${p.radius * .3} ${p.radius * .47} ${p.radius * .71}`} />{n.type === 'report_table' ? <g className="core-glyph"><path d="M-12 -10h24v20h-24z M-12 -3h24 M-3 -10v20 M5 -10v20" /><circle cx="17" cy="-14" r="2.5" /></g> : n.type === 'source_document' ? <g className="core-glyph"><path d="M-8 -12h11l6 6v18h-17z M3 -12v6h6 M-3 0h7 M-3 5h7" /></g> : <text className="neuron-monogram" textAnchor="middle" y="5">{n.type === 'period' ? 'W' : n.type === 'product' ? '水' : n.label.slice(0, 2)}</text>}</>}
        {small && <circle className="neuron-point" r={groupOf(n) === 'missing' ? 2 : 2.5} />}
        {!preview && <g className="neuron-caption"><text className="neuron-label" textAnchor="middle" y={p.radius + (compact ? 20 : 25)}>{short(displayLabel, compact ? 11 : 19)}</text>{!compact && <text className="neuron-meta" textAnchor="middle" y={p.radius + 43}>{n.type === 'report_table' ? `${summary.rows} 条源记录` : groupOf(n) === 'index' ? '人工索引 · 未解析全文' : groupOf(n) === 'missing' ? '源数据待补齐' : `${typeLabels[n.type]} · ${related} 条关系`}</text>}</g>}
      </g> })}
    </g>
  </svg>
  return <div className={`map-workspace neural-workspace neural-v3 ${inspectorOpen ? 'context-open' : ''}`}>
    <section className="decision-canvas neural-stage" aria-label="证据决策网络">
      <div className="network-atmosphere" aria-hidden="true" />
      <div className="canvas-heading"><div className="eyebrow"><span /> AD MATRIX / MARKETING WORKSPACE</div><h1>{summary.products.length === 1 ? summary.products[0].product : '营销数据'}<span>投流复盘</span></h1><p className="map-purpose">查看投流明细，沿关系回查来源，继续核对下一期预算。</p><div className="map-quick-actions" aria-label="开始复盘"><button className="map-primary-action" onClick={onLedger}>查看投流明细 <ArrowRight size={13} /></button><button onClick={onBudget}>核对预算</button><button onClick={onSources}>查看来源</button></div>{graph?.coverage?.graphTruncated === true && <p className="graph-truncation">关系图已截断，请缩小筛选；未绘出不代表源数据不存在。</p>}</div>
      <div className="map-search glass"><Search size={15} /><input aria-label="搜索证据节点" placeholder="查找工具、指标或来源" value={search} onChange={e => { setSearch(e.target.value); setFocus(false) }} /><button title="切换键盘列表" aria-label="切换节点列表" aria-pressed={listOpen} onClick={() => setListOpen(!listOpen)}><List size={17} /></button></div>
      <div className="canvas-categories" aria-label="节点类型"><button className={kind === 'all' && !expanded ? 'selected' : ''} onClick={() => { setKind('all'); setExpanded(false); setFocus(false) }}>网络</button>{[['dimension', '投放对象'], ['metric', '指标'], ['missing', '缺口'], ['index', '文档索引']].map(([id, label]) => <button key={id} className={kind === id ? 'selected' : ''} onClick={() => { setKind(id); setFocus(false); setTransform({ x: 0, y: 0, scale: 1 }) }}>{label}</button>)}<button className={expanded && kind === 'all' ? 'selected' : ''} onClick={() => { setKind('all'); setExpanded(true); setFocus(false) }}>全部节点</button></div>
      {error ? <div className="canvas-error"><Link2 size={28} /><h2>图谱服务尚未就绪</h2><p>{error}</p><button className="button" onClick={onRetry}>重新读取图谱</button><button className="text-button" onClick={onLedger}>查看数据账本 <ArrowRight size={14} /></button></div> : !graph ? <div className="graph-skeleton"><i /><i /><i /><span>正在读取来源与结构关系</span></div> : <>
        <div className="desktop-canvas">{!mobile && renderNetwork()}
          {hoverNode && <div className="network-tooltip glass"><i className={`type-dot ${groupOf(hoverNode)}`} /><span>{hoverNode.label}<small>{typeLabels[hoverNode.type]} · 点击追溯证据</small></span></div>}
          {listOpen && <div className="node-list-panel glass"><div><strong>节点列表</strong><button aria-label="关闭节点列表" onClick={() => setListOpen(false)}><X size={15} /></button></div>{nodes.filter(n => matching.has(n.id)).map(n => <button key={n.id} className={selected === n.id ? 'active' : ''} onClick={() => select(n)}><i className={`type-dot ${groupOf(n)}`} /><span>{n.label}<small>{typeLabels[n.type] || '证据节点'}</small></span><ChevronRight size={14} /></button>)}</div>}
        </div>
        <div className={`mobile-node-canvas ${listOpen ? 'show-node-list' : ''}`}><div className="mobile-network-preview">{mobile && renderNetwork(true)}<div><span><i />{paused || reduced ? '关系动效已暂停' : '关系动效'}</span><button aria-label={paused ? '播放关系动效' : '暂停关系动效'} onClick={() => setPaused(!paused)}>{paused ? <Play size={14} /> : <Pause size={14} />}</button></div></div><div className="mobile-nodes-heading"><span>{matching.size} 个可查看节点</span><small>点击查看来源与相邻关系</small></div><div className="mobile-nodes">{nodes.filter(n => matching.has(n.id)).map(n => <button key={n.id} className={`mobile-node ${groupOf(n)} ${n.id === selected ? 'active' : ''}`} onClick={() => select(n)}><span className="node-card-type"><i className={`type-dot ${groupOf(n)}`} />{typeLabels[n.type] || '证据节点'}</span><strong>{n.label}</strong><small>{groupOf(n) === 'index' ? '人工索引 · 未解析全文' : groupOf(n) === 'missing' ? '源数据待补齐' : `${allEdges.filter(e => e.source === n.id || e.target === n.id).length} 条可查看关系`}</small><ChevronRight size={17} /></button>)}</div></div>
        <div className="network-status"><span className={`pulse-indicator ${paused || reduced ? 'is-paused' : ''}`} /><span>{paused || reduced ? '关系动效已暂停' : '关系动效'}<small>快照动效，非实时同步</small></span><i /><span>连线仅表示结构关系<small>不表示因果与收益</small></span></div>
        <div className="canvas-hint"><Move size={13} /> 拖动探索 · 点选追溯</div>
        <div className="canvas-tools glass"><button aria-label="缩小地图" title="缩小" onClick={() => zoom(-.15)}><Minus size={16} /></button><span>{Math.round(transform.scale * 100)}%</span><button aria-label="放大地图" title="放大" onClick={() => zoom(.15)}><Plus size={16} /></button><i /><button aria-label="重置地图" title="重置地图" onClick={reset}><Maximize2 size={16} /></button><button aria-label={focus ? '查看全部关系' : '聚焦选中节点及邻居'} title="聚焦节点及邻居" aria-pressed={focus} onClick={() => { setKind('all'); setFocus(!focus); setTransform({ x: 0, y: 0, scale: 1 }) }}><Focus size={17} /></button><button aria-label={paused ? '播放关系动效' : '暂停关系动效'} title={paused ? '播放关系动效' : '暂停关系动效'} aria-pressed={paused} onClick={() => setPaused(!paused)}>{paused ? <Play size={15} /> : <Pause size={15} />}</button></div>
      </>}
    </section>
    {node && <><button className="inspector-backdrop" aria-label="关闭节点证据" onClick={() => setInspectorOpen(false)} /><aside ref={inspector} className="context-inspector neural-inspector" aria-label="节点证据检查器" role={mobile && inspectorOpen ? 'dialog' : undefined} aria-modal={mobile && inspectorOpen ? true : undefined}><div className="inspector-grip" /><div className="inspector-top"><span><CircleDot size={14} /> 节点证据</span><button aria-label="关闭节点证据" onClick={() => setInspectorOpen(false)}><X size={16} /></button></div><div className={`inspector-kind ${groupOf(node)}`}><i className={`type-dot ${groupOf(node)}`} />{typeLabels[node.type] || '证据节点'}</div><h2>{node.label}</h2>{node.summary && <p className="inspector-summary">{node.summary}</p>}{groupOf(node) === 'index' && <div className="small-notice">这是人工文档 / 需求索引，未自动读取全文，也不代表已接入公司知识库。</div>}
      {node.metrics?.field && <div className="inspector-metrics"><div><span>{labels[node.metrics.field] || node.label}</span><strong>{formatCell(node.metrics.field, node.metrics.aggregateValue, summary)}</strong></div><div><span>源报表单位</span><strong>{node.metrics.unit || '未记录'}</strong></div><div><span>源记录覆盖</span><strong>{node.metrics.availableRows ?? '—'} / {node.metrics.totalRows ?? '—'}</strong></div></div>}{node.metrics && !node.metrics.field && <div className="inspector-metrics">{['spend', 'impressions', 'reportedCpm', 'revenue', 'knownRevenue', 'reportedSearchRoi', 'searchRoi', 'productExposurePeople', 'productExposureCost', 'productExposureRate', 'roas', 'orders', 'clicks'].filter(k => node.metrics?.[k as keyof typeof node.metrics] != null).map(key => <div key={key}><span>{key === 'revenue' ? summary.provenance?.revenueLabel || labels[key] : labels[key]}</span><strong>{formatCell(key, node.metrics?.[key as keyof typeof node.metrics], summary)}</strong></div>)}</div>}
      <div className="inspector-section"><h3><FileText size={14} /> 证据来源</h3>{sourceUrl ? <a className="evidence-link" href={sourceUrl} target="_blank" rel="noreferrer"><span>{node.evidence?.title || summary.provenance?.title || '查看来源原表'}</span><ArrowUpRight size={16} /></a> : <p className="muted">{manualNode ? <>人工索引路径：<code>{String(manualPath || '未记录路径')}</code></> : <>当前文件：{summary.filename}</>}</p>}<dl className="evidence-facts"><div><dt>范围</dt><dd>{summary.dateRange.join(' — ') || '当前无记录'}</dd></div><div><dt>性质</dt><dd>{groupOf(node) === 'index' ? '人工索引' : '来源可追溯的结构信息'}</dd></div>{node.evidence?.sourceRows && <div><dt>源表位置</dt><dd>{node.evidence.sourceRows.map(v => typeof v === 'object' ? JSON.stringify(v) : String(v)).join('、') || '未记录'}</dd></div>}</dl></div>
      <div className="inspector-section"><h3><Link2 size={14} /> 相邻关系 <span>{connectedEdges.length}</span></h3><div className="neighbor-list">{connectedEdges.map(e => { const target = allNodes.find(n => n.id === (e.source === selected ? e.target : e.source)); return target && <button key={e.id} onClick={() => select(target)}><span><small>{e.label}</small><strong>{target.label}</strong></span><ArrowRight size={14} /></button> })}{!connectedEdges.length && <p className="muted">此节点当前没有可核验的连线。</p>}</div></div>
      <p className="evidence-footnote"><Check size={12} /> 连线展示来源结构与计算输入，不表示因果。</p><details className="technical-details"><summary>数据口径与版本</summary><p>{measurementNote(summary)}</p><p>{summary.rows} 条源记录 · {nodes.length} 个显示节点 · {visibleEdges.length} 条资料关系</p><code>{graph?.datasetId}</code></details><button className="button inspector-ask" onClick={() => { setInspectorOpen(false); onAsk(`各渠道的${summary.source === 'feishu_snapshot' ? '带搜 ROI' : '花费'}是多少？`) }}>围绕当前数据问数 <ArrowRight size={14} /></button>
    </aside></>}
  </div>
}
