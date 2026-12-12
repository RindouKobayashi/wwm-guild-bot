import React,{useCallback,useState} from 'react';
import {useResource} from './refresh';
import './fleet.css';

const names=['bot','activity','tunnel','panel'];
const colors=['#b09cff','#51d8bd','#f6b965','#77bafa'];
const ranges:Record<string,number>={'15m':900,'1h':3600,'6h':21600,'24h':86400,'3d':259200,'7d':604800,'14d':1209600,'30d':2592000,'90d':7776000};
const date=(t:number)=>t?new Date(t*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}):'—';
const fmt=(n?:number,unit='')=>n==null?'—':n.toLocaleString(undefined,{maximumFractionDigits:1})+unit;
const delta=(n?:number)=>n==null?'Collecting':(n>0?'+':'')+fmt(n,' MiB');
type Props={status:any;go:(page:string)=>void;fetchJSON:(url:string,init?:RequestInit)=>Promise<any>;reload:()=>void};
function Facts({data}:{data:Record<string,any>}){
 return <dl className="facts">{Object.entries(data).map(([k,v])=><React.Fragment key={k}><dt>{k.replaceAll('_',' ')}</dt><dd>{v??'—'}</dd></React.Fragment>)}</dl>
}

export function Pulse({status,go}:Pick<Props,'status'|'go'>){
 const m=status?.maintenance,r=status?.resources,t=status?.trend;
 if(!m)return null;
 return <section className="panel pulse">
 <div><span className="eyebrow">BOT MEMORY · RSS</span><strong>{fmt(r?.bot?.rss,' MiB')}</strong><small>{delta(t?.['24h'])} · 24h change</small></div>
 <div><span className="eyebrow">HOST AVAILABLE</span><strong>{fmt(r?.host?.available,' MiB')}</strong><small>{fmt(r?.host?.swap,' MiB')} swap used</small></div>
 <div><span className="eyebrow">NEXT BOT RESTART</span><strong>{m.settings.paused?'Paused':m.pending?m.pending.reason:m.next?date(m.next):'No schedule'}</strong><small>{m.reason||m.alerts.join(' · ')||'Policy settings in Maintenance'}</small></div>
 <div className="controls"><button onClick={()=>go('Resources')}>View trends</button><button className="subtle" onClick={()=>go('Maintenance')}>Maintenance</button></div></section>
}

