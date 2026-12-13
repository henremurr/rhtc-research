const run=document.getElementById('run'),print=document.getElementById('print');
const status=document.getElementById('status'),asOf=document.getElementById('as-of'),analysis=document.getElementById('analysis');
const download=document.getElementById('download'),history=document.getElementById('history');
let reportId=null;
function setReport(id,data){
  if(!data.analysis)return;
  reportId=id;
  render(data.analysis);
  asOf.hidden=false;
  asOf.textContent='As of '+data.as_of;
  print.disabled=download.disabled=false;
}
function pdfUrl(save){return '/options/api/uncertainty-report/pdf/'+encodeURIComponent(reportId)+(save?'?download=true':'');}
print.onclick=()=>{if(reportId)location.assign(pdfUrl(false));};
download.onclick=()=>{if(reportId)location.assign(pdfUrl(true));};
async function refreshHistory(){
  try{
    const data=await requestJson('/options/api/uncertainty-report/history',{cache:'no-store'});
    history.replaceChildren(new Option('Report history',''));
    for(const report of data.reports)history.add(new Option(report.as_of+(report.partial?' (partial)':''),report.job_id));
    history.value=reportId||'';
  }catch(error){log('Report history: '+error.message);}
}
history.onchange=async()=>{
  if(!history.value)return;
  try{const id=history.value;const data=await requestJson(analysisUrl+'/'+encodeURIComponent(id),{cache:'no-store'});setReport(id,data);if(!run.disabled)status.textContent='Saved report opened. Choose Update analysis to rebuild.';}
  catch(error){status.textContent=error.message;}
};
function render(text){
  const fragment=document.createDocumentFragment();
  let list=null,section=0,subsection=0,detail=0,inDimensions=false; const seenDimensions=new Set();
  function append(tag,value){
    const el=document.createElement(tag);
    value.split(/(\*\*.+?\*\*)/g).forEach(part=>{
      if(part.startsWith('**')&&part.endsWith('**')){const strong=document.createElement('strong');strong.textContent=part.slice(2,-2);el.append(strong);}
      else el.append(part);
    });
    fragment.append(el);
    return el;
  }
  const lines=text.split('\n');
  const listStack=[];
  let nesting=[];
  function listItem(raw){
    const m=raw.match(/^([ \t]*)([-*+]|\d+[.)])\s+(.+)$/);
    if(!m)return;
    const indent=m[1].replace(/\t/g,"    ").length, ordered=/^\d/.test(m[2]);
    while(listStack.length&&indent<listStack.at(-1).indent)listStack.pop();
    if(!listStack.length)listStack.push({indent,ordered,level:0,parent:false,inferred:false});
    else if(indent>listStack.at(-1).indent)listStack.push({indent,ordered,level:listStack.at(-1).level+1,parent:false,inferred:false});
    else if(listStack.at(-1).inferred&&!ordered)listStack.pop();
    else if(ordered&&!listStack.at(-1).ordered&&listStack.at(-1).parent)listStack.push({indent,ordered,level:listStack.at(-1).level+1,parent:false,inferred:true});
    const current=listStack.at(-1);
    current.ordered=ordered;current.parent=!ordered&&m[3].trimEnd().endsWith(":");
    const depth=Math.min(current.level,6),tag=ordered?"ol":"ul";
    nesting.length=Math.min(nesting.length,depth+1);
    let group=nesting[depth];
    if(!group||group.tagName.toLowerCase()!==tag){
      group=document.createElement(tag);
      if(ordered)group.start=parseInt(m[2],10);
      const parent=depth?nesting[depth-1]?.lastElementChild:null;
      (parent||fragment).append(group);nesting[depth]=group;
    }
    const li=document.createElement("li");li.textContent=m[3];
    if(ordered)li.value=parseInt(m[2],10);
    group.append(li);
  }
  function resetLists(){listStack.length=0;nesting=[];}
  function subhead(value){subsection++;detail=0;append('h3',section?section+'.'+subsection+' '+value:value);}
  function minorhead(value){if(section&&subsection){detail++;append('h4',section+'.'+subsection+'.'+detail+' '+value);}else if(section&&!inDimensions)subhead(value);else append('h4',value);}
  function plainHeading(line,pos){
    const following=lines.slice(pos+1,pos+4).find(s=>s.trim())?.trim()||'';
    const words=line.split(/\s+/).length;
    return (pos===0||!lines[pos-1].trim())&&following&&line.length<=140&&words>=3&&words<=20&&/^[A-Z0-9]/.test(line)&&!/[.!?;]$|^(?:https?:\/\/|www\.|\|)/.test(line)&&!/^(?:This|These|Those|There|It|They|We|I|The report|The portfolio|For example)\b/i.test(line)&&!/\b(?:is|are|was|were|has|have|will|should|must|can|could|would|may|might)\b/i.test(line)&&(following.length>line.length||/^(?:\*\*|[A-Z][^:]{2,100}:)/.test(following));
  }
  function colonHeading(line){
    const label=line.match(/^(\*\*[^*]{2,100}\*\*:?|[A-Z][^.!?;:]{2,85}:)\s+(.+)$/);
    if(!label)return null;
    const explicit=label[1].startsWith("**"),rest=label[2];
    if(explicit&&label[1].replace(/:$/,"").replace(/\*\*/g,"").includes(":"))return [label[1].replace(/\*\*/g,""),rest];
    const prefix=label[1].replace(/\*\*/g,"").replace(/:$/,"").trim();
    const boundary=rest.match(/^(.{2,140}?)[.!?]\s+([A-Z0-9].+)$/);
    const verb=/\b(?:is|are|was|were|has|have|will|should|must|can|could|would|may|might)\b/i;
    const question=/^(?:what|why|how|when|where|which|whether)\b/i;
    if(boundary&&boundary[1].split(/\s+/).length<=20&&(question.test(boundary[1])||!verb.test(boundary[1]))&&(/^[a-z]/.test(boundary[1])||question.test(boundary[1])))return [prefix+": "+boundary[1],boundary[2]];
    if(rest.length<=140&&rest.split(/\s+/).length<=20&&!/[.!?]$/.test(rest)&&!verb.test(rest))return [prefix+": "+rest,""];
    return explicit?[prefix+":",rest]:null;
  }
  for(let pos=0;pos<lines.length;pos++){
    const line=lines[pos].trim();
    if(!line){list=null;continue;}
    const heading=line.match(/^(#{1,6})\s+(.+)/);
    const bold=line.match(/^\*\*([^*]{1,120})\*\*:?$/);
    const bullet=line.match(/^([-*+]|\d+[.)])\s+(.+)/);
    if(!bullet)resetLists();
    if(heading&&heading[1].length<=2){if(inDimensions&&seenDimensions.size<7){const names=["Technological","Economic","Monetary","Geopolitical","Energy","Societal","Financial"];append("p","Navigation note: no distinct heading could be located for "+names.filter((_,i)=>!seenDimensions.has(i)).join(", ")+". Original narrative retained.");}inDimensions=/seven dimensions of structural uncertainty/i.test(heading[2]);seenDimensions.clear();}
    if(inDimensions){
      const candidate=line.replace(/\*\*|__/g,"").trim().replace(/^(?:(?:#{1,6}|[-*•])\s+|(?:dimension\s+)?\(?\d+(?:\.\d+)*[.)\]:-]?\s+)+/i,"");
      const aliases=[/^(technolog(?:ical|y)|innovation)/i,/^(economic|macroeconomic|economy|macro)/i,/^(monetary policy|monetary|interest rates?)/i,/^(geopolitical and trade|geopolitical|geopolitics)/i,/^(energy and infrastructure|power and energy|energy)/i,/^(social and labor|societal|social|society)/i,/^(financial and market|financial markets?|capital markets?|financial)/i];
      const names=["Technological","Economic","Monetary","Geopolitical","Energy","Societal","Financial"];
      const compound=candidate.match(/^(?<lead>technolog(?:ical|y)|innovation|macroeconomic|economic|economy|macro|monetary|interest rates?|geopolitical|geopolitics|energy|power|societal|social|society|financial|capital markets?)\b(?<qualifier>[^:\n—–]{0,100}?)\b(?:uncertaint(?:y|ies)|risks?|dimensions?)\s*(?=$|[:—–-]|\()/i);
      const leads=[/^(technolog(?:ical|y)|innovation)$/i,/^(macroeconomic|economic|economy|macro)$/i,/^(monetary|interest rates?)$/i,/^(geopolitical|geopolitics)$/i,/^(energy|power)$/i,/^(societal|social|society)$/i,/^(financial|capital markets?)$/i];
      if(compound){
        const i=leads.findIndex(r=>r.test(compound.groups.lead));
        if(i>=0&&!seenDimensions.has(i)){
          seenDimensions.add(i);list=null;subsection=i+1;detail=0;
          append("h3",section+"."+(i+1)+" "+names[i]+" Uncertainty").className="dimension-heading";
          const original=compound[0].trim(), rest=candidate.slice(compound[0].length).trim().replace(/^[:—–-]\s*/,"");
          const tail=original.toLowerCase()=== (names[i]+" uncertainty").toLowerCase()?rest:original+(rest?" — "+rest:"");
          if(tail)append("p",tail);
          continue;
        }
      }
      let matched=false;
      for(let i=0;i<aliases.length;i++){
        const dim=candidate.match(aliases[i]);if(!dim||seenDimensions.has(i))continue;
        const rest=candidate.slice(dim[0].length).replace(/^\s+(?:structural\s+)?(?:uncertainty|risk|dimension)\b/i,"").trim();
        if(rest&&!/^[:—–-]|\(/.test(rest))continue;
        seenDimensions.add(i);list=null;subsection=i+1;detail=0;append("h3",section+"."+(i+1)+" "+names[i]+" Uncertainty").className="dimension-heading";
        const tail=rest.replace(/^[:—–-]\s*/,"");if(tail)append("p",tail);matched=true;break;
      }
      if(matched)continue;
    }
    if(heading||bold){
      list=null;
      if(heading&&heading[1].length<=2){section++;subsection=detail=0;append('h2',section+'. '+heading[2]);}
      else if(bold||heading[1].length===3){if(inDimensions)minorhead(bold?bold[1]:heading[2]);else subhead(bold?bold[1]:heading[2]);}
      else minorhead(heading[2]);
    }else if(/^[-*_]{3,}$/.test(line)){list=null;fragment.append(document.createElement('hr'));}
    else if(bullet){
      listItem(lines[pos]);
    }else{
      list=null;
      const label=colonHeading(line);
      if(!inDimensions&&plainHeading(line,pos))subhead(line);
      else if(label){if(inDimensions)minorhead(label[0]);else subhead(label[0]);if(label[1])append('p',label[1]);}
      else append('p',line);
    }
  }
  analysis.replaceChildren(fragment);
}
const activity=document.getElementById('activity'),activityWindow=document.getElementById('activity-window');
const elapsed=document.getElementById('elapsed');
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
function log(message){
  const line=document.createElement('li');
  line.textContent=message;
  activity.append(line);
  activity.style.setProperty('--activity-number-width', String(activity.childElementCount).length + 'ch');
  activity.scrollTop=activity.scrollHeight;
}
async function requestJson(url,options){
  let response;
  try{response=await fetch(url,options);}
  catch{throw Object.assign(Error('Connection interrupted while contacting the report server.'),{retryable:true});}
  if(response.status===401)throw Error('Your session expired. Sign in again to continue.');
  const data=response.headers.get('Content-Type')?.includes('application/json')
    ? await response.json().catch(()=>null) : null;
  if(!response.ok||!data){
    throw Object.assign(Error(data?.detail||'The report server did not return a usable response.'),{
      httpStatus:response.status,
      retryable:response.status>=500||response.status===429||response.ok
    });
  }
  return data;
}
const resume=document.getElementById('resume'),cancel=document.getElementById('cancel'),jobKey='rhtc-uncertainty-job';
const analysisUrl='/options/api/uncertainty-report/analyze';
let jobId,shown=0,analyzing=false,cancelling=false;
try{jobId=localStorage.getItem(jobKey)||sessionStorage.getItem(jobKey);}catch{}
resume.hidden=cancel.hidden=!jobId;
function rememberJob(id){
  jobId=id;
  cancel.hidden=!id;
  try{if(id)localStorage.setItem(jobKey,id);else localStorage.removeItem(jobKey);sessionStorage.removeItem(jobKey);}catch{}
}
async function analyze(resuming){
  analyzing=true;
  run.disabled=resume.disabled=cancel.disabled=true;
  resume.hidden=true;
  activityWindow.hidden=false;
  if(!resuming){activity.replaceChildren();shown=0;rememberJob(null);}
  status.textContent='Analysis in progress.';
  const started=Date.now();
  const tick=()=>{
    const seconds=Math.floor((Date.now()-started)/1000);
    elapsed.textContent=`Elapsed ${Math.floor(seconds/60)}m ${String(seconds%60).padStart(2,'0')}s`;
  };
  tick();
  const timer=setInterval(tick,1000);
  log(resuming?'Requesting resume.':'Submitting analysis request.');
  try{
    const url=analysisUrl;
    const target=resuming?url+'/'+encodeURIComponent(jobId)+'/resume':url;
    const {job_id}=await requestJson(target,{method:'POST'});
    if(jobId!==job_id)shown=0;
    rememberJob(job_id);
    cancel.disabled=false;
    let misses=0;
    while(jobId===job_id){
      let data;
      try{
        data=await requestJson(url+'/'+encodeURIComponent(job_id),{cache:'no-store'});
        if(jobId!==job_id)break;
        if(misses)log('Connection restored.');
        misses=0;
      }catch(error){
        if(jobId!==job_id)break;
        if(!error.retryable||++misses>=5)throw error;
        if(misses===1)log('Connection interrupted. Retrying the status check.');
        await wait(4000);
        continue;
      }
      for(const line of data.activity.slice(shown))log(line);
      shown=data.activity.length;
      if(data.status==='cancelled'){
        rememberJob(null);
        status.textContent='Analysis cancelled.';
        break;
      }
      if(data.status==='failed')throw Error(data.error);
      if(data.status==='completed'){
        setReport(job_id,data);
        void refreshHistory();
        if(!data.resumable)activityWindow.hidden=true;
        status.textContent=data.resumable?'Partial analysis ready. Resume to retry unfinished research.':'Analysis complete.';
        if(!data.resumable)rememberJob(null);
        break;
      }
      await wait(2000);
    }
  }catch(error){
    if(error.httpStatus===404)rememberJob(null);
    status.textContent=error.message;
    if(!activity.lastElementChild?.textContent.endsWith(error.message))log(error.message);
  }finally{
    clearInterval(timer);
    tick();
    analyzing=false;
    run.disabled=resume.disabled=cancel.disabled=cancelling;
    resume.hidden=!jobId;
  }
}
async function restoreSavedJob(){
  run.disabled=true;
  resume.disabled=cancel.disabled=true;
  try{
    const latest=await requestJson(analysisUrl+'/latest',{cache:'no-store'});
    rememberJob(latest.job_id);
    if(latest.completed_job_id){
      const saved=await requestJson(analysisUrl+'/'+encodeURIComponent(latest.completed_job_id),{cache:'no-store'});
      setReport(latest.completed_job_id,saved);
    }
    await refreshHistory();
    if(!jobId){status.textContent=reportId?'Saved report opened. Choose Update analysis to rebuild.':'No saved report yet. Choose Update analysis to generate one.';return;}
    resume.hidden=false;
    const data=await requestJson(analysisUrl+'/'+encodeURIComponent(jobId),{cache:'no-store'});
    activityWindow.hidden=false;
    for(const line of data.activity)log(line);
    shown=data.activity.length;
    if(data.analysis){
      setReport(jobId,data);
    }
    if(data.status==='failed')status.textContent=data.error;
    else if(data.status==='running')status.textContent='An analysis is running. Choose Resume to follow its progress.';
    else if(data.resumable)status.textContent='Partial analysis ready. Resume to retry unfinished research.';
    else{
      status.textContent='Saved report opened. Choose Update analysis to rebuild.';
      activityWindow.hidden=true;
      rememberJob(null);
    }
  }catch(error){
    if(error.httpStatus===404)rememberJob(null);
    status.textContent=error.message;
  }finally{
    run.disabled=false;
    resume.disabled=cancel.disabled=false;
    resume.hidden=!jobId;
  }
}
run.onclick=()=>analyze(false);
resume.onclick=()=>analyze(true);
cancel.onclick=async()=>{
  if(!jobId)return;
  cancelling=true;
  run.disabled=cancel.disabled=resume.disabled=true;
  try{
    const id=jobId;
    const data=await requestJson(analysisUrl+'/'+encodeURIComponent(id)+'/cancel',{method:'POST'});
    if(data.status==='cancelled'){
      rememberJob(null);
      shown=0;
      activityWindow.hidden=true;
      status.textContent='Analysis cancelled.';
    }
  }catch(error){
    status.textContent=error.message;
  }finally{
    cancelling=false;
    cancel.disabled=false;
    run.disabled=resume.disabled=analyzing;
    resume.hidden=analyzing||!jobId;
  }
};
void restoreSavedJob().then(()=>{ if(jobId && status.textContent.includes("running")) void analyze(true); });
