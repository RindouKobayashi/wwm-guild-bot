import {useEffect,useMemo,useState} from 'react';
import {resourceFetch} from './refresh';

const botLog='logs/infos.log';
const recordHeader=/^(DEBUG|INFO|WARNING|ERROR|CRITICAL)\s+-\s+\d{4}-\d{2}-\d{2}\s/;
export function filterBotLog(text:string,warningsOnly:boolean,fragment=false){
 const lines=text.split(/\r?\n/);
 if(fragment)lines.shift();
 if(!warningsOnly)return lines.join('\n');
 let include=false;
 return lines.filter(line=>{
  const match=recordHeader.exec(line);
  if(match)include=['WARNING','ERROR','CRITICAL'].includes(match[1]);
  return include;
 }).join('\n');
}

export function BotLogs({csrf}:{csrf:string}){
 const [page,setPage]=useState<{text:string;fragment:boolean;file:{modified:number}}|null>(null);
 const [error,setError]=useState('');
 const [warnings,setWarnings]=useState(false);
 const [following,setFollowing]=useState(true);
 const [refresh,setRefresh]=useState(0);
 useEffect(()=>{
  if(!csrf)return;
  const controller=new AbortController();
  let timer:ReturnType<typeof setTimeout>|undefined;
  let id:string|undefined;
  let ready=false;
  const read=async()=>{
   const flight=new AbortController();
   const abort=()=>flight.abort();
   controller.signal.addEventListener('abort',abort,{once:true});
   const deadline=setTimeout(abort,7000);
   const post=async(path:string,body:object)=>{
    const r=await resourceFetch(path,{method:'POST',signal:flight.signal,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(body)});
    if(!r.ok)throw Error('Could not read the bot log. The file may be missing or rotating.');
    return r.json();
   };
   try{
    if(!ready){
     const context=await resourceFetch('/api/device/context',{signal:flight.signal});
     if(!context.ok)throw Error('Could not open local log access.');
     ready=true;
    }
    if(!id){
     const registry=await post('/api/device/files',{target:'local'});
     id=registry.items.find((item:{kind:string;name:string;id:string})=>item.kind==='log'&&item.name===botLog)?.id;
     if(!id)throw Error('The bot log is not available on this host.');
    }
    const tail=await post('/api/device/files/read',{target:'local',id,tail:true,limit:48*1024,raw:false});
    if(!controller.signal.aborted){setPage(tail);setError('')}
   }catch(e){
    if(!controller.signal.aborted){
     id=undefined;ready=false;setPage(null);
     setError(flight.signal.aborted?'Reading the bot log timed out.':(e as Error).message);
    }
   }finally{
    clearTimeout(deadline);
    controller.signal.removeEventListener('abort',abort);
    if(following&&!controller.signal.aborted)timer=setTimeout(read,10000);
   }
  };
  void read();
  return()=>{controller.abort();clearTimeout(timer)};
 },[csrf,following,refresh]);
 const text=useMemo(()=>page?filterBotLog(page.text,warnings,page.fragment):'',[page,warnings]);
 return <section className="panel">
  <div className="panel-heading"><h2>Discord bot log<span>{botLog}</span></h2></div>
  <p className="muted">Latest 48 KiB from this panel’s host, in the bot’s original format. Sensitive values are masked.</p>
  <div className="toolbar"><label><input type="checkbox" checked={warnings} onChange={e=>setWarnings(e.target.checked)}/> Warnings &amp; errors only</label><label><input type="checkbox" checked={following} onChange={e=>setFollowing(e.target.checked)}/> Refresh every 10 seconds</label><button className="subtle" disabled={!csrf} onClick={()=>setRefresh(v=>v+1)}>Refresh now</button></div>
  {error&&<p role="alert" className="notice warning">{error}</p>}
  {!page&&!error&&<p role="status">{csrf?'Loading the bot log…':'Waiting for the panel connection.'}</p>}
  {page&&<><p className="muted">File last changed: {new Date(page.file.modified*1000).toLocaleString()}</p>{text.trim()?<pre className="log-window" style={{overflow:'auto',whiteSpace:'pre-wrap',overflowWrap:'anywhere'}} aria-label="Discord bot log text">{text}</pre>:<p>{warnings?'No warnings or errors in the loaded tail.':'The bot log is empty.'}</p>}</>}
 </section>;
}
