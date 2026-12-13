import {useState} from 'react';

type Plan = {
 enabled:boolean; id:string; expires:number; branch:string; tracked:string; current:string; target:string;
 can_apply:boolean; blockers:string[];
 commits:{revision:string;title:string}[];
 files:{action:string;path:string;group:string}[];
};

export function Updates({status,busy,now,fetchJSON,send}:{status:any;busy:boolean;now:number;
 fetchJSON:(path:string,init?:RequestInit)=>Promise<any>;
 send:(path:string,body:Record<string,string>)=>Promise<void>}){
 const [plan,setPlan]=useState<Plan|null>(null);
 const [checking,setChecking]=useState(false),[error,setError]=useState(''),[confirm,setConfirm]=useState(''),[submitted,setSubmitted]=useState(false);
 const confirmation=status?.hostname+' '+status?.environment;
 const check=async()=>{
  if(!status||checking||busy)return;
  setChecking(true);setError('');setPlan(null);setConfirm('');setSubmitted(false);
  try{setPlan(await fetchJSON('/api/updates/preview',{method:'POST',headers:{'X-CSRF-Token':status.csrf}}))}
  catch(e){setError((e as Error).message)}
  finally{setChecking(false)}
 };
 const groups=[...new Set(plan?.files?.map(f=>f.group)||[])];
 return <section className="panel">
  <div className="panel-heading"><h2>Bot updates</h2>
   <button className="subtle" disabled={busy||checking||!status} onClick={check}>{checking?'Checking…':'Check for changes'}</button>
  </div>
  <p className="muted">Review the configured origin branch without changing checked-out files. This workflow can restart only the Discord bot. Panel, shared code and dependencies still use the manual update process.</p>
  <dl><dt>Running bot</dt><dd>{status?.services?.bot?.heartbeat?.version?.revision||'Unreported'}</dd>
      <dt>On disk</dt><dd>{plan?.current?.slice(0,12)||status?.versions?.disk?.revision||'Unavailable'}</dd>
      <dt>Available</dt><dd>{plan?.target?.slice(0,12)||'Not checked'}</dd></dl>
  {error&&<p role="alert" className="notice error">{error}</p>}
  {plan&&!plan.enabled&&<p className="notice warning">The panel updater is disabled on this host.</p>}
  {plan?.enabled&&<>
   <p>Branch <code>{plan.branch}</code> tracks <code>origin/{plan.tracked}</code>.</p>
   {plan.current===plan.target&&<p role="status">Already up to date.</p>}
   {plan.blockers.length>0&&<p className="notice warning">Manual update required: {plan.blockers.join(', ')}.</p>}
   {plan.commits.length>0&&<details open><summary>Incoming commits ({plan.commits.length})</summary>
    <ul>{plan.commits.map(c=><li key={c.revision}><code>{c.revision}</code> {c.title}</li>)}</ul></details>}
   {groups.map(group=><details key={group} open><summary>{group}</summary><ul>
    {plan.files.filter(f=>f.group===group).map(f=><li key={f.path}><code>{f.action} {f.path}</code></li>)}
   </ul></details>)}
   {submitted&&<p role="status">Review submitted. Follow the operation status above; these are the files from that review.</p>}
   {plan.can_apply&&!submitted&&<><p>The panel fast-forwards to this exact commit, then asks the managed bot to shut down gracefully. If the bot is busy, the update is refused. Afterward it verifies a new, connected bot at the reviewed revision.</p>
    {now>=plan.expires?<p role="alert" className="notice warning">This review expired. Check for changes again.</p>:
    <div className="controls"><label>Type <code>{confirmation}</code>
     <input value={confirm} onChange={e=>setConfirm(e.target.value)} autoComplete="off"/></label>
     <button disabled={busy||checking||confirm!==confirmation} onClick={()=>{
      const body={id:plan.id,target:plan.target,confirmation:confirm};
      setSubmitted(true);setConfirm('');void send('/api/updates/apply',body);
     }}>Apply update and restart bot</button></div>}
   </>}
  </>}
 </section>;
}
