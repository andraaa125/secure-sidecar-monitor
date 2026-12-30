"use strict";
const $ = id => document.getElementById(id);
const valid = n => typeof n === "number" && Number.isFinite(n);
const ts = v => Date.parse(v || "");
const clock = v => Number.isFinite(ts(v)) ? new Date(v).toLocaleTimeString() : "—";
const mib = v => valid(v) ? (v/1048576).toFixed(1) : "—";
const pct = v => valid(v) ? v.toFixed(1)+"%" : "—";
const number = v => valid(v) ? Number(v.toFixed(1)).toLocaleString() : "—";
const age = t => Math.max(0, Math.floor((Date.now()-ts(t))/1000));
function set(id, text, tone="") { const node=$(id); node.textContent=text; node.className=({banner:"banner",runProof:"proof"}[id]||"")+(tone?" "+tone:""); }
function make(tag, text, cls="") { const n=document.createElement(tag); n.textContent=text; n.className=cls; return n; }
const names = {CONTAINER_OOM:"Container ran out of memory",SERVICE_CRASH:"Service process crashed",SERVICE_UNAVAILABLE:"Service unavailable",SERVICE_UNREACHABLE:"Service unreachable",SERVICE_UNRESPONSIVE:"Service stopped responding",SERVICE_TIMEOUT:"Health request timed out",SERVICE_UNHEALTHY:"Service unhealthy",SILENT_STALL:"Request stopped making progress",CONTAINER_RESTART:"Container restarted or replaced",GPU_OOM:"GPU memory error",CUDA_ERROR:"CUDA error",HOST_OOM:"Host memory error (simulated)"};
const descriptions = {CONTAINER_OOM:"Docker killed the process after it exceeded its memory limit.",SERVICE_CRASH:"The service process exited unexpectedly.",SERVICE_UNAVAILABLE:"The server returned an unavailable response.",SERVICE_UNREACHABLE:"The monitor could not reach the health endpoint.",SILENT_STALL:"An active request made no generation progress for the configured threshold.",CONTAINER_RESTART:"Docker reported a lifecycle change; this can be intentional.",GPU_OOM:"Application log signal; no GPU usage was measured.",CUDA_ERROR:"Application log signal; no GPU usage was measured.",HOST_OOM:"Synthetic host memory signal; physical host memory was not exhausted."};
const deliveries = {DELIVERED:["Accepted","good"],QUEUED:["Queued","warn"],TRANSIENT_FAILURE:["Retrying","warn"],DISABLED:["Off","neutral"],NOT_REQUESTED:["Not requested","neutral"],QUEUE_FULL:["Queue full","bad"],CHANNEL_DISABLED:["Off","neutral"],STOPPED:["Stopped","bad"],PERMANENT_FAILURE:["Failed","bad"],RETRY_EXHAUSTED:["Failed","bad"],UNDELIVERED_SHUTDOWN:["Not sent","bad"]};
let model=null, token="", pending=false, loading=false, feedback="", historyKey="", runKey="", connected=false;
let draftStall=null, lastActiveStall=null, memoryThreshold=80;
let chatPending=false, chatStarted=null, chatEnded=null, lastChat=null;
const plans={
 container_oom:["Allocate RAM in a verified 64 MiB container.","Memory climbs, then Docker stops the process. A gap means no running container.","Replace the limited container with the normal 256 MiB target and verify a request."],
 crash:["Stop the actual service process.","In-flight chat may fail, HTTP heartbeat goes red and Docker confirms the exit.","Start the stopped target; verify health and generation."],
 silent_stall:["Arm the stall, then send a message in the chat above.","One active request, zero output progress, elapsed no-progress time and HTTP 200.","Clear the stall; the stuck request ends and a fresh generation probe verifies service."],
 unavailable:["Make the mock service refuse requests.","A chat receives HTTP 503; health checks also fail while RAM may stay normal.","Clear the fault and verify HTTP 200 and a successful request."],
 unresponsive:["Delay the mock health and chat responses.","Observe health probe timeouts and a chat that waits, then returns a timeout.","Remove the delay and verify the serving path."],
 restart:["Restart the same Docker container.","Same container ID, new start timestamp; requests in progress may be interrupted.","Verify the restarted service without restarting again."],
 recreate:["Replace the target Docker container.","New container ID; a request in flight may disconnect.","Verify the replacement starts and can serve requests."],
 host_oom:["Inject a simulated host memory failure signal.","Actual mock chat HTTP 500 and HOST_OOM alert; host RAM is not stressed.","Clear the simulated error and verify generation."],
 gpu_oom:["Inject a simulated GPU memory error.","Actual mock chat HTTP 500 and GPU_OOM alert; no real VRAM measurement.","Clear the simulated error and verify generation."],
 cuda_error:["Inject a simulated GPU computation error.","Actual mock chat HTTP 500 and CUDA_ERROR alert; no real CUDA execution.","Clear the simulated error and verify generation."]
};
try{const saved=Number(localStorage.getItem("ssm_ram_warning"));if(Number.isInteger(saved)&&saved>=50&&saved<=95)memoryThreshold=saved;}catch(e){}

