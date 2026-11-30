import { useEffect, useState } from 'react'
import { Check, Loader2, ShieldCheck } from 'lucide-react'
import type { Summary } from './App'

export type ContractPayload = { currency: 'CNY'; amountUnit: 'yuan'; attributionWindow: string; revenueBasis: 'platform_attributed'; confirmed: true; comparable: boolean }
export default function ContractForm({ summary, onSave }: { summary: Summary; onSave: (payload: ContractPayload) => Promise<void> }) {
  const [window, setWindow] = useState('')
  const [currencyChecked, setCurrencyChecked] = useState(false)
  const [comparableChecked, setComparableChecked] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const contract = summary.contract
  const demo = /demo|演示|synthetic/i.test(summary.source)
  useEffect(() => { setWindow(contract?.confirmed ? contract.attributionWindow : ''); setCurrencyChecked(contract?.confirmed === true && contract.currency === 'CNY' && contract.amountUnit === 'yuan'); setComparableChecked(contract?.comparable === true); setError('') }, [summary.datasetId, contract?.confirmed, contract?.currency, contract?.amountUnit, contract?.attributionWindow, contract?.comparable])
  async function save(e: React.FormEvent) {
    e.preventDefault(); if (!currencyChecked || !window.trim()) return
    setSaving(true); setError('')
    try { await onSave({ currency: 'CNY', amountUnit: 'yuan', attributionWindow: window.trim(), revenueBasis: 'platform_attributed', confirmed: true, comparable: comparableChecked }) }
    catch (err) { setError(err instanceof Error ? err.message : '保存未完成。') }
    finally { setSaving(false) }
  }
  return <section className={`contract-panel ${contract?.confirmed ? 'confirmed' : 'unconfirmed'}`} aria-label="数据口径确认"><div className="contract-heading"><span><ShieldCheck size={17} /><strong>数据口径确认</strong></span><span className="contract-status">{contract?.confirmed ? contract.comparable ? '已确认 · 可进行跨渠道情景比较' : '已确认 · 仅查看分渠道事实' : '待确认 · 当前仅显示原始金额数值'}</span></div>{demo && contract?.confirmed ? <div className="contract-demo"><Check size={13} /><span>合成演示数据采用同一口径：CNY 元 · {contract.attributionWindow || '合成统一归因窗口'}。该确认不适用于你之后导入的业务报表。</span></div> : <form onSubmit={save}><div className="contract-fields"><label><span>实际归因窗口</span><input value={window} disabled={saving} onChange={e => setWindow(e.target.value)} placeholder="填写已核对的实际窗口，例如点击7天/曝光1天" required minLength={2} maxLength={200} /></label><span className="contract-basis"><span>成交口径</span><strong>平台归因成交 · 非因果增量</strong></span></div><div className="contract-checks"><label><input type="checkbox" checked={currencyChecked} disabled={saving} onChange={e => setCurrencyChecked(e.target.checked)} /><span>已核对当前文件金额均为人民币 CNY，金额单位为元</span></label><label><input type="checkbox" checked={comparableChecked} disabled={saving} onChange={e => setComparableChecked(e.target.checked)} /><span>已核对各渠道归因窗口、成交与退款等口径可比较，允许跨渠道情景试算</span></label></div><div className="contract-bottom"><span>未确认可比较时，系统保留分渠道事实分析并关闭跨渠道预算试算。</span><button className="primary-button" disabled={saving || !currencyChecked || window.trim().length < 2}>{saving ? <Loader2 className="spin" size={13} /> : <ShieldCheck size={13} />}{saving ? '保存中' : '保存已核对口径'}</button></div>{error && <div className="contract-error" role="alert">{error}</div>}</form>}</section>
}
