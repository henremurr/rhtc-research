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
function pdfUrl(save){return '/options/api/long-game-report/pdf/'+encodeURIComponent(reportId)+(save?'?download=true':'');}
print.onclick=()=>{if(reportId)location.assign(pdfUrl(false));};
download.onclick=()=>{if(reportId)location.assign(pdfUrl(true));};
async function refreshHistory(){
  try{
    const data=await requestJson('/options/api/long-game-report/history',{cache:'no-store'});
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
  let list=null;
  for(const raw of text.split('\n')){
    const line=raw.trim();
    if(!line){list=null;continue;}
    const heading=line.match(/^#{1,6}\s+(.+)/);
    const bullet=line.match(/^(?:[-*]|\d+\.)\s+(.+)/);
    const el=document.createElement(heading?(line.startsWith('###')?'h3':'h2'):bullet?'li':'p');
    (heading?.[1]||bullet?.[1]||line).split(/(\*\*.+?\*\*)/g).forEach(part=>{
      if(part.startsWith('**')&&part.endsWith('**')){const strong=document.createElement('strong');strong.textContent=part.slice(2,-2);el.append(strong);}
      else el.append(part);
    });
    if(bullet){
      if(!list){list=document.createElement('ul');fragment.append(list);}
      list.append(el);
    }else{list=null;fragment.append(el);}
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
const resume=document.getElementById('resume'),cancel=document.getElementById('cancel'),jobKey='rhtc-long-game-job';
const analysisUrl='/options/api/long-game-report/analyze';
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
