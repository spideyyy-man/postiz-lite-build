import fs from 'node:fs';
import path from 'node:path';
import {spawn} from 'node:child_process';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createRequire} from 'node:module';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../..');
const require=createRequire(path.join(root,'package.json'));
export function runtimePlan(env,base=root,resolveNext=()=>require.resolve('next/dist/bin/next')){
 if(env.CONTENT_OS_LITE_RUNTIME!=='true')throw Error('Explicit Lite runtime opt-in required.');
 if(env.CONTENT_OS_LITE_SCHEMA_READY!=='true')throw Error('Initialize and verify a fresh isolated database separately.');
 const mode=env.CONTENT_OS_LITE_MODE||'headless';
 if(!['headless','full'].includes(mode))throw Error('Unsupported runtime profile.');
 for(const key of ['DATABASE_URL','REDIS_URL','TEMPORAL_ADDRESS','JWT_SECRET','MAIN_URL','FRONTEND_URL','NEXT_PUBLIC_BACKEND_URL']){
  if(!env[key])throw Error('Missing runtime setting: '+key);
 }
 if(env.CONTENT_OS_LITE!=='true'||!env.CONTENT_OS_LITE_QUEUES)throw Error('Explicit worker allowlist required.');
 const specs=['backend','orchestrator'].map(name=>({
  name,cmd:process.execPath,cwd:path.join(base,'apps',name),
  args:['--experimental-require-module',path.join(base,'apps',name,'dist','apps',name,'src','main.js')],
  required:path.join(base,'apps',name,'dist','apps',name,'src','main.js')
 }));
 if(mode==='full'){
  const next=resolveNext();
  specs.push({name:'frontend',cmd:process.execPath,cwd:path.join(base,'apps','frontend'),args:[next,'start','-p','4200'],required:path.join(base,'apps','frontend','.next','BUILD_ID')});
 }
 const config=path.join(base,'var','content-os-lite','nginx.'+mode+'.conf');
 specs.push({name:'nginx',cmd:'nginx',cwd:base,args:['-c',config,'-g','daemon off;'],required:config});
 return {mode,specs};
}
export function supervise(specs,{spawnChild=spawn,env=process.env,onFailure=()=>{},graceMs=10000}={}){
 const children=new Map();let stopping=false,timer;
 const done=new Promise(resolve=>{
  function finish(){if(!children.size){clearTimeout(timer);resolve();}}
  function stop(){if(stopping)return;stopping=true;
   for(const child of children.values()){try{child.kill('SIGTERM')}catch{}}
   if(children.size){timer=setTimeout(()=>{for(const child of children.values()){try{child.kill('SIGKILL')}catch{}}},graceMs);timer.unref?.()}
   finish();
  }
  function failed(name){if(!stopping){onFailure(name);stop()}}
  for(const spec of specs){
   if(stopping)break;
   try{
    const child=spawnChild(spec.cmd,spec.args,{cwd:spec.cwd,env,stdio:'inherit',shell:false});
    children.set(spec.name,child);
    const ended=()=>{children.delete(spec.name);failed(spec.name);finish()};
    child.once('error',ended);child.once('exit',ended);
   }catch{failed(spec.name)}
  }
  process.once('SIGTERM',stop);process.once('SIGINT',stop);
  finish();
 });
 return done;
}
async function main(){
 if(process.platform!=='linux')throw Error('Lite runtime targets the Linux container only.');
 const plan=runtimePlan(process.env);
 for(const spec of plan.specs)if(!fs.existsSync(spec.required))throw Error('Missing built entry/config: '+spec.name);
 console.log('Content OS Lite profile: '+plan.mode+'; processes: '+plan.specs.map(s=>s.name).join(','));
 await supervise(plan.specs,{onFailure:name=>{console.error('Required process stopped: '+name);process.exitCode=1}});
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href)main().catch(e=>{console.error(e.message);process.exitCode=1});
