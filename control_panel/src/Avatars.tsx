import {useEffect,useRef,useState} from 'react'
import './avatars.css'

type Actor={avatar:string,portrait_animated:boolean,animation_pending:boolean,backgrounds:string[],borders:{id:string,actions:string[]}[]}
type Spec={actor:string,background:string,border:string,mode:string,size:number}
type Stats={transfer:{running?:boolean,message:string,done:number,total:number},peer:boolean,installed:boolean,bot?:{
 ready:boolean, previews:number,busy:number,disk:number,memory:number,storage_error:boolean,counts:Record<string,number>,
 popular:{key:string,spec:Spec,pin?:boolean,uses:number,cost?:number}[]}}
type Props={csrf:string,production:boolean,fetchJSON:(url:string,init?:RequestInit)=>Promise<any>}
const mb=(n:number)=>(n/1048576).toFixed(1)+' MiB'
const base='/api/avatars/'
const label=(a:Actor)=>a.animation_pending?'Still · motion pending':a.portrait_animated?'Animated':'Still'
const defaults=(actor:string):Spec=>({actor,background:'default',border:'100014',size:128,mode:'play'})

export default function Avatars({csrf,production,fetchJSON}:Props){
 const [actors,setActors]=useState<Actor[]>([]), [q,search]=useState(''),[filter,setFilter]=useState('All')
 const [spec,setSpec]=useState<Spec>(defaults('')), [stats,setStats]=useState<Stats>()
 const [image,setImage]=useState(''),[note,setNote]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const generation=useRef(0)
 const refresh=()=>fetchJSON(base+'status').then(setStats)
 useEffect(()=>{
  const controller=new AbortController()
  const signal=controller.signal
  let timer:number
  fetchJSON(base+'catalog',{signal}).then(data=>{
   setActors(data.actors)
   setSpec(defaults((data.actors.find((a:Actor)=>a.portrait_animated)||data.actors[0]).avatar))
  }).catch(e=>{if(!signal.aborted)setError(e.message)})
  const tick=async()=>{
   try{setStats(await fetchJSON(base+'status',{signal}));setError('')}
   catch(e){if(!signal.aborted)setError('Status unavailable. Retrying…')}
   if(!signal.aborted)timer=window.setTimeout(tick,5000)
  }
  tick()
  return ()=>{controller.abort();clearTimeout(timer);generation.current++}
 },[fetchJSON])
 const select=(next:Spec)=>{generation.current++;setSpec(next);setImage('');setNote('');setBusy(false)}
 const post=(body:object)=>fetchJSON(base+'manage',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)})
 async function run(action:string,key?:string){
  const id=++generation.current
  setBusy(true);setNote('Working…')
  try{
   const result=await post({action,key,spec})
   if(result.key){
    let pending=result.pending
    const end=Date.now()+95000
    while(pending&&id===generation.current){
     setNote('Rendering in the background…')
     await new Promise(r=>setTimeout(r,1200))
     if(id!==generation.current)return
     const state=await post({action:'check',key:result.key})
     if(state.failed)throw Error('Render failed. Verify the installed layers before rebuilding.')
     if(Date.now()>end)throw Error('Still queued. Check back shortly.')
     pending=state.pending
    }
    if(id!==generation.current)return
    setImage(base+'image/'+result.key+'?v='+id)
    setNote(result.cached?'From cache':'Fresh render')
   }else if(id===generation.current)setNote(result.started?'Track progress under Layer pack.':'Updated')
   await refresh()
  }catch(e){if(id===generation.current)setNote((e as Error).message)}
  finally{if(id===generation.current)setBusy(false)}
 }
 const current=actors.find(a=>a.avatar===spec.actor)
 const selectedBorder=current?.borders.find(b=>b.id===spec.border)
 const matches=actors.filter(a=>a.avatar.includes(q.trim().toLowerCase())&&(filter==='All'||label(a)===filter))
 const bot=stats?.bot, transfer=stats?.transfer
 const disabled=busy||!csrf
 const options=(name:string,field:keyof Spec,choices:string[])=><label>{name}
  <select value={spec[field]} onChange={e=>{
   const value=e.target.value
   const next={...spec,[field]:field==='size'?+value:value}
   if(field==='border'&&spec.mode!=='play'&&spec.mode!=='still'&&
      !current?.borders.find(b=>b.id===value)?.actions.includes(spec.mode)) next.mode='play'
   select(next)
  }}>
   {choices.map(c=><option key={c} value={c}>{({vx_in:'Preview entrance',vx_out:'Preview exit',vx_dati_in:'Preview special entrance',play:'Normal (settled border)',still:'Still image','0':'No border'} as Record<string,string>)[c]||c}</option>)}
  </select></label>
 return <section className="av-room">
  {error&&<p role="alert">{error}</p>}
  <div className="av-work">
   <article><h2>Portraits · {matches.length}</h2>
    <div className="av-row"><input aria-label="Search portraits" placeholder="Head ID or body" value={q} onChange={e=>search(e.target.value)}/>
     <select aria-label="Motion" value={filter} onChange={e=>setFilter(e.target.value)}>{['All','Animated','Still','Still · motion pending'].map(s=><option key={s}>{s}</option>)}</select></div>
    <div className="av-grid">{matches.map(a=><button key={a.avatar} aria-pressed={a.avatar===spec.actor} onClick={()=>select(defaults(a.avatar))}>
     <img loading="lazy" width="76" height="76" src={base+'preview/'+a.avatar} alt=""/>{a.avatar}<small>{label(a)}</small>
    </button>)}</div>
   </article>
   <article>{current&&<>
    <h2>{current.avatar} · {label(current)}</h2>
    <div className="av-canvas"><img alt={'Portrait '+spec.actor} src={image||base+'preview/'+spec.actor}/></div>
    <p>{image?'Rendered WebP':'Default still preview · build to see your selection'}</p>
    <div className="av-row">{options('Background','background',current.backgrounds)}
     {options('Border','border',[...new Set([...current.borders.map(b=>b.id),'0'])])}
     {options('Playback','mode',['play','still',...(selectedBorder?.actions||[])])}
     {options('Size','size',['128','256'])}</div>
    <p>Normal keeps the equipped border settled while the portrait can animate. Border effects play once in manual previews; they do not change equipped playback.</p>
    <div className="av-row"><button disabled={disabled||!bot?.ready} onClick={()=>run('build')}>Build WebP</button>
     <button disabled={disabled||!bot?.ready} onClick={()=>run('regenerate')}>Rebuild</button>
     {image&&<a href={image} download={spec.actor+'.webp'}>Download WebP</a>}</div>
   </>}<p role="status">{note}</p></article>
  </div>
  <article><h2>Layer pack</h2>
   <p>{transfer?.message||'Checking…'} {transfer?.total?transfer.done+' / '+transfer.total:''}</p>
   {transfer?.running&&<progress value={transfer.done} max={transfer.total}/>}
   <div className="av-row"><button disabled={disabled||transfer?.running||!stats?.installed} onClick={()=>run('verify')}>Verify layers</button>
    {production&&<button disabled={disabled||transfer?.running||!stats?.peer} onClick={()=>run('sync')}>Sync or resume from main</button>}</div>
   {production&&!stats?.peer&&<p>Set the main panel URL on this host before syncing.</p>}
  </article>
  <article><h2>Cache</h2>{!bot?<p>Start a connected, managed bot to use the renderer and cache.</p>:<>
   <p>{bot.ready?'Ready':'Using previews'} · {bot.previews} previews · {bot.busy} pending · {mb(bot.memory)} RAM · {mb(bot.disk)} disk</p>
   <p>{bot.counts.hits||0} hits · {bot.counts.shared||0} shared · {bot.counts.rendered||0} rendered · {bot.counts.failures||0} failed · {bot.counts.dropped||0} declined</p>
   {bot.storage_error&&<p role="alert">Check disk space and cache permissions.</p>}
   <div className="av-row"><button disabled={disabled} onClick={()=>run('warm')}>Warm popular</button>
    <button disabled={disabled} onClick={()=>run('clean')}>Clear unpinned older than 7 days</button></div>
   {bot.popular.map(r=><div className="av-row" key={r.key}><button onClick={()=>select(r.spec)}>{r.spec.actor} · {r.spec.background} · {r.spec.border} · {r.spec.mode} · {r.spec.size}px</button>
    <span>{r.uses} uses · {r.cost||0}s</span><button disabled={disabled} onClick={()=>run(r.pin?'unpin':'pin',r.key)}>{r.pin?'Unpin':'Pin'}</button></div>)}
  </>}</article>
 </section>
}
