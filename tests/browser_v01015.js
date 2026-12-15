import {createServer} from 'node:http';
import {spawn,spawnSync} from 'node:child_process';
import {readFileSync,writeFileSync,mkdirSync,mkdtempSync,existsSync} from 'node:fs';
import {resolve,join,extname} from 'node:path';
import assert from 'node:assert/strict';
const evidence=resolve('tests/evidence-v0.10.15');
const profile=mkdtempSync(resolve('tests/.tmp/chrome-v01015-'));
const tasks=['completed','running','failed','missing','queued'].map((status,i)=>({id:String(i+1).repeat(32),url:`https://vimeo.com/${10001+i}`,status,message:'Fixture status; no real downloads',files:status==='completed'?['C:\\legacy\\id-folder\\A long cinematic reference film.mp4']:[],created_at:0,phase:'downloading',percent:42,speed_bps:1048576}));
const items=Array.from({length:6},(_,i)=>({id:i+1,url:`https://vimeo.com/${10001+i}`,source:'vimeo',title:i?'A cinematic study of light and motion — reference '+(i+1):'Long title for a cinematic composition and visual storytelling reference',author:'Offline QA fixture',thumbnail_url:null,duration:90,verified:true,notes:i%2?'Existing multiline note\nPreserved note behavior':'',tags:['QA'],folder_id:null,created_at:`2026-01-0${6-i}`,updated_at:'2026-01-01',download:tasks[i],downloaded:i===0}));
const settings={glow_enabled:true,reduced_motion:false,download_quality:'best',subtitle_mode:'none',subtitle_languages:'',download_directory:'',report_directory:''};
const posts=[];const requests=[];
const server=createServer((req,res)=>{
 const path=new URL(req.url,'http://localhost').pathname;requests.push(path);
 res.setHeader('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'");
 if(path.startsWith('/api/')){
  res.setHeader('Content-Type','application/json');let data;
  if(req.method==='POST'){posts.push({path,method:req.method});data={ok:true};}
  else data=path==='/api/health'?{ok:true,app:'FrameTrace',version:'0.10.15',capabilities:{}}:path==='/api/settings'?{settings,defaults:settings,capabilities:{}}:path==='/api/downloads'?{tasks}:path==='/api/folders'?{items:[],total:0,unclassified:6}:path==='/api/tags'?{tags:[]}:path==='/api/discover'?{status:'results',items,message:'Offline fixtures only'}:{items,total:6,filtered:6};
  res.end(JSON.stringify(data));return;
 }
 const file=path==='/'?'index.html':path.slice(1);
 if(!/^(index\.html|assets\/[\w.-]+)$/.test(file)){res.writeHead(404);res.end();return;}
 res.setHeader('Content-Type',extname(file)==='.js'?'text/javascript':extname(file)==='.css'?'text/css':'text/html');res.end(readFileSync(resolve('frontend/dist',file)));
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const url=`http://127.0.0.1:${server.address().port}`;
let chrome,ws,seq=0;const pending=new Map();const report={profile,url,images:[],probes:[],posts,requests};
const save=()=>writeFileSync(join(evidence,'browser.json'),JSON.stringify(report,null,2));
const delay=ms=>new Promise(r=>setTimeout(r,ms));
try{
 chrome=spawn('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',['--headless=new',`--user-data-dir=${profile}`,'--remote-debugging-port=0','--remote-debugging-address=127.0.0.1','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-default-apps','--metrics-recording-only','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1','about:blank'],{windowsHide:true,stdio:['ignore','ignore','pipe']});
 report.pid=chrome.pid;save();console.log('Chrome PID',chrome.pid);let stderr='';chrome.stderr.on('data',b=>stderr+=b);chrome.on('error',e=>{stderr+=e.message;});
 for(let i=0;i<100&&!existsSync(join(profile,'DevToolsActivePort'));i++)await delay(100);
 if(!existsSync(join(profile,'DevToolsActivePort')))throw Error('Chrome DevToolsActivePort unavailable: '+stderr);
 const port=readFileSync(join(profile,'DevToolsActivePort'),'utf8').split('\n')[0];
 const targets=await (await fetch(`http://127.0.0.1:${port}/json/list`,{signal:AbortSignal.timeout(5000)})).json();
 ws=new WebSocket(targets[0].webSocketDebuggerUrl);await new Promise((r,j)=>{ws.onopen=r;ws.onerror=j;});
 ws.onmessage=event=>{const m=JSON.parse(event.data);if(m.id){const p=pending.get(m.id);pending.delete(m.id);m.error?p.reject(Error(JSON.stringify(m.error))):p.resolve(m.result);}};
 const cdp=(method,params={})=>new Promise((resolve,reject)=>{report.lastCommand=method;save();const timeout=setTimeout(()=>reject(Error('CDP timeout: '+method)),10000);const id=++seq;pending.set(id,{resolve:v=>{clearTimeout(timeout);resolve(v);},reject:e=>{clearTimeout(timeout);reject(e);}});ws.send(JSON.stringify({id,method,params}));});
 const evaluate=async expression=>{const v=await cdp('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(v.exceptionDetails)throw Error(JSON.stringify(v.exceptionDetails));return v.result.value;};
 const waitFor=async expression=>{for(let i=0;i<100;i++){if(await evaluate(expression))return;await delay(50);}throw Error('Timed out: '+expression);};
 await cdp('Page.enable');
 for(const [width,height] of [[1440,900],[960,900],[390,844]]){
  await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});
  await cdp('Page.navigate',{url:url+'/#/library'});await waitFor('document.querySelectorAll(".ft-video-card").length===6');
  await evaluate('document.querySelector(".ft-downloaded-menu").open=true');
  await delay(150);
  const probe=await evaluate(`(()=>{const cards=[...document.querySelectorAll('.ft-video-card')];const rect=e=>{const r=e.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}};const m=document.querySelector('.ft-download-options-menu');const mr=m.getBoundingClientRect();return {width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,columns:getComputedStyle(document.querySelector('.ft-video-grid')).gridTemplateColumns,cardRects:cards.map(rect),footers:cards.map(c=>[...c.querySelector('.ft-card-actions').children].map(e=>({ ...rect(e),border:getComputedStyle(e).borderLeftWidth,borderStyle:getComputedStyle(e).borderLeftStyle,borderColor:getComputedStyle(e).borderLeftColor}))),menu:{...rect(m),visible:m.contains(document.elementFromPoint(mr.x+10,mr.y+10))},coverRatio:cards[0].querySelector('.ft-video-cover').getBoundingClientRect().width/cards[0].querySelector('.ft-video-cover').getBoundingClientRect().height}})()`);
  report.probes.push(probe);
  const capture=async name=>{const shot=await cdp('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});writeFileSync(join(evidence,name),Buffer.from(shot.data,'base64'));report.images.push(name);};
  await capture(`library-${width}x${height}.png`);
  await evaluate('document.querySelector(".ft-downloaded-menu").open=false;document.querySelector(".ft-download-toggle").click()');
  await waitFor('document.querySelectorAll(".ft-task-row").length===5');
  probe.tasks=await evaluate(`([...document.querySelectorAll('.ft-task-row')].map(e=>{const a=e.querySelector('.ft-task-actions').getBoundingClientRect(),t=e.querySelector('.ft-task-identity').getBoundingClientRect();return {status:e.dataset.status,title:e.querySelector('strong').textContent,separate:t.right<=a.left,buttons:e.querySelectorAll('button').length}}))`);
  await capture(`tasks-${width}x${height}.png`);
  assert.equal(probe.overflow,false);assert.ok(probe.menu.visible);
  for(const slots of probe.footers){assert.equal(slots.length,3);assert.ok(Math.max(...slots.map(s=>s.width))-Math.min(...slots.map(s=>s.width))<1);assert.deepEqual(slots.map(s=>s.border),['0px','1px','1px']);assert.ok(slots.every(s=>s.height>=44));}
  assert.ok(probe.tasks.every(t=>t.separate));
 }
 await evaluate(`document.querySelector('.ft-task-row[data-status="completed"] button[aria-label="打开文件"]').click();document.querySelector('.ft-task-row[data-status="completed"] button[aria-label="打开所在文件夹"]').click()`);
 await delay(100);assert.equal(posts.length,2);assert.ok(posts.every(p=>p.method==='POST'&&/\/open-(file|folder)$/.test(p.path)));
 await evaluate(`document.querySelector('.ft-task-row[data-status="completed"] button[aria-label^="从任务列表"]').click()`);
 await waitFor('document.querySelectorAll(".ft-task-row").length===4');
 await cdp('Page.reload');await waitFor('document.querySelectorAll(".ft-video-card").length===6');
 await evaluate('document.querySelector(".ft-download-toggle").click()');await waitFor('document.querySelectorAll(".ft-task-row").length===4');
 assert.ok(await evaluate('!!document.querySelector(".ft-downloaded-menu")'));report.dismissPersistsAndCardUnchanged=true;
 await cdp('Page.navigate',{url:url+'/#/discover'});await waitFor('!!document.querySelector(".ft-provider-chips")');
 await evaluate(`const input=document.querySelector('.ft-search input');Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,'fixture');input.dispatchEvent(new Event('input',{bubbles:true}));`);
 await evaluate(`document.querySelector('.ft-search').dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}))`);
 await waitFor('document.querySelectorAll(".ft-video-card").length===6');
 for(const [width,height] of [[1440,900],[960,900],[390,844]]){await cdp('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false});await delay(100);const shot=await cdp('Page.captureScreenshot',{format:'png'});const name=`discover-${width}x${height}.png`;writeFileSync(join(evidence,name),Buffer.from(shot.data,'base64'));report.images.push(name);report.probes.push(await evaluate(`({view:'discover',width:innerWidth,columns:getComputedStyle(document.querySelector('.ft-video-grid')).gridTemplateColumns,overflow:document.documentElement.scrollWidth>innerWidth})`));}
 report.passed=true;
 await cdp('Browser.close').catch(()=>{});
}catch(e){report.passed=false;report.error=e.stack || String(e);process.exitCode=1;}
finally{
 save();if(ws)ws.close();
 if(chrome&&chrome.exitCode===null){await delay(300);if(chrome.exitCode===null)spawnSync('taskkill',['/PID',String(chrome.pid),'/T','/F'],{windowsHide:true,timeout:5000});}
 await delay(100);report.browserExited=chrome?.exitCode!==null;
 server.closeAllConnections();await new Promise(r=>server.close(r));report.serverClosed=true;
 writeFileSync(join(evidence,'browser.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}
