import {createServer} from 'node:http';
import {spawn,spawnSync} from 'node:child_process';
import {readFileSync,writeFileSync,mkdirSync,mkdtempSync,existsSync} from 'node:fs';
import {resolve,join,extname} from 'node:path';
import assert from 'node:assert/strict';
const evidence=resolve('tests/evidence-v0.10.16');
const profile=mkdtempSync(resolve('tests/.tmp/chrome-v01016-'));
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
  else data=path==='/api/health'?{ok:true,app:'FrameTrace',version:'0.10.16',capabilities:{}}:path==='/api/settings'?{settings,defaults:settings,capabilities:{}}:path==='/api/downloads'?{tasks}:path==='/api/folders'?{items:[],total:0,unclassified:6}:path==='/api/tags'?{tags:[]}:path==='/api/discover'?{status:'results',items,message:'Offline fixtures only'}:{items,total:6,filtered:6};
  res.end(JSON.stringify(data));return;
 }
 const file=path==='/'?'index.html':path.slice(1);
 if(!/^(index\.html|assets\/[\w.-]+)$/.test(file)){res.writeHead(404);res.end();return;}
 res.setHeader('Content-Type',extname(file)==='.js'?'text/javascript':extname(file)==='.css'?'text/css':'text/html');res.end(readFileSync(resolve('frontend/dist',file)));
});
await new Promise(r=>server.listen(0,'127.0.0.1',r));
const url=`http://127.0.0.1:${server.address().port}`;
const report={strategy:'headless CLI screenshot, no CDP',url,profile,requests,posts,attempts:[],images:[],passed:false};
const started=Date.now();
try {
 for(const [width,height] of [[1440,900],[960,900],[390,844]]){
  const output=join(evidence,`library-${width}x${height}.png`);
  const attempt={width,height,output};report.attempts.push(attempt);
  const child=spawn('C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',['--headless=new',`--user-data-dir=${profile}-${width}`,'--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--disable-default-apps','--metrics-recording-only','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',`--window-size=${width},${height}`,`--screenshot=${output}`,'--virtual-time-budget=3000',url+'/#/library'],{windowsHide:true,stdio:['ignore','ignore','pipe']});
  attempt.pid=child.pid;let stderr='';child.stderr.on('data',b=>stderr+=b.toString());
  await new Promise(resolve=>{
   const timer=setTimeout(()=>{attempt.timedOut=true;attempt.exactPidKillRequested=child.kill();child.unref();resolve();},Math.min(9000,Math.max(1,29000-(Date.now()-started))));
   child.once('error',error=>{attempt.error={name:error.name,code:error.code,message:error.message};clearTimeout(timer);resolve();});
   child.once('exit',(code,signal)=>{attempt.exitCode=code;attempt.signal=signal;clearTimeout(timer);resolve();});
  });
  attempt.stderr=stderr;attempt.screenshotExists=existsSync(output);if(attempt.screenshotExists)report.images.push(output);
 }
 report.passed=report.images.length===3 && requests.includes('/api/bookmarks');
 if(!report.passed)report.reason='CLI did not produce all requested screenshots and loaded-library evidence; visual acceptance is not passed.';
} finally {
 server.closeAllConnections();await new Promise(r=>server.close(r));report.serverClosed=true;report.elapsedMs=Date.now()-started;
 writeFileSync(join(evidence,'browser.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
}
