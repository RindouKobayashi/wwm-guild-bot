/* Browser smoke for the built Control Panel, using loopback fixtures only. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {once} = require('node:events');
const toolkit = path.resolve(__dirname, '../../../WWM-Toolkit');
const {chromium} = require(process.env.WWM_PLAYWRIGHT || path.join(toolkit,'runtime/reverse-engineering/rea/node_modules/playwright-core'));
const root = path.resolve(__dirname,'../public');
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII=','base64');
const seen = [];
const actors = [
  {avatar:'97-female',portrait_animated:true,animation_pending:false},
  {avatar:'1063-female',portrait_animated:false,animation_pending:true},
].map(a=>({...a,backgrounds:['default','black'],borders:['100014','100021'].map(id=>({id,actions:['vx_in','vx_out','vx_dati_in']}))}));
const server = http.createServer(async (req,res)=>{
  const url = new URL(req.url,'http://localhost');
  const json = payload=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(payload));};
  if(url.pathname==='/api/status') return json({environment:'test',hostname:'fixture',host_label:'Fixture',
    csrf:'fixture',sampled_at:Date.now()/1000,services:{},host:{memory_percent:25,memory_total:1,memory_used:1},operations:[]});
  if(url.pathname==='/api/avatars/status') return json({installed:true,transfer:{},bot:{ready:true,previews:2,busy:0,disk:0,memory:0,counts:{},popular:[]}});
  if(url.pathname==='/api/avatars/catalog') return json({actors});
  if(url.pathname==='/api/events'){res.setHeader('Content-Type','text/event-stream');return res.end(': test fixture\n\n');}
  if(url.pathname==='/api/avatars/manage'&&req.method==='POST'){
    assert.equal(req.headers['x-csrf-token'],'fixture');
    let data='';for await(const c of req)data+=c;
    seen.push(JSON.parse(data));return json({key:'fixture',pending:false,cached:true});
  }
  if(/^\/api\/avatars\/(preview|image)\//.test(url.pathname)){res.setHeader('Content-Type','image/png');return res.end(png);}
  if(url.pathname.startsWith('/api/')){res.statusCode=404;return json({error:'Not in isolated fixture'});}
  const file=path.resolve(root,'.'+(url.pathname==='/'?'/index.html':url.pathname));
  if(!file.startsWith(root+path.sep)||!fs.existsSync(file)){res.statusCode=404;return res.end();}
  res.setHeader('Content-Type',{'.html':'text/html','.js':'application/javascript','.css':'text/css'}[path.extname(file)]||'application/octet-stream');
  res.end(fs.readFileSync(file));
});
(async()=>{
 let browser;
 try {
   server.listen(0,'127.0.0.1');await once(server,'listening');
   browser=await chromium.launch({headless:true,executablePath:process.env.WWM_CHROME || path.join(toolkit,'runtime/browser/chrome.exe')});
   const page=await browser.newPage();
   const errors=[];page.on('pageerror',e=>errors.push(e.message));
   const origin='http://127.0.0.1:'+server.address().port;
   await page.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort());
   await page.goto(origin+'/?page=Avatars');
   const card=page.locator('.av-work article').nth(1);
   const border=card.locator('label').filter({hasText:/^Border/}).locator('select');
   const playback=card.locator('label').filter({hasText:/^Playback/}).locator('select');
   await playback.selectOption('vx_out');
   await border.selectOption('0');
   assert.equal(await playback.inputValue(),'play');
   assert.deepEqual(await playback.locator('option').evaluateAll(opts=>opts.map(o=>o.value)),['play','still']);
   const build=card.getByRole('button',{name:'Build WebP',exact:true});
   const post=async (actor,id,mode)=> {
     const reply=page.waitForResponse(r=>r.url().endsWith('/api/avatars/manage')&&r.ok());
     await build.click();await reply;
     await card.getByRole('link',{name:'Download WebP'}).waitFor();
     assert.deepEqual(seen.at(-1).spec,{actor,background:'default',border:id,mode,size:128});
   };
   await post('97-female','0','play');
   await page.getByRole('button',{name:/1063-female/}).click();
   await border.selectOption('100021');await playback.selectOption('vx_dati_in');
   await post('1063-female','100021','vx_dati_in');
   assert.deepEqual(errors,[]);
   console.log('Built UI passed: incompatible border action cleared, borderless build, and pending portrait border-effect build.');
 }finally{
   await browser?.close();server.close();
 }
})().catch(e=>{console.error(e);process.exitCode=1});
