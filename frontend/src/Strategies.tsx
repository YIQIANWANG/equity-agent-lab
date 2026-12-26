import { useEffect, useState } from 'react'
import { ArrowUpRight, MessageSquare } from 'lucide-react'
import { StrategyVersions, type EditMode } from './StrategyVersions'
import { api } from './api'
import { StrategyEditor, StrategyRules, type Spec } from './StrategyEditor'
import { MinuteStrategies } from './MinuteStrategies'
import { StrategyTabs, type StrategyPeriod } from './StrategyTabs'
import './strategies.css'

type Result = {id:string; method:string; saved_at:string}
export type PageProps = {token:string; discuss:(kind:string,id:string)=>void; open:(id:string)=>void; initialId?: string}

export function Strategies(props: PageProps) {
  const [period, choose] = useState<StrategyPeriod>(props.initialId ? 'daily' : 'minute')
  return <>
    <div className="page-heading"><h1>策略管理</h1></div>
    <StrategyTabs period={period} onChange={choose} />
    <div className="research">
      <div hidden={period !== 'minute'}><MinuteStrategies token={props.token} /></div>
      <div hidden={period !== 'daily'}><DailyStrategies {...props} /></div>
    </div>
  </>
}

function DailyStrategies({token,discuss,open,initialId}:PageProps) {
  const [items,setItems] = useState<Spec[]>([])
  const [id,select] = useState(initialId ?? '')
  const [results,setResults] = useState<Result[]>([])
  const [edit,setEdit] = useState<EditMode>(null)
  const [error,fail] = useState('')
  const [saving,setSaving] = useState(false)
  const s = id ? items.find(row=>row.id===id) : items[0]
  useEffect(()=>{
    if (token) api<Spec[]>('strategies',token).then(setItems).catch(e=>fail(e.message))
  },[token])
  useEffect(()=>{
    let current=true
    setResults([])
    if (s) api<Result[]>('strategies/'+s.id+'/records',token).then(list=>{if(current)setResults(list)})
      .catch(e=>{if(current)fail(e.message)})
    return ()=>{current=false}
  },[token,s])
  if(!s && items.length) return <p role="alert">找不到对应的策略版本。<a href="#strategies">返回策略管理</a></p>
  if(!s) return <p>{error || '正在读取策略…'}</p>
  const version = edit==='create' ? 1 : Math.max(...items.filter(x=>x.name===s.name).map(x=>x.version))+1
  async function save(body:object) {
    if (saving) return
    setSaving(true)
    fail('')
    try {
      const created = await api<Spec>('strategies',token,body)
      setItems([created,...items])
      select(created.id)
      setEdit(null)
    } finally { setSaving(false) }
  }
  return <StrategyVersions period="日线" rows={items} current={s} mode={edit}
    select={id => { select(id); fail('') }} edit={mode => { fail(''); setEdit(mode) }}>
    {error && <p role="alert">{error}</p>}
    {edit ? <StrategyEditor key={edit+s.id} initial={s} items={items} version={version}
      saving={saving} save={save} cancel={()=>setEdit(null)} /> : <>
      <div className="metrics">
        {['初始资金','目标仓位','双向滑点'].map((label,i)=><div key={label}>{label}<strong>{['¥'+s.initial_cash.toLocaleString(),s.position_pct+'%',s.costs.slippage_bps+' bp'][i]}</strong></div>)}
      </div>
      <StrategyRules spec={s} />
      <div className="bar"><button className="primary" onClick={()=>discuss('strategy',s.id)}><MessageSquare/>讨论此版本</button></div>
      <h3>关联实验</h3>
      {results.length===0 && <p>此版本还没有保存的实验。</p>}
      {results.map(r=><button className="rule" key={r.id} onClick={()=>open(r.id)}>
        {r.method==='holdout-v1'?'组合验证':'单股回测'} · {r.id.slice(0,8)} <span>{r.saved_at.slice(0,10)}</span><ArrowUpRight/></button>)}
    </>}
  </StrategyVersions>
}