function delivery(s) { return deliveries[s] || ["Unknown","neutral"]; }
function canvasContext(id) {
  const c=$(id), r=c.getBoundingClientRect(), dpr=Math.min(window.devicePixelRatio || 1,2);
  const w=Math.max(1,Math.floor(r.width)), h=Math.max(1,Math.floor(r.height));
  if(c.width!==Math.round(w*dpr)||c.height!==Math.round(h*dpr)){c.width=Math.round(w*dpr);c.height=Math.round(h*dpr);}
  const ctx=c.getContext("2d"); ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,w,h);
  return {ctx,w,h};
}
function chronological(points) { return points.filter(p=>Number.isFinite(p.t)).sort((a,b)=>a.t-b.t); }
function regularSeries(points, selector) {
 return points.map(p=>({t:ts(p.t),v:p.target?.status==="running"?selector(p):null,id:p.target?.id||null}));
}
function ramSeries(points, oom) {
  // Preserve actual measured samples, not an interpolation to 100%.
  // cgroup samples include cache; normal Docker readings are working set.
  const haveCgroup=oom?.samples?.length>0;
  let series=regularSeries(points,p=>p.target_stats?.memory_pct);
  if(haveCgroup){
    series=series.filter(p=>p.id!==oom.id);
    for(const s of oom.samples) series.push({t:ts(s.t),v:s.pct,id:oom.id});
  }
  if(oom?.confirmed) series.push({t:ts(oom.observed_at),v:null,id:oom.id});
  return chronological(series);
}
function rateSeries(points){
 let previous=null;
 return points.map(p=>{
   const t=ts(p.t),id=p.target?.id?p.target.id+':'+(p.target.started_at||''):null,v=p.target?.status==="running"?p.metrics?.tokens:null;
   let rate=null;
   if(previous&&valid(v)&&valid(previous.count)&&id===previous.id&&t>previous.t&&t-previous.t<=4000&&v>=previous.count)rate=(v-previous.count)*1000/(t-previous.t);
   previous=valid(v)&&id?{t,id,count:v}:null;
   return {t,v:rate,id};
 });
}
function observedStall(points,test){
 let previous=null, start=null, longest=null;
 const from=ts(test?.chat_submitted_at||test?.started_at),end=ts(test?.restored_at||test?.finished_at)||Infinity;
 for(const p of points){
   const t=ts(p.t);if(t<from||t>end)continue;
   const m=p.metrics,id=p.target?.id?p.target.id+':'+(p.target.started_at||''):null;
   if(p.target?.status!=="running"||!valid(m?.running)||m.running<=0||!valid(m.tokens)){
     previous=null;start=null;continue;
   }
   if(!previous||previous.id!==id||t-previous.t>4000||m.tokens!==previous.tokens){start=t;}
   longest=Math.max(longest??0,(t-start)/1000);
   previous={t,id,tokens:m.tokens};
 }
 return longest;
}
function observedFault(test,heartbeats,oom){
 if(!test)return NaN;
 if(test.action==="container_oom"&&oom?.confirmed)return ts(oom.observed_at);
 if(["crash","unavailable","unresponsive"].includes(test.action)){
   const begin=ts(test.started_at),end=ts(test.restored_at||test.finished_at)||Infinity;
   const bad=heartbeats.find(h=>ts(h.t)>=begin&&ts(h.t)<=end&&(h.state==="timeout"||h.state==="unreachable"||valid(h.code)&&h.code!==200));
   if(bad)return ts(bad.t);
 }
 return ts(test.fault_at);
}
function lastHealthyCode(hb, fresh){
 return fresh?(hb.code?"HTTP "+hb.code:hb.state==="timeout"?"Timed out":"No response"):"No fresh sample";
}
function stage(id,text,tone){set(id+"Text",text);$(id).className="stage "+(tone||"neutral");}
function signal(side,label,value,detail,tone=""){
 set("signal"+side+"Label",label);set("signal"+side,value,tone);set("signal"+side+"Detail",detail);
}
function testVisual(test,act,ctx){
 const {points,metricPoints=points,heartbeats,oom,ram,stats,metrics,beatFresh,hb,target}=ctx;
 const policy=model.policy||{},threshold=test?.stall_threshold_seconds||policy.active_seconds||30;
 $("runEvidence").hidden=!test;$("runDetails").hidden=!test;
 $("signalProgressWrap").hidden=true;
 const focus=!test?"ram":test.simulated?"hardware":test.action==="silent_stall"?"stall":test.action==="container_oom"?"ram":"http";
 $("measurements").dataset.focus=focus;
 if(!test)return;
 const alert=test.alert_id?model.timeline.find(x=>x.alert_id===test.alert_id):null;
 const finished=!!test.finished_at, recovered=!!test.restored_at;
 const plan=plans[test.action]||["Recover target","Health check and generation","Verify service"];
 set("planEffect",plan[0]);set("planWatch",plan[1]);set("planRecovery",plan[2]);
 stage("stageTrigger",clock(test.started_at),"good");
 stage("stageFault",alert?clock(alert.timestamp)+" · "+(names[alert.failure_type]||alert.failure_type):finished?"Not observed":"Waiting",alert?"bad":finished?"warn":"neutral");
 const [email,tone]=delivery(alert?.email_status);stage("stageEmail",alert?email:finished?"No alert":"Waiting",alert?tone:finished?"warn":"neutral");
 stage("stageRecovery",recovered?clock(test.restored_at):test.phase==="recovering"?"In progress":test.recovery_error?"Not verified":"Waiting",recovered?"good":test.recovery_error?"bad":test.phase==="recovering"?"warn":"neutral");
 function bar(value,max,label,warn=false){
   $("signalProgressWrap").hidden=false;const p=$("signalProgress");p.max=max;p.value=Math.min(max,Math.max(0,value));p.className=warn?"warn":"";
   set("signalProgressLabel",label);
 }
 if(test.action==="container_oom"){
   const sample=oom?.samples?.at(-1),peak=oom?.samples?.length?Math.max(...oom.samples.map(x=>x.pct)):null;
   const killed=oom?.confirmed;
   const current=valid(ram)?ram:null;
   signal("Left","Actual memory",killed?(recovered?"Restored":"Stopped"):pct(current),killed?"Docker confirmed memory kill (exit "+oom.exit_code+")":sample?mib(sample.used_bytes)+" of "+mib(sample.limit_bytes)+" MiB allocated":"Memory reading / active container limit",killed&&!recovered?"bad":recovered?"good":valid(current)&&current>=memoryThreshold?"warn":"");
   signal("Right","Recorded peak",pct(peak),peak!==null?"Highest measured test sample; the kernel can kill before an exact 100% sample":"Waiting for cgroup samples",peak!==null&&peak>=memoryThreshold?"warn":"");
   if(valid(peak)||valid(current))bar(killed?(peak||0):(current||0),100,(killed?"Measured peak":"Current measured RAM")+" · warning "+memoryThreshold+"%",(killed?peak:current)>=memoryThreshold);
   set("signalExplanation","The test uses a verified 64 MiB container. RAM rises until Docker kills the process; recovery restores the normal container. A missing reading is a gap, not zero.");
 }else if(test.action==="silent_stall"){
   const stall=observedStall(metricPoints,test);
   if(test.phase==="awaiting_chat"){
     const remaining=Math.max(0,Math.ceil((ts(test.chat_deadline)-Date.now())/1000));
     signal("Left","Test armed","Send a message","Use the live chat above; no request is started automatically","warn");
     signal("Right","Time to send",remaining+" s","The test resets safely if no message is submitted","warn");
     bar(remaining,40,"Submission window · "+remaining+" seconds remaining",true);
     set("signalExplanation","The fault is armed. Send the example question now to create the real stalled request.");
   }else{
     signal("Left",recovered?"Requests now":"Active requests",number(metrics?.running),"A pending request needs progress even when health is HTTP 200",valid(metrics?.running)&&metrics.running>0?"warn":"");
     signal("Right","Observed no-progress duration",valid(stall)?stall.toFixed(1)+" s":"—",valid(stall)?"Longest sampled active interval with unchanged generation count":"Waiting for an active request measurement",test.detected_at?"bad":valid(stall)&&stall>=threshold?"warn":"");
     if(valid(stall))bar(stall,threshold,"Independent monitor threshold: "+threshold+" s · sampled duration",stall>=threshold);
     set("signalExplanation",recovered?"The stalled request ended. You can resend it now; recovery was independently verified.":"A real chat request is held open in mock-vllm. Health can still be HTTP 200, but generation cannot progress.");
   }
 }else if(test.simulated){
   const event=alert?.detection_source?.replaceAll("_"," ")||"Awaiting monitor";
   signal("Left","HTTP heartbeat",lastHealthyCode(hb,beatFresh),"Health can stay available even when generation fails",beatFresh&&hb.code===200?"good":"warn");
   signal("Right","Inference failure check",recovered&&test.generation_failure_verified?"500 → 200":recovered?"Recovered":test.generation_failure_verified?"HTTP 500":"Pending",recovered?"Generation request verified; earlier failure was HTTP 500":test.generation_failure_verified?"Actual response from mock inference":"No successful failure observation yet",recovered?"good":test.generation_failure_verified?"bad":"neutral");
   set("signalExplanation","Simulated "+test.label.replace(" (simulated)","")+" signal. Source: "+event+". The application reports an error and its mock generation endpoint fails. No physical GPU or host exhaustion is claimed; RAM and CPU graphs remain real.");
 }else if(["restart","recreate"].includes(test.action)){
   const life=test.lifecycle;
   signal("Left","Container before",life?life.before.id.slice(0,12):"Waiting",life?"Started "+clock(life.before.started_at):"Inspecting Docker");
   signal("Right","Container after",life?life.after.id.slice(0,12):"Waiting",life?(life.before.id===life.after.id?"Same ID, new start time "+clock(life.after.started_at):"New ID, started "+clock(life.after.started_at)):"Waiting for Docker",life?"good":"neutral");
   set("signalExplanation","A restart preserves the container identity; recreation replaces it. The controller checks Docker's actual ID and start time, and the independent monitor records the event. A fast restart may occur between heartbeat samples.");
 }else{
   const failed=heartbeats.filter(h=>ts(h.t)>=ts(test.started_at)&&ts(h.t)<= (ts(test.restored_at||test.finished_at)||Infinity)&&(h.state==="timeout"||h.state==="unreachable"||valid(h.code)&&h.code!==200));
   signal("Left","Current HTTP",lastHealthyCode(hb,beatFresh),beatFresh&&valid(hb.latency_ms)?hb.latency_ms+" ms response":"No response time available",beatFresh&&hb.code===200?"good":beatFresh?"bad":"neutral");
   const wasCrash=test.action==="crash"&&test.fault_at;
   signal("Right",wasCrash?"Process exit":"Failed health checks",wasCrash?"Exit 1":String(failed.length),wasCrash?"Docker verified nonzero process exit":test.action==="unavailable"?"Expected HTTP 503":test.action==="unresponsive"?"Expected timeout":"Recorded failed local probes",failed.length||wasCrash?"bad":"neutral");
   set("signalExplanation",test.action==="crash"?"The service process really exits. The monitor remains independent; missing CPU and memory samples are expected until the controller starts the service.":test.action==="unavailable"?"The mock health endpoint returns HTTP 503. The process may still run and RAM may remain flat.": "The mock health response is delayed beyond the timeout; the service is running but cannot respond on time. No artificial memory usage is generated.");
 }
}
function range(test, points, heartbeat) {
  const end=Date.now();
  const start=ts(test?.started_at);
  // Keep the entire current/recent test and its recovery in view; continue scrolling live.
  const from=Number.isFinite(start)&&end-start<240000 ? Math.min(start-12000,end-60000) : end-120000;
  return {from,to:end+1000};
}
function chart(id, series, bounds, opts={}) {
  const {ctx,w,h}=canvasContext(id);
  if(w<80||h<50)return;
  const left=37,right=w-12,top=13,bottom=h-23;
  const pts=chronological(series).filter(p=>p.t>=bounds.from&&p.t<=bounds.to);
  const upper=Math.max(opts.max||1,...pts.filter(p=>valid(p.v)).map(p=>p.v));
  const max=opts.fixed?Math.max(opts.max,Math.ceil(upper/25)*25):Math.max(opts.max||1,Math.ceil(upper/(opts.step||1))*(opts.step||1));
  const X=t=>left+(t-bounds.from)/(bounds.to-bounds.from)*(right-left);
  const Y=v=>bottom-v/max*(bottom-top);
  ctx.font="10px Segoe UI, sans-serif";ctx.textAlign="right";ctx.textBaseline="middle";
  const tickCount=opts.integer?Math.min(4,Math.max(1,Math.floor(max))):4;
  for(let i=0;i<=tickCount;i++){
    const v=i*max/tickCount,y=Y(v);ctx.fillStyle="#91a5ba";ctx.fillText(String(Number(v.toFixed(1)))+(opts.unit||""),left-6,y);
    ctx.strokeStyle=i===tickCount&&opts.fixed?"#725967":"#26394c";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();
  }
  ctx.textAlign="center";ctx.textBaseline="top";
  for(let i=0;i<=3;i++){
    const t=bounds.from+(bounds.to-bounds.from)*i/3;
    ctx.fillStyle="#91a5ba";ctx.textAlign=i===0?"left":i===3?"right":"center";ctx.fillText(clock(new Date(t).toISOString()),X(t),bottom+7);
  }
  ctx.save();ctx.beginPath();ctx.rect(left,top,right-left,bottom-top);ctx.clip();
  // Shade real fault-to-recovery interval even if the unavailable container has no samples.
  if(!opts.eventOnly&&Number.isFinite(opts.fault)&&opts.fault<=bounds.to){
    const from=Math.max(bounds.from,opts.fault), end=Math.min(bounds.to,Number.isFinite(opts.recovered)?opts.recovered:bounds.to);
    if(end>from){ctx.fillStyle="#fa829014";ctx.fillRect(X(from),top,X(end)-X(from),bottom-top);}
  }
  function mark(t,color){if(t<bounds.from||t>bounds.to||!Number.isFinite(t))return;ctx.strokeStyle=color;ctx.lineWidth=1.5;ctx.setLineDash([4,3]);ctx.beginPath();ctx.moveTo(X(t),top);ctx.lineTo(X(t),bottom);ctx.stroke();ctx.setLineDash([]);}
  if(valid(opts.threshold)&&opts.threshold>=0&&opts.threshold<=max){
    ctx.strokeStyle="#f5bd71";ctx.lineWidth=1;ctx.setLineDash([6,4]);ctx.beginPath();ctx.moveTo(left,Y(opts.threshold));ctx.lineTo(right,Y(opts.threshold));ctx.stroke();ctx.setLineDash([]);
  }
  mark(opts.fault,opts.eventOnly?"#f5bd71":"#fa8290");mark(opts.detected,"#f5bd71");mark(opts.recovered,"#57d4ae");
  mark(opts.chatStart,"#8ebeff");mark(opts.chatEnd,opts.chatSuccess?"#57d4ae":"#fa8290");
  // Break at missing readings, container replacement or a prolonged sampling gap.
  let previous=null;
  ctx.lineWidth=2;ctx.strokeStyle=opts.color||"#57d4ae";ctx.fillStyle=ctx.strokeStyle;
  for(const p of pts){
    if(!valid(p.v)){previous=null;continue;}
    const x=X(p.t), y=Y(p.v);
    if(previous&&p.id===previous.id&&p.t-previous.t<=11000){
      ctx.beginPath();ctx.moveTo(X(previous.t),Y(previous.v));ctx.lineTo(x,y);ctx.stroke();
    }
    ctx.beginPath();ctx.arc(x,y,1.9,0,Math.PI*2);ctx.fill();previous=p;
  }
  ctx.restore();
  if(!pts.some(p=>valid(p.v))){ctx.textAlign="center";ctx.textBaseline="middle";ctx.fillStyle="#91a5ba";ctx.fillText("No measured data",w/2,h/2);}
}
function heartbeatChart(heartbeats,bounds){
  const {ctx,w,h}=canvasContext("heartbeatChart");if(w<50)return;
  const x=t=>8+(t-bounds.from)/(bounds.to-bounds.from)*(w-16);
  const width=Math.max(1,Math.min(11,(w-16)*1000/(bounds.to-bounds.from)-1));
  ctx.fillStyle="#233346";ctx.fillRect(8,4,w-16,16);
  for(const q of heartbeats){const t=ts(q.t);if(t<bounds.from||t>bounds.to)continue;ctx.fillStyle=q.code===200?"#57d4ae":q.state==="unknown"?"#738599":"#fa8290";ctx.fillRect(x(t),4,width,16);}
  ctx.font="10px Segoe UI, sans-serif";ctx.fillStyle="#91a5ba";ctx.textBaseline="top";ctx.textAlign="left";ctx.fillText(clock(new Date(bounds.from).toISOString()),8,27);ctx.textAlign="right";ctx.fillText(clock(new Date(bounds.to).toISOString()),w-8,27);
}
function renderHistory(){
 const rows=model.timeline.filter(i=>i.kind==="alert"||i.state==="RECOVERED").slice(0,100);
 const key=JSON.stringify(rows);if(key===historyKey)return;historyKey=key;
 const body=$("timeline");body.replaceChildren();
 if(!rows.length){const tr=make("tr",""),td=make("td","No incidents recorded");td.colSpan=4;tr.append(td);body.append(tr);}
 for(const i of rows){
   const tr=make("tr",""), time=make("td",clock(i.timestamp));time.append(make("small",new Date(i.timestamp).toLocaleDateString()));
   const event=make("td","");const alert=i.kind==="alert";
   event.append(make("span",alert?(names[i.failure_type]||i.failure_type):i.label,"event-name"));
   if(alert){event.append(make("small",descriptions[i.failure_type]||i.detection_source.replaceAll("_"," ")));event.title=i.failure_type+" · "+i.detection_source+" · "+i.alert_id;}
   const stat=make("td",alert?i.severity:"Recovered","tag "+(alert?(i.severity==="CRITICAL"?"bad":"warn"):"good"));
   const [label,tone]=delivery(i.email_status);const email=make("td",alert?label:"—","tag "+(alert?tone:"neutral"));
   if(i.email_status==="DELIVERED")email.title="Accepted by the SMTP server";
   tr.append(time,event,stat,email);body.append(tr);
 }
 set("historyCount",model.total+" alerts · "+model.email_accepted+" emails accepted");
}
function renderRun(test,oom,active){
 const alert=test?.alert_id?model.timeline.find(x=>x.alert_id===test.alert_id):null;
 if(!test){
   set("runTitle","Current activity");set("runStatus",active?model.action.message:"Ready for a fault test");
   set("runElapsed","");set("runEmail","");$("runLog").replaceChildren();$("runProof").hidden=true;return;
 }
 set("runTitle",test.label);
 const completed=test.phase==="complete", failed=test.phase==="failed";
 const elapsed=Math.max(0,Math.round(((test.finished_at?ts(test.finished_at):Date.now())-ts(test.started_at))/1000));
 set("runElapsed",elapsed+" s "+(active?"elapsed":"total"));
 set("runStatus",test.detail||model.action.message,failed?"bad":completed?(test.result==="TEST_COMPLETED"?"good":"warn"):"");
 const [emailLabel,emailTone]=delivery(alert?.email_status);set("runEmail",alert?"Email: "+emailLabel:"",emailTone);
 const updates=test.updates||[];const key=JSON.stringify(updates);
 if(key!==runKey){runKey=key;const log=$("runLog");log.replaceChildren();for(const e of updates){const li=make("li","");li.append(make("time",clock(e.t)),make("span",e.message));log.append(li);}log.scrollTop=log.scrollHeight;}
 const evidence=[];
 if(test.simulated){evidence.push("Hardware error was simulated in mock-vllm. No physical RAM or GPU exhaustion occurred.");if(test.generation_failure_verified)evidence.push("Actual generation endpoint returned HTTP 500.");}
 if(test.lifecycle){const {before,after}=test.lifecycle;
   if(before.id===after.id)evidence.push("Docker confirmed restart: same container ID "+after.id.slice(0,12)+", new process start time "+clock(after.started_at)+".");
   else evidence.push("Docker confirmed replacement: "+before.id.slice(0,12)+" → "+after.id.slice(0,12)+".");
 }
 if(oom?.confirmed){const peak=Math.max(0,...oom.samples.filter(s=>valid(s.pct)).map(s=>s.pct));
   evidence.push("Docker stopped the container because it ran out of memory (exit "+oom.exit_code+").");
   if(oom.samples.length)evidence.push("Last recorded peak: "+pct(peak)+". Docker confirmed the later memory kill.");
 }
 if(test.detected_at&&test.fault_at){const delay=(ts(test.detected_at)-ts(test.fault_at))/1000;
   evidence.push(delay>=0?"Alert confirmed "+delay.toFixed(1)+" s after fault/request observation.":"Monitor alert confirmed.");}
 if(test.restored_at)evidence.push("Recovery verified at "+clock(test.restored_at)+": health check and generation request succeeded.");
 $("runProof").hidden=!evidence.length;set("runProof",evidence.join(" "));
}
function render(){
 if(!model)return;
 const {points=[],heartbeats=[],metric_points:metricPoints=points,oom}=model.telemetry;
 const q=points.at(-1),hb=heartbeats.at(-1),test=model.action.test,active=model.action.active;
 const policy=model.policy||{};
 const fresh=connected&&q&&Number.isFinite(ts(q.t))&&age(q.t)<=12;
 const beatFresh=connected&&hb&&age(hb.t)<=4;
 const target=fresh?q.target:null, stats=target?.status==="running"?q.target_stats:null;
 const mq=metricPoints.at(-1),metricFresh=connected&&mq&&age(mq.t)<=4;
 const metrics=metricFresh&&mq.target?.status==="running"?mq.metrics:null;
 const relevantOOM=test?.action==="container_oom"&&oom&&ts(oom.started_at)>=ts(test.started_at)?oom:null;
 const activeOOM=connected&&active==="container_oom"&&relevantOOM&&!relevantOOM.confirmed&&test?.phase!=="recovering";
 const lastCg=activeOOM?relevantOOM.samples.at(-1):null;
 const cgFresh=lastCg&&age(lastCg.t)<=8;
 const ram=activeOOM?(cgFresh?lastCg.pct:target?.id===relevantOOM.id?stats?.memory_pct:null):stats?.memory_pct;
 const stoppedForOOM=active==="container_oom"&&relevantOOM?.confirmed&&test?.phase!=="recovering";
 const stoppedForCrash=active==="crash"&&test?.fault_at&&test?.phase!=="recovering";
 const stoppedForFault=stoppedForOOM||stoppedForCrash;
 const healthy=beatFresh&&hb.code===200&&target?.status==="running"&&model.monitor_online&&model.health==="HEALTHY"&&(!test?.restored_at||ts(q.t)>=ts(test.restored_at));
 const monitorUp=connected&&model.monitor_online&&(!fresh||q.monitor?.status==="running");
 let state="Checking",detail="Waiting for current service and monitor readings",tone="neutral";
 if(!connected){state="Disconnected";detail="Live data is unavailable. Historical graph retained.";tone="bad";}
 else if(policy.busy){state="Applying policy";detail="Only the monitor is being restarted";tone="warn";}
 else if(active==="restore"||active&&test?.phase==="recovering"){state="Recovering";detail=test?.detail||"Restoring target";tone="warn";}
 else if(stoppedForOOM){state="Memory exhausted";detail="Docker stopped the target process";tone="bad";}
 else if(stoppedForCrash){state="Service stopped";detail="Docker confirmed the process exited";tone="bad";}
 else if(target&&["exited","dead"].includes(target.status)){state=target.oom_killed?"Memory exhausted":"Service stopped";detail=target.oom_killed?"Docker killed the process at its RAM limit":"Target process is no longer running";tone="bad";}
 else if(active&&test?.action==="silent_stall"&&test.detected_at){state="Request stalled";detail="Monitor confirmed no progress despite HTTP health";tone="bad";}
 else if(active&&test?.phase==="awaiting_chat"){state="Stall armed";detail="Send a chat message to start the no-progress test";tone="warn";}
 else if(active&&test?.action==="silent_stall"&&metrics?.running>0){state="Request waiting";detail="Watch for generation progress and the stall threshold";tone="warn";}
 else if(beatFresh&&hb.code!==200){state=hb.state==="timeout"?"Unresponsive":"Unavailable";detail=hb.code?"Health endpoint returned HTTP "+hb.code:"Health endpoint did not respond";tone="bad";}
 else if(active&&test?.simulated&&test.generation_failure_verified){state="Simulated fault";detail="Inference failed; simulated hardware signal only";tone="warn";}
 else if(active&&["restart","recreate"].includes(active)&&test?.lifecycle){state="Lifecycle test";detail="Docker change confirmed; verifying the monitor alert";tone="warn";}
 else if(active&&test?.action==="container_oom"&&valid(ram)&&ram>=memoryThreshold){state="Memory pressure";detail="Actual RAM usage is approaching its limit";tone="warn";}
 else if(active){state="Test running";detail=test?.detail||model.action.message;tone="warn";}
 else if(!monitorUp){state="Monitor offline";detail="Independent failure detection is not available";tone="bad";}
 else if(healthy){state="Healthy";detail="Service responding · sidecar monitoring";tone="good";}
 else if(beatFresh&&hb.code===200){state="Checking";detail="HTTP responds; waiting for current container and monitor state";tone="warn";}
 set("health",state,"state "+tone);set("healthDetail",detail);
 set("httpValue",beatFresh?(hb.code?"HTTP "+hb.code:hb.state==="timeout"?"Timed out":"No response"):"—",beatFresh?(hb.code===200?"good":"bad"):"neutral");
 set("httpDetail",beatFresh?(valid(hb.latency_ms)?hb.latency_ms+" ms · "+age(hb.t)+"s ago":age(hb.t)+"s ago"):"Waiting for a fresh heartbeat");
 const containerText=stoppedForOOM?"Stopped (memory)":stoppedForCrash?"Stopped":target?(target.status==="running"?"Running":target.oom_killed?"Stopped (memory)":target.status==="exited"?"Stopped":target.status):"—";
 set("containerValue",containerText,stoppedForFault?"bad":target?(target.status==="running"?"good":target.status==="exited"?"bad":"warn"):"neutral");
 set("containerDetail",stoppedForOOM?"Docker memory kill · exit "+relevantOOM.exit_code:stoppedForCrash?"Process exited · code 1":target?(target.id.slice(0,12)+" · "+(target.status==="exited"?"exit "+target.exit_code:mib(target.limit_bytes)+" MiB limit")):"No fresh container state");
 set("monitorValue",monitorUp?"Online":connected?"Offline":"—",monitorUp?"good":"bad");
 set("monitorDetail",monitorUp&&fresh&&q.monitor_stats?"RAM "+mib(q.monitor_stats.memory_bytes)+" MiB · CPU "+pct(q.monitor_stats.cpu_pct):"Independent detection");
 const engineUp=!!(model.local_ai_enabled&&fresh&&q.local_model?.status==="running");
 set("modelStatus",model.local_ai_enabled?(engineUp?"Qwen2.5 0.5B · local CPU model":"Qwen2.5 · waiting for local model container"):"Launch start-local-dashboard.ps1 to enable real AI",engineUp?"good":"warn");
 set("modelResources",engineUp&&q.local_model_stats?"RAM "+mib(q.local_model_stats.memory_bytes)+" / "+mib(q.local_model_stats.limit_bytes)+" MiB · CPU "+pct(q.local_model_stats.cpu_pct):engineUp?"Waiting for model measurements":"Model offline");
 $("connection").className=connected?"connection live":"connection";
 $("connection").replaceChildren(document.createElement("i"),document.createTextNode(connected?"Live connection":"Disconnected"));
 const channel=model.channels.email;$("emailToggle").checked=channel.enabled;$("emailToggle").disabled=pending||!connected||!channel.configured||policy.busy;
 set("emailState",!channel.configured?"Not configured":channel.enabled?"On":"Off");
 set("ramValue",stoppedForFault?"Stopped":pct(ram),stoppedForFault?"bad":valid(ram)&&ram>=memoryThreshold?"warn":"");
 set("ramDetail",stoppedForFault?"No current RAM reading: the process stopped":activeOOM&&cgFresh?mib(lastCg.used_bytes)+" MiB / "+mib(lastCg.limit_bytes)+" MiB · cgroup":stats?mib(stats.memory_bytes)+" MiB / "+mib(stats.limit_bytes)+" MiB · Docker":"No current reading");
 const rates=rateSeries(metricPoints),rate=metricFresh?rates.at(-1)?.v:null;
 set("cpuValue",stoppedForFault?"—":pct(stats?.cpu_pct));set("requestValue",stoppedForFault?"—":number(metrics?.running));set("tokenValue",stoppedForFault?"—":valid(rate)?rate.toFixed(1)+"/s":"—");
 renderChat({active,test,policy,metrics:stoppedForFault?null:metrics,rate:stoppedForFault?null:rate,metricFresh,mq});
 set("sampleStatus",fresh?"Docker sample "+age(q.t)+"s ago":"Waiting for a fresh Docker sample",fresh?"":"warn");
 set("heartbeatTime",beatFresh?clock(hb.t):"—",beatFresh?"good":"neutral");
 set("ramNote",active&&test?.simulated?"Hardware signal is simulated · RAM remains a real Docker measurement":relevantOOM?.confirmed&&ts(relevantOOM.observed_at)>Date.now()-240000?"64 MiB test · blank interval = stopped or no sample":activeOOM?"64 MiB limit · cgroup RAM · warning "+memoryThreshold+"%":"Actual RAM / container limit · local warning "+memoryThreshold+"%");
 const bounds=range(test,points,heartbeats);
 // OOM marker uses independently observed Docker kill; other tests use monitor alert.
 const fault=observedFault(test,heartbeats,relevantOOM),recovered=ts(test?.restored_at),detected=ts(test?.detected_at);
 const eventOnly=test?.simulated||["restart","recreate"].includes(test?.action);
 const opts={fault,recovered,detected,eventOnly};
 const key=document.querySelector(".fault-key");if(key)key.classList.toggle("event-only",!!eventOnly);
 chart("ramChart",ramSeries(points,oom),bounds,{...opts,max:100,fixed:true,unit:"%",threshold:memoryThreshold});
 chart("cpuChart",regularSeries(points,p=>p.target_stats?.cpu_pct),bounds,{...opts,max:10,step:5,unit:"%",color:"#8ebeff"});
 const workBounds={from:active||test?.started_at&&Date.now()-ts(test.started_at)<120000?bounds.from:Math.max(Date.now()-120000,Math.min(Date.now()-35000,(chatStarted||Date.now())-5000)),to:bounds.to};
 const workOpts={...opts,chatStart:chatStarted,chatEnd:chatEnded,chatSuccess:lastChat?.state==="success"};
 chart("requestChart",metricPoints.map(p=>({t:ts(p.t),v:p.target?.status==="running"?p.metrics?.running:null,id:p.target?.id?p.target.id+":"+ (p.target.started_at||""):null})),workBounds,{...workOpts,max:1,step:1,integer:true,color:"#e7b66b"});
 chart("tokenChart",rates,workBounds,{...workOpts,max:4,step:2,color:"#ad9df6"});
 heartbeatChart(heartbeats,bounds);
 chart("latencyChart",heartbeats.map(h=>({t:ts(h.t),v:h.latency_ms,id:"health"})),bounds,{...opts,max:400,step:200,unit:"",color:"#8ebeff"});
 set("latencyValue",beatFresh&&valid(hb.latency_ms)?hb.latency_ms+" ms":beatFresh?"No response":"—");
 if(policy.active_seconds!==lastActiveStall&&valid(policy.active_seconds)){if(draftStall===null||draftStall===lastActiveStall||policy.active_seconds===draftStall)draftStall=policy.active_seconds;lastActiveStall=policy.active_seconds;}
 const stallValue=draftStall??30;
 $("stallSlider").value=stallValue;set("stallDraft",stallValue+" s");set("stallActive",valid(policy.active_seconds)?policy.active_seconds+" s":"Not confirmed");
 $("stallSlider").disabled=!!active||!!policy.busy||!connected||chatPending||!!model.chat_busy;
 $("applyPolicy").disabled=!!active||!!policy.busy||!connected||pending||chatPending||!!model.chat_busy||stallValue===policy.active_seconds;
 set("policyStatus",policy.message||"Apply restarts the sidecar only. Email will be off afterward.",policy.busy?"warn":"");
 $("ramSlider").value=memoryThreshold;set("ramThresholdValue",memoryThreshold+"%");
 testVisual(test,active,{points,metricPoints,heartbeats,oom:relevantOOM,ram,stats,metrics,beatFresh,hb,target});
 const canTest=connected&&!pending&&!active&&healthy&&!policy.busy;
 for(const b of document.querySelectorAll("[data-action]")){
   if(b.dataset.action==="restore"){b.hidden=!(connected&&!active&&(test?.recovery_error||beatFresh&&hb.code!==200||target?.status==="exited"));b.disabled=pending||!connected||!!active||!!policy.busy;}
   else b.disabled=!canTest||(b.hasAttribute("data-advanced")&&!model.action.advanced)||(b.dataset.action==="silent_stall"&&(!valid(policy.active_seconds)||chatPending||model.chat_busy));
   b.classList.toggle("selected",!!active&&b.dataset.action===active);
 }
 set("controlHint",!model.action.advanced?"Use advanced mode for container OOM, crash, recreation and host OOM tests.":!connected?"Dashboard connection lost.":active?"One fault at a time; recovery runs automatically.":!healthy?"Waiting for a healthy target.":"");
 $("banner").hidden=!(feedback||!connected);set("banner",feedback||"Dashboard disconnected. Reconnecting…");
 renderRun(test,relevantOOM,active);renderHistory();
}
async function request(path,options={},timeoutMs=6000){
 const controller=new AbortController();const timeout=setTimeout(()=>controller.abort(),timeoutMs);
 try{
  const response=await fetch(path,{...options,signal:controller.signal,cache:"no-store",headers:{"Content-Type":"application/json","X-Dashboard-Token":token,...options.headers}});
  if(!response.ok)throw new Error("Request rejected ("+response.status+").");
  return await response.json();
 }finally{clearTimeout(timeout);}
}
async function refresh(){
 if(loading)return;loading=true;
 try{if(!token)token=(await request("/api/session")).token;model=await request("/api/state");connected=true;}
 catch(e){connected=false;token="";}
 finally{loading=false;render();if(!model){$("banner").hidden=false;set("banner","Cannot reach the dashboard. Retrying…");}}
}
async function modify(path,body){
 if(pending)return;pending=true;feedback="";render();
 try{await request(path,{method:"POST",...(body?{body:JSON.stringify(body)}:{})});}
 catch(e){feedback=e.message+" Check live status before trying again.";}
 finally{pending=false;await refresh();render();}
}
function renderChat({active,test,policy,metrics,rate,metricFresh,mq}){
 const canSend=connected&&model.local_ai_enabled&&!policy.busy&&!pending&&!chatPending&&!model.chat_busy&&(active!=="silent_stall"||test?.phase==="awaiting_chat");
 $("chatInput").disabled=!canSend;
 $("chatSend").disabled=!canSend;
 $("chatExample").disabled=!canSend;
 $("chatClear").disabled=chatPending;
 const armed=active==="silent_stall"&&test?.phase==="awaiting_chat";
 let status="Ready to send",badge="Ready",tone="good",working=false;
 if(!connected){status="Dashboard disconnected";badge="Offline";tone="bad";}
 else if(!model.local_ai_enabled){status="Run the local AI launcher first";badge="Model offline";tone="warn";}
 else if(chatPending){
   working=true;badge="Waiting";tone="warn";
   if(active==="silent_stall"&&test?.detected_at){status="Stall confirmed by monitor · waiting for recovery";badge="Stalled";tone="bad";}
   else if(active==="silent_stall"&&metrics?.running>0&&rate===0){status="Request active, generation is stopped";badge="No progress";tone="warn";}
   else if(valid(rate)&&rate>0&&metrics?.running>0){status="Local model is generating a reply";badge="Generating";tone="good";}
   else if(active&&test?.phase==="recovering"){status="Waiting for request to finish during recovery";badge="Recovering";}
   else if(metrics?.running>0){status="Request is being processed";badge="Processing";}
   else{status="Waiting for the local service response";}
 }else if(model.chat_busy){status="Another local chat request is active";badge="Busy";tone="warn";}
 else if(armed){status="Stall armed — send a message now";badge="Armed";tone="warn";}
 else if(active==="silent_stall"){status="Waiting for the stall to arm or recover";badge="Test running";tone="warn";}
 else if(lastChat){status=lastChat.state==="success"?"Request completed successfully":test?.restored_at?chatError(lastChat)+" Retry when ready.":chatError(lastChat);badge=lastChat.state==="success"?"Completed":"Failed";tone=lastChat.state==="success"?"good":"bad";}
 else if(active){status="Try a message while the fault is active";badge="Test running";tone="warn";}
 set("chatStatus",status,tone);
 $("chatBadge").textContent=badge;$("chatBadge").className="chat-badge "+tone+(working?" working":"");
 set("chatElapsed",chatPending&&chatStarted?((Date.now()-chatStarted)/1000).toFixed(1)+" s":lastChat&&valid(lastChat.elapsed_ms)?(lastChat.elapsed_ms/1000).toFixed(1)+" s":"");
 const isActive=valid(metrics?.running)&&metrics.running>0;
 const stalled=isActive&&rate===0&&active==="silent_stall";
 $("requestCard").classList.toggle("active",isActive);$("requestCard").classList.toggle("stalled",stalled);
 $("generationCard").classList.toggle("active",isActive&&valid(rate)&&rate>0);$("generationCard").classList.toggle("stalled",stalled);
 set("metricSample",metricFresh&&metrics?"Metrics "+age(mq.t)+"s ago":"No fresh inference metrics",metricFresh&&metrics?"":"warn");
 set("workloadHint",stalled?"Active request with no generation progress. The sidecar checks the configured threshold.":isActive?"Observed active request. Progress comes from actual streamed output fragments.":active&&test?.phase==="recovering"?"Recovery checks also generate output.":"Idle = 0/s. Recovery checks may briefly increase progress.");
}
function chatError(reply){
 if(reply.state==="http_error"){
  const code=reply.http_status;
  return code===504?"HTTP 504 · request timed out or was retired after a stall.":code===503?"HTTP 503 · service unavailable.":code===500?"HTTP 500 · simulated inference fault.":"HTTP "+code+" · request rejected.";
 }
 if(reply.state==="timeout")return "Request timed out without a reply.";
 if(reply.state==="unreachable")return "Connection lost — the target did not return a response.";
 if(reply.state==="invalid_reply")return "The service returned an invalid response.";
 return "Chat request could not be completed. Check the live service state.";
}
function addChatMessage(role, content, metadata){
 const log=$("chatMessages");
 if(log.firstElementChild?.classList.contains("chat-empty"))log.replaceChildren();
 const message=make("div",content,"message "+role);
 if(metadata)message.append(make("small",metadata));
 log.append(message);
 while(log.children.length>8)log.firstElementChild.remove();
 log.scrollTop=log.scrollHeight;
}
async function submitChat(event){
 event.preventDefault();
 const prompt=$("chatInput").value.trim();
 if(!prompt||prompt.length>500||chatPending||$("chatSend").disabled)return;
 chatPending=true;chatStarted=Date.now();chatEnded=null;lastChat=null;
 addChatMessage("user",prompt);$("chatInput").value="";render();
 try{
   lastChat=await request("/api/chat",{method:"POST",body:JSON.stringify({prompt})},116000);
   if(lastChat.state==="success")addChatMessage("assistant",lastChat.answer,"HTTP 200 · "+lastChat.completion_tokens+" model tokens · "+(lastChat.elapsed_ms/1000).toFixed(1)+" s");
   else addChatMessage("error",chatError(lastChat),valid(lastChat.elapsed_ms)?(lastChat.elapsed_ms/1000).toFixed(1)+" s":"");
 }catch(e){lastChat={state:"rejected",elapsed_ms:Date.now()-chatStarted};addChatMessage("error",chatError(lastChat));}
 finally{chatEnded=Date.now();chatPending=false;await refresh();render();if(!$("chatInput").disabled)$("chatInput").focus();}
}
$("chatForm").addEventListener("submit",submitChat);
$("chatExample").addEventListener("click",()=>{$("chatInput").value="How many fingers does a human have?";$("chatInput").focus();});
$("chatClear").addEventListener("click",()=>{if(chatPending)return;$("chatMessages").replaceChildren(make("p","Send a message to test the local inference service.","chat-empty"));lastChat=null;chatStarted=null;chatEnded=null;render();});
for(const button of document.querySelectorAll("[data-action]"))button.addEventListener("click",()=>modify("/api/actions/"+button.dataset.action));
$("emailToggle").addEventListener("change",()=>modify("/api/channels/email",{enabled:$("emailToggle").checked}));
$("stallSlider").addEventListener("input",()=>{draftStall=Number($("stallSlider").value);set("stallDraft",draftStall+" s");if(model)render();});
$("applyPolicy").addEventListener("click",()=>modify("/api/policy/stall",{stall_seconds:draftStall??30}));
$("ramSlider").addEventListener("input",()=>{memoryThreshold=Number($("ramSlider").value);try{localStorage.setItem("ssm_ram_warning",String(memoryThreshold));}catch(e){}set("ramThresholdValue",memoryThreshold+"%");if(model)render();});
window.addEventListener("resize",()=>{if(model)render();});
refresh();setInterval(refresh,1000);