const metrics:Record<string,string>={rss:'Resident memory · MiB',uss:'Private memory · MiB',pss:'Proportional memory · MiB',child_rss:'Child processes · MiB',cpu:'Process CPU · %',threads:'Threads',fds:'Descriptors / handles',tasks:'Async tasks',commands:'Active commands',jobs:'Active jobs',messages:'Cached messages',names:'Cached names',lag_ms:'Event loop lag · ms',available:'Available RAM · MiB',swap:'Swap used · MiB',swap_out:'Swap out · KiB/s',rx:'Network in · KiB/s',tx:'Network out · KiB/s',read:'Disk read · KiB/s',write:'Disk write · KiB/s'};
function Graph({status}:{status:any}){
 const [range,setRange]=useState('24h'),[metric,setMetric]=useState('rss'),[hidden,hide]=useState<string[]>([]),[start,setStart]=useState(''),[end,setEnd]=useState(''),[focus,select]=useState<number|null>(null);
 const custom=range==='Custom';
 const query=custom?'start='+Date.parse(start)/1000+'&end='+Date.parse(end)/1000:'range='+ranges[range];
 const url=useCallback(()=>'/api/resources?'+query,[query]);
 const history=useResource<any>(query,url,60000,!custom||!!(start&&end));
 const data=history.loadedKey===query?history.data:null;
 const points:[number,any][]=data?.points||[];
 const host=['available','swap','swap_out','rx','tx','read','write'].includes(metric);
 const series=host?['host']:names.filter(n=>!hidden.includes(n));
 const values=points.flatMap(([,row])=>series.map(n=>row[n]?.[metric])).filter(Number.isFinite);
 const max=Math.max(1,...values,metric==='rss'?status?.maintenance?.settings.warn||0:0)*1.08;
 const x=(t:number)=>800*(t-data.start)/(data.end-data.start);
 const y=(v:number)=>180-170*v/max;
 const index=Math.min(focus??points.length-1,points.length-1);
 const selected=points[index];
 return <section className="panel graph">
 <div className="panel-heading"><h2>Resource history<span>Last sample per interval · break on restart or missing data</span></h2>
 <select aria-label="Metric" value={metric} onChange={e=>setMetric(e.target.value)}>{Object.entries(metrics).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></div>
 <div className="controls">{[...Object.keys(ranges),'Custom'].map(k=><button key={k} className={range===k?'':'subtle'} aria-pressed={range===k} onClick={()=>{setRange(k);select(null)}}>{k}</button>)}</div>
 {custom&&<div className="controls"><label>From <input type="datetime-local" value={start} onChange={e=>setStart(e.target.value)}/></label><label>Until <input type="datetime-local" value={end} onChange={e=>setEnd(e.target.value)}/></label></div>}
 {!host&&<div className="controls">{names.map((n,i)=><label key={n} style={{color:colors[i]}}><input type="checkbox" checked={!hidden.includes(n)} onChange={()=>hide(hidden.includes(n)?hidden.filter(h=>h!==n):[...hidden,n])}/> {n}</label>)}</div>}
 {history.error&&<p role="alert">{history.error}</p>}
 {values.length&&selected?<><div className="graph-readout"><b>{date(selected[0])}</b>{series.map(n=><span key={n}>{n} {fmt(selected[1][n]?.[metric])}</span>)}</div>
 <svg viewBox="0 0 800 190" role="img" aria-label={metrics[metric]} onPointerMove={e=>{const rect=e.currentTarget.getBoundingClientRect(),pos=800*(e.clientX-rect.left)/rect.width;select(points.reduce((a,[t],i)=>Math.abs(x(t)-pos)<Math.abs(x(points[a][0])-pos)?i:a,0))}}>
 {[0,.5,1].map(f=><g key={f}><path d={'M0 '+y(f*max)+'h800'} stroke="currentColor" opacity=".13"/><text x="2" y={y(f*max)-1} fill="currentColor" fontSize="11">{fmt(f*max)}</text></g>)}
 {metric==='rss'&&<path d={'M0 '+y(status.maintenance.settings.warn)+'h800'} stroke="#f6b965" strokeDasharray="5 6"/>}
 {series.map(n=><g key={n} stroke={colors[names.indexOf(n)]||colors[1]} fill="none"><path strokeWidth="2.4" d={points.map(([t,row],i)=>{const v=row[n]?.[metric],prev=points[i-1];return v==null?'':((prev&&prev[1][n]?.[metric]!=null&&prev[1][n].id===row[n].id&&t-prev[0]<=data.step*1.6)?'L':'M')+x(t)+' '+y(v)}).join(' ')}/>{selected[1][n]?.[metric]!=null&&<circle cx={x(selected[0])} cy={y(selected[1][n][metric])} r="4"/>}</g>)}
 {points.map(([t,row],i)=>i&&row.bot&&points[i-1][1].bot&&row.bot.id!==points[i-1][1].bot.id?<path key={t} stroke="#ec858d" strokeDasharray="3 4" d={'M'+x(t)+' 0v180'}><title>Bot process changed</title></path>:null)}
 <path stroke="currentColor" opacity=".45" d={'M'+x(selected[0])+' 0v180'}/></svg>
 <input type="range" aria-label="Inspect historical sample" min="0" max={points.length-1} value={index} onChange={e=>select(Number(e.target.value))}/>
 <div className="graph-readout"><span>{date(data.start)}</span><span>{fmt(data.step/60,' min')} · {points.length} samples</span><span>{date(data.end)}</span></div>
 <small>At selection · {fmt(selected[1].bot?.jobs)} jobs · {fmt(selected[1].bot?.commands)} commands · {fmt(selected[1].bot?.tasks)} tasks · {fmt(selected[1].host.available,' MiB free to use')}. Red marks a bot change. Gold marks the RSS warning.</small></>:<p className="muted">{history.loading?'Loading…':'No samples for this selection yet. External processes have no managed history.'}</p>}
 </section>
}

function ObservationReport({fetchJSON}:Pick<Props,'fetchJSON'>){
 const [report,setReport]=useState<any>(null),[pending,setPending]=useState(false),[error,setError]=useState('');
 async function check(){
  setPending(true);setError('');
  try{setReport(await fetchJSON('/api/resources/observations'))}
  catch(e:any){setError(e.message);setReport(null)}
  finally{setPending(false)}
 }
 return <section className="panel">
  <div className="panel-heading"><h2>Memory observation windows<span>Minute samples · one bot process per continuous window</span></h2></div>
  <button disabled={pending} onClick={check}>{pending?'Checking…':'Check 24h, 72h and 7 days'}</button>
  {error&&<p role="alert">{error}</p>}
  {report&&<>
   <p className="muted">Checked {date(report.checked_at)} · results cached for one minute. Continuity covers process samples. Readiness is measured separately.</p>
   {report.future_samples_excluded&&<p role="alert">Excluded future samples. Check the host clock before interpreting results.</p>}
   <div className="fleet-grid">{Object.entries(report.windows).map(([key,w]:[string,any])=>
    <div key={key}><h3>{key==='168h'?'7 days':key} · {w.uninterrupted?'Continuous':w.bot_samples?'Partial':'No data'}</h3>
    <Facts data={{'Bot samples':w.bot_samples+' / '+w.expected,'Ready samples':w.heartbeat_samples?w.ready_samples+' / '+w.heartbeat_samples+' observed':'Unavailable','Process changes':w.process_changes,'Peak RSS':fmt(w.peak_bot_mib,' MiB'),'Lowest available':fmt(w.minimum_available_mib,' MiB'),'Swap-out samples':fmt(w.swap_out_samples),'Latest segment':fmt(w.latest_segment_hours,' h'),'RSS change in segment':delta(w.latest_segment_change_mib),'USS change in segment':delta(w.latest_segment_changes.uss),'Task count change':fmt(w.latest_segment_changes.tasks)}}/></div>
   )}</div>
  </>}
 </section>
}

export function Fleet({status,go,fetchJSON,reload}:Props){
 const r=status?.resources,h=r?.host,t=status?.trend,m=status?.maintenance,b=status?.services?.bot?.heartbeat;
 if(!m||!h)return <p>Waiting for resource samples…</p>;
 return <><Graph status={status}/><ObservationReport fetchJSON={fetchJSON}/><div className="fleet-grid">
 <section className="panel"><h2>Bot growth</h2><p>{m.alerts.join(' · ')||'No sustained alert'}</p>
 <Facts data={{'Baseline · up to 24h':fmt(t.baseline,' MiB'),'Peak · up to 24h':fmt(t.peak,' MiB'),'1 hour':delta(t['1h']),'6 hours':delta(t['6h']),'24 hours':delta(t['24h']),'Growth per hour':fmt(t.mib_hour,' MiB'),'To critical at this rate':fmt(t.hours_left,' h'),'Rising counts':['tasks','threads','fds'].filter(k=>t[k+'_growing']).join(', ')||'—'}}/>
 <small>After 15 minutes of warmup, compare three hourly averages within the same process. Growth alone cannot establish a leak.</small><button onClick={()=>go('Maintenance')}>Review thresholds</button></section>
 <section className="panel"><h2>Host pressure</h2><Facts data={{'Available / total':fmt(h.available)+' / '+fmt(h.total,' MiB'),'Reclaimable cache estimate':fmt(h.cached,' MiB'),'Swap used / total':fmt(h.swap)+' / '+fmt(h.swap_total,' MiB'),'Swap in / out':fmt(h.swap_in)+' / '+fmt(h.swap_out,' KiB/s'),'Disk free':fmt(h.free_gib,' GiB'),'Disk used':fmt(h.disk_pct,'%'),'Read / write':fmt(h.read)+' / '+fmt(h.write,' KiB/s'),'Network in / out':fmt(h.rx)+' / '+fmt(h.tx,' KiB/s'),'Uptime':fmt(h.uptime/3600,' h'),'Core CPU %':h.cores?.join(' · '),'Temperature':fmt(status.host.temperature_c,' °C'),'Pi power':h.power?[h.power.undervoltage&&'Low voltage',h.power.throttled&&'Throttled',h.power.previous&&'Prior event'].filter(Boolean).join(', ')||'Normal':'Unavailable'}}/><button className="subtle" onClick={()=>go('Processes')}>All processes</button></section>
 {names.map((n,i)=><section className="panel" key={n}><h2 style={{color:colors[i]}}>{n} · {status.services[n]?.ownership||'self'}</h2>{r[n]?<Facts data={{PID:r[n].pid,'Uptime':fmt(r[n].age/3600,' h'),'RSS':fmt(r[n].rss,' MiB'),'USS / PSS':fmt(r[n].uss)+' / '+fmt(r[n].pss,' MiB'),CPU:fmt(r[n].cpu,'%'),Threads:r[n].threads,'Descriptors / handles':r[n].fds,'Children':r[n].children,'Child RSS':fmt(r[n].child_rss,' MiB')}}/>:<p>Unmanaged or stopped. No process measurement.</p>}</section>)}
 <section className="panel"><h2>Discord workload</h2><Facts data={{...b?.counts,'Cog failures':b?.cog_failures,'Gateway ms':b?.gateway_latency_ms}}/><button onClick={()=>go('Bot Activity')}>Jobs and commands</button></section>
 <section className="panel"><h2>Allocation profiler</h2><p>Compare Python allocations for 60 seconds. This temporarily increases CPU and RAM. Only filenames, line numbers and growth leave the bot.</p>
 <PolicyForm {...{status,fetchJSON,reload,go}} profile/>
 <p>{b?.profile?.state}</p>{b?.profile?.sites?.map((s:any,i:number)=><div className="graph-readout" key={i}><code>{s.file}:{s.line}</code><b>+{s.kib} KiB</b></div>)}</section></div></>
}

export function PolicyForm({status,fetchJSON,reload,go,profile=false}:Props&{profile?:boolean}){
 const m=status?.maintenance;
 const [draft,set]=useState<any>(null),[msg,message]=useState(''),[busy,wait]=useState(false),[check,setCheck]=useState<any>(null);
 if(!m)return <p>Waiting for maintenance settings…</p>;
 const cfg=draft||m.settings;
 const number=(key:string,label:string)=><label>{label}<input type="number" value={cfg[key]} onChange={e=>set({...cfg,[key]:Number(e.target.value)})}/></label>;
 const toggle=(key:string,label:string)=><label><input type="checkbox" checked={cfg[key]} onChange={e=>set({...cfg,[key]:e.target.checked})}/> {label}</label>;
 async function send(action:string){
 const release=action==='release';
 const confirm=status.hostname+' production';
 const confirmation=!release&&status.environment==='production'?window.prompt('Confirm '+action+' by typing '+confirm):'';
 if(confirmation===null)return;
 wait(true);message('');
 try{
 const result=await fetchJSON(release?'/api/release/check':'/api/maintenance',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':status.csrf},body:JSON.stringify({action,confirmation,settings:cfg})});
 if(release)setCheck(result);
 if(action==='settings')set(null);
 message(release?'Release verified':action==='profile'?'Requested · waiting for the bot heartbeat':'Saved · status refreshes within five seconds');reload()
 }catch(e:any){if(release)setCheck(null);message(e.message)}finally{wait(false)}
 }
 const btn=(action:string,label:string)=><button disabled={busy||status.busy} onClick={()=>send(action)}>{label}</button>;
 if(profile)return <>{btn('profile','Profile for 60 seconds')}<p role="status">{msg}</p></>;
 return <><section className="panel"><div className="panel-heading"><h2>Bot maintenance<span>Singapore time · only the owned Discord bot can restart</span></h2><b>{m.settings.paused?'Paused':m.pending?.reason||date(m.next)}</b></div>
 <p>{m.reason||'Restarts wait for readiness, a quiet workload and an idle panel. Busy windows expire after 30 minutes.'}</p>
 <div className="controls">{m.pending&&btn('postpone','Postpone 15 min')}{(m.pending||m.next)&&btn('skip','Skip next')}</div>
 <div className="fleet-fields"><label>Schedule<select value={cfg.schedule} onChange={e=>set({...cfg,schedule:e.target.value})}>{['off','daily','weekdays','interval'].map(v=><option key={v}>{v}</option>)}</select></label>
 {cfg.schedule==='interval'?number('interval','Every N hours (1–168)'):<>{number('hour','Hour (0–23)')}{number('minute','Minute (0–59)')}</>}
 {number('minimum','Minimum uptime (1–168 h)')}{number('limit','Attempts per 24h (1–6)')}{number('warn','Warning MiB (64+)')}{number('critical','Critical MiB (> warning)')}{number('sustained','Sustained minutes (5–180)')}</div>
 <div className="fleet-options">{toggle('memory','Restart on sustained critical bot RSS')}{toggle('recover','Recover unexpected bot exits with backoff')}{toggle('paused','Pause automated actions and notifications')}{toggle('backup','Daily database backup at 03:00 · stops at 7 snapshots or 1 GiB')}{toggle('notify','DM the configured Discord owner on pressure and recovery · one hour cooldown')}</div>
 {cfg.notify&&<div className="fleet-fields">{number('quiet_start','Quiet from hour')}{number('quiet_end','Until hour')}</div>}
 <p className="muted">Saving resets the countdown and sustained timers. Collect a week of normal usage before enabling memory restarts. Skipping a pressure or recovery trigger snoozes it for an hour. Notifications require a connected bot.</p>
 <div className="controls">{btn('settings','Save policy')}<button className="subtle" onClick={()=>set(null)}>Discard edits</button></div></section>
 <p role="status">{msg}</p>
 <section className="panel"><h2>Storage and retention</h2><Facts data={{'History on disk':fmt(status.storage?.physical_bytes==null?undefined:status.storage.physical_bytes/1048576,' MiB'),'Events':'72 hours','Resource samples':'1 min · 7 days','Long history':'5 min · 30 days / 1 h · 90 days','Maintenance':'180 days or 2,000 events','Service logs':'5 MiB × 3 per service'}}/><div className="controls"><button className="subtle" onClick={()=>go('Backups')}>Database snapshots</button><button className="subtle" onClick={()=>go('Logs')}>Inspect logs</button></div></section>
 <section className="panel"><h2>Release and deployment</h2><Facts data={{'Panel at launch':status.versions?.running.runtime_id,'On disk':status.versions?.disk.runtime_id,'Disk assets':status.versions?.disk.asset_version,'Bot at startup':status.services.bot?.heartbeat?.version?.asset_version,'Activity at startup':status.services.activity?.heartbeat?.version?.asset_version,'Owner notification':status.services.bot?.heartbeat?.notification}}/>
 <p>Check the current bundle against its manifest. Restart affected services manually after reviewing a deployment.</p>{btn('release','Verify asset checksums')}
 {check&&<><p>{check.files} files · {check.version} · checked {date(check.at)} · retained sections {check.retained.join(', ')||'none'}</p><h3>Top-level entries</h3><Facts data={check.sections}/></>}</section>
 <section className="panel"><h2>Maintenance history</h2>{!m.events.length&&<p>No automatic actions recorded.</p>}{m.events.map((e:any,i:number)=><details key={i}><summary>{date(e.at)} · {e.reason} · {e.result} {e.elapsed!=null&&fmt(e.elapsed,' s to check readiness')}</summary><Facts data={e.before||e.after||{}}/></details>)}</section></>
}
