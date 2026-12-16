import { useEffect, useState } from 'react'
import { ArrowUpRight, GitBranch, MessageSquare, Plus, Layers3 } from 'lucide-react'
import { api } from './api'
import './strategies.css'

export type Spec = {
  id: string; name: string; version: number; schema_version: number
  initial_cash: number; position_pct: number; costs: Record<string,number>
  entry: {consecutive_down?:number; rsi_below?:{period:number;threshold:number}; sma_cross_above?:Cross}
  exit: {holding_days?:number; sma_cross_below?:Cross}
}
type Cross = {fast:number; slow:number}
type Result = {id:string; method:string; saved_at:string; synthetic?:boolean}
export type PageProps = {token:string; discuss:(kind:string,id:string)=>void; open:(id:string)=>void}

function rules(s:Spec) {
  const {consecutive_down:n,rsi_below:r,sma_cross_above:a} = s.entry
  const {holding_days:h,sma_cross_below:b} = s.exit
  return [
    [n && '连续下跌 '+n+' 日',r && 'RSI('+r.period+') 低于 '+r.threshold,a && '均线上穿 '+a.fast+' / '+a.slow].filter(Boolean).join(' 且 '),
    [h && '持有 '+h+' 日',b && '均线下穿 '+b.fast+' / '+b.slow].filter(Boolean).join(' 或 ')
  ]
}
const costs:Record<string,string> = {commission_bps:'佣金 bp', minimum_commission:'最低佣金 ¥',
  sell_tax_bps:'卖出税 bp', transfer_bps:'过户费 bp', slippage_bps:'滑点 bp'}

export function Strategies({token,discuss,open}:PageProps) {
  const [items,setItems] = useState<Spec[]>([])
  const [id,select] = useState('')
  const [results,setResults] = useState<Result[]>([])
  const [edit,setEdit] = useState<'create'|'version'|null>(null)
  const [error,fail] = useState('')
  const [saving,setSaving] = useState(false)
  const s = items.find(row=>row.id===id) ?? items[0]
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
  if(!s) return <p>{error || '正在读取策略…'}</p>
  const version = edit==='create' ? 1 : Math.max(...items.filter(x=>x.name===s.name).map(x=>x.version))+1
  async function save(form:HTMLFormElement) {
    if (saving) return
    setSaving(true)
    fail('')
    try {
      const data = new FormData(form)
      const body = {schema_version:1,name:data.get('name'),version,
        initial_cash:Number(data.get('cash')),position_pct:Number(data.get('pct')),
        costs:Object.fromEntries(Object.keys(costs).map(key=>[key,Number(data.get(key))])),
        entry:JSON.parse(String(data.get('entry'))),exit:JSON.parse(String(data.get('exit')))}
      const created = await api<Spec>('strategies',token,body)
      setItems([created,...items])
      select(created.id)
      setEdit(null)
    } catch(e) {
      fail(e instanceof SyntaxError ? '请检查买卖规则 JSON' : (e as Error).message)
    } finally { setSaving(false) }
  }
  return <div className="research">
    <div className="bar"><h1>策略管理</h1><button className="primary" disabled={saving} onClick={()=>{fail('');setEdit('create')}}><Plus/>新建策略</button></div>
    <div className="split">
      <div className="sheet versions"><h3>策略版本 · {items.length}</h3>
        {items.map(row=><button key={row.id} disabled={saving} aria-pressed={s.id===row.id} onClick={()=>{select(row.id);setEdit(null);fail('')}}>
          <Layers3/>{row.name}<small>v{row.version}</small></button>)}
      </div>
      <div className="sheet">
        {error && <p role="alert">{error}</p>}
        {edit ? <form key={edit+s.id} onSubmit={e=>{e.preventDefault();void save(e.currentTarget)}}>
          <h2>{edit==='create'?'新建策略':'从 v'+s.version+' 创建版本'} · v{version}</h2>
          <div className="fields">
            <label>策略名称<input name="name" required readOnly={edit==='version'} defaultValue={edit==='create'?'':s.name} maxLength={64}/></label>
            <label>初始资金 ¥<input type="number" name="cash" required step="0.01" defaultValue={s.initial_cash}/></label>
            <label>仓位 %<input name="pct" type="number" required step="any" defaultValue={s.position_pct}/></label>
            {Object.entries(costs).map(([key,label])=><label key={key}>{label}<input name={key} required type="number" step="any" min="0" defaultValue={s.costs[key]}/></label>)}
          </div>
          <p>沿用选中版本的参数。买入条件需同时满足，卖出条件满足其一即可。</p>
          {(['entry','exit'] as const).map(k=><label key={k}>{k==='entry'?'买入规则':'卖出规则'} · JSON
            <textarea name={k} required rows={3} defaultValue={JSON.stringify(s[k],null,2)}/></label>)}
          <div className="bar"><button type="button" disabled={saving} onClick={()=>setEdit(null)}>取消</button>
            <button className="primary" disabled={saving}>保存版本</button></div>
        </form> : <>
          <div className="bar"><h2>{s.name} · v{s.version}</h2>
            <button className="line" onClick={()=>setEdit('version')}><GitBranch/>创建新版本</button></div>
          <div className="metrics">
            {['初始资金','目标仓位','双向滑点'].map((label,i)=><div key={label}>{label}<strong>{['¥'+s.initial_cash.toLocaleString(),s.position_pct+'%',s.costs.slippage_bps+' bp'][i]}</strong></div>)}
          </div>
          {rules(s).map((rule,i)=><div className="rule" key={i}><span>{i?'卖出条件':'买入条件'}</span>{rule}</div>)}
          <p>佣金 {s.costs.commission_bps} bp，最低 ¥{s.costs.minimum_commission}，卖出税 {s.costs.sell_tax_bps} bp，过户费 {s.costs.transfer_bps} bp。</p>
          <div className="bar"><button className="primary" onClick={()=>discuss('strategy',s.id)}><MessageSquare/>讨论此版本</button></div>
          <h3>关联实验</h3>
          {results.length===0 && <p>此版本还没有保存的实验。</p>}
          {results.map(r=><button className="rule" key={r.id} onClick={()=>open(r.id)}>
            {r.synthetic && '合成样本 · '}{r.method==='holdout-v1'?'组合验证':'单股回测'} · {r.id.slice(0,8)} <span>{r.saved_at.slice(0,10)}</span><ArrowUpRight/></button>)}
        </>}
      </div>
    </div>
  </div>
}
