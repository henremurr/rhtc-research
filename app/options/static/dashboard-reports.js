(()=>{
 const get=id=>document.getElementById(id);
 const dialog=get('trade-report-dialog'),account=get('trade-account'),year=get('trade-year'),status=get('trade-status'),previewButton=get('trade-preview-open');
 let periods=[],sequence=0,reportMode='trade';
 const tickerInput=get('trade-ticker');
 const isCash=()=>reportMode==='cash';
 const transactionFilter=get('trade-transaction-filter'),transactionTypes=get('trade-transaction-types');
 const listingTickerPicker=get('trade-ticker-picker'),listingTickers=get('trade-listing-tickers'),listingTickerStatus=get('trade-ticker-status');
 const clearListingFilters=get('trade-clear-listing-filters');
 const selectedListingTickers=()=>[...listingTickers.querySelectorAll('input:checked')].map(input=>input.value);
 let tickerRequest=0,loadingListingTickers=false;
 function updateListingTickerLabel(){
   const count=selectedListingTickers().length;
   listingTickerPicker.querySelector('summary').textContent='Tickers · '+(count?count+' selected':'All');
 }
 listingTickers.addEventListener('change',()=>{clear();updatePreviewButton();updateListingTickerLabel();});
 const selectedTransactionTypes=()=>[...transactionTypes.querySelectorAll('input:checked')].map(input=>input.value);
 function updateTransactionTypeLabel(){
   const count=selectedTransactionTypes().length;
   transactionFilter.querySelector('summary').textContent='Transactions · '+(count?count+' selected':'All');
 }
 transactionTypes.addEventListener('change',()=>{clear();updatePreviewButton();updateTransactionTypeLabel();});
 clearListingFilters.addEventListener('click',()=>{
   for(const check of transactionTypes.querySelectorAll('input:checked'))check.checked=false;
   for(const check of listingTickers.querySelectorAll('input:checked'))check.checked=false;
   updateTransactionTypeLabel();
   updateListingTickerLabel();
   account.value=allIncomeAccounts;
   years('0');
 });
 const isWeekly=()=>reportMode==='weekly-income'||reportMode==='weekly-detail';
 const usesAccountPicker=()=>isCash()||isWeekly();
 const allIncomeAccounts='__all_income_accounts__';
 const incomeAccountPicker=get('income-account-picker'),incomeAccountOptions=get('income-account-options');
 const selectedIncomeAccounts=()=>[...incomeAccountOptions.querySelectorAll('input:checked:not([data-all-cash-accounts])')].map(input=>input.value);
 function updateIncomeAccounts(event){
   const all=incomeAccountOptions.querySelector('[data-all-cash-accounts]');
   if(all){
     const individual=[...incomeAccountOptions.querySelectorAll('input:not([data-all-cash-accounts])')];
     if(event.target===all)for(const check of individual)check.checked=all.checked;
     const count=selectedIncomeAccounts().length;
     all.checked=count===individual.length;
     all.indeterminate=count>0&&!all.checked;
   }
   const count=selectedIncomeAccounts().length;
   incomeAccountPicker.querySelector('summary').textContent=all?.checked?'Accounts · All':count?'Accounts · '+count+' selected':'Select accounts';
   years(year.value);
 }
 incomeAccountOptions.addEventListener('change',updateIncomeAccounts);
 function reportQuery({accounts=[],...params}){
   const query=new URLSearchParams(params);
   for(const id of accounts)query.append('accounts',id);
   return query;
 }
 let reportAccountLabels={};
 const reportAccountLabel=id=>id===allIncomeAccounts?'All':(Object.hasOwn(reportAccountLabels,id)?reportAccountLabels[id]:id);
 const reportTitle=()=>get('trade-title').textContent;
 function clear(){
   printRequest?.abort();
   printRequest=undefined;
   printFile=undefined;
   printButton.disabled=false;
   sequence++;
   status.textContent='';
 }
 function updatePreviewButton(){
   clearListingFilters.disabled=reportMode!=='trade'||!account.value;
   previewButton.disabled=(reportMode==='trade'&&loadingListingTickers)||!(usesAccountPicker()?selectedIncomeAccounts().length:account.value)||!year.value||(tickerInput.required&&!tickerInput.value);
 }
 function reportRoute(){return reportMode==='federal-tax'?'federal-tax-guideline':isCash()?'cash-activity-report':reportMode==='trade'?'trade-report':reportMode==='open-tax'?'open-tax-lot-report':'tax-lot-report';}
 function cashNoteControl(cell,entry,noteState,noteLine){
  const description=document.createElement('span');
  description.textContent=cell.textContent;
  const controls=document.createElement('div');
  controls.className='cash-note-controls';
  const checkbox=document.createElement('input');
  checkbox.type='checkbox';
  checkbox.setAttribute('aria-label','Select transaction for shared note');
  const toggle=document.createElement('button');
  toggle.type='button';
  toggle.className='trade-action';
  toggle.textContent=entry.note?'Edit note':'Add note';
  const form=document.createElement('form');
  form.hidden=true;
  const input=document.createElement('input');
  input.type='text';
  input.maxLength=30;
  input.setAttribute('aria-label','Cash transaction note');
  const save=document.createElement('button');
  save.type='submit';
  save.className='trade-action';
  save.textContent='Save note';
  const status=document.createElement('span');
  status.setAttribute('role','status');
  form.append(input,save);
  controls.append(checkbox,toggle,form,status);
  const editor={transaction:entry.transaction,checkbox,apply(result){
   entry.note=result.note;
   entry.description=result.description;
   noteLine.textContent=result.note;
   toggle.textContent=result.note?'Edit note':'Add note';
  }};
  checkbox.addEventListener('change',()=>{
   if(checkbox.checked)noteState.selected.add(editor);
   else noteState.selected.delete(editor);
  });
  cell.replaceChildren(description,controls);
  toggle.addEventListener('click',()=>{
   form.hidden=!form.hidden;
   status.textContent='';
   if(!form.hidden){input.value=noteState.selected.size?'':entry.note;input.focus();}
  });
  form.addEventListener('submit',async event=>{
   event.preventDefault();
   if(noteState.saving){status.textContent='A note is already saving.';return;}
   const selected=[...noteState.selected];
   noteState.saving=true;
   save.disabled=true;
   status.textContent='Saving…';
   try{
    const bulk=selected.length>0;
    const payload=bulk
     ?{transactions:selected.map(item=>item.transaction),note:input.value}
     :{...entry.transaction,note:input.value};
    const response=await fetch('/options/api/cash-activity-report/'+(bulk?'notes':'note'),{
     method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
    });
    const result=await response.json();
    if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Could not save note.');
    if(bulk)selected.forEach((item,index)=>{
     item.apply(result.updated[index]);
     item.checkbox.checked=false;
     noteState.selected.delete(item);
    });
    else editor.apply(result);
    form.hidden=true;
    status.textContent=bulk?'Note saved to '+selected.length+' selected.':'Saved.';
    if(controls.isConnected){
     printRequest?.abort();
     printRequest=undefined;
     printFile=undefined;
     if(incomeParams?.no_notes||incomeParams?.note_query)void reloadPeriodReport(incomeParams);
    }
   }catch(error){
    status.textContent=error.message;
   }finally{
    noteState.saving=false;
    save.disabled=false;
   }
  });
 }
 function showCashReport(results,params,data){
  const noteState={selected:new Set(),saving:false};
  const showAccount=params.accounts.length>1;
  const labels=['Date',...(showAccount?['Account']:[]),'Transaction','Ticker','Notes','Amount'];
  const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
  const candidates=data.duplicate_candidates||[];
  const unresolved=candidates.filter(group=>!group.balance_supported&&group.decision!=='keep');
  const confirmed=candidates.filter(group=>!group.balance_supported&&group.decision==='keep');
  const supported=candidates.filter(group=>group.balance_supported);
  const review=document.createElement('section');
  review.className='cash-duplicate-review';review.id='cash-duplicate-review';review.hidden=true;
  const auditTitle=document.createElement('h3');auditTitle.textContent='Transaction reconciliation';
  const auditNote=document.createElement('p');
  auditNote.textContent=unresolved.length+' cash groups needing review · '+supported.length+' repeated groups supported by different running balances · '+confirmed.length+' groups confirmed to keep. Counts are for the selected accounts and dates, before note filtering.';
  review.append(auditTitle,auditNote);
  const reconciliation=data.reconciliation;
  if(reconciliation){
   const heading=document.createElement('h4');heading.textContent='Exact Fidelity cross-format matches';
   const explanation=document.createElement('p');
   explanation.textContent=reconciliation.pairs
    ?reconciliation.pairs+' confirmed identity pairs ('+reconciliation.cash_pairs+' cash, '+reconciliation.other_pairs+' other transactions) available to reconcile. The original Fidelity record is retained and both original versions are archived.'
    :'No exact cross-format pairs available for automatic reconciliation. Remaining uncertain matches require statement review.';
   explanation.textContent+=' '+(reconciliation.previously_archived||0)+' duplicate copies or obsolete processing entries previously archived in this account/date scope.'+(reconciliation.blocked?' '+reconciliation.blocked+' conflicting pairs require manual review.':'');
   review.append(heading,explanation);
   if(reconciliation.pairs){
    const reconcile=document.createElement('button');reconcile.type='button';reconcile.className='trade-action';
    reconcile.textContent='Reconcile '+reconciliation.pairs+' exact duplicate pairs';
    const feedback=document.createElement('p');feedback.setAttribute('role','status');
    reconcile.onclick=async()=>{
     const scope=params.accounts.map(reportAccountLabel).join(', ')+' · '+(params.year==='0'?'All years':params.year);
     if(!window.confirm('Reconcile '+reconciliation.pairs+' confirmed duplicate pairs across all transaction types for '+scope+'? This archives both original versions, removes only the matching IRA-format copies from active history, and corrects totals in all reports. Continue?'))return;
     reconcile.disabled=true;incomeGrouping.disabled=true;cashDetails.disabled=true;cashNoteApply.disabled=true;
     feedback.textContent='Reconciling…';
     try{
      const response=await fetch('/options/api/cash-activity-report/reconcile-duplicates',{
       method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Confirm':'archive-fidelity-duplicates'},
       body:JSON.stringify({accounts:params.accounts,year:Number(params.year),revision:reconciliation.revision})
      });
      const result=await response.json();
      if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Reconciliation failed.');
      if(preview.open&&incomeParams===params){
       const refreshed=await reloadPeriodReport(params,cashDuplicates);
       printStatus.textContent=result.archived+' duplicate copies archived. '+(refreshed?'Report refreshed.':'Reopen the report to refresh totals.');
      }
     }catch(error){feedback.textContent=error.message;}
     finally{reconcile.disabled=false;incomeGrouping.disabled=false;cashDetails.disabled=false;cashNoteApply.disabled=false;}
    };
    review.append(reconcile,feedback);
   }
  }
  if(unresolved.length){
   const title=document.createElement('h4');title.textContent='Requires statement review';
   const note=document.createElement('p');note.textContent='The following matching entries are not automatically treated as duplicate copies. Verify the transaction count against your brokerage statement.';
   review.append(title,note);
  }
  const supportedDetails=document.createElement('details');
  const supportedTitle=document.createElement('summary');
  supportedTitle.textContent='Show '+supported.length+' balance-supported repeated transaction groups (retained)';
  const supportedNote=document.createElement('p');supportedNote.textContent='Each group has distinct occurrences with running balances separated by the transaction amount. This supports separate transactions; no entries have been removed or excluded from totals.';
  supportedDetails.append(supportedTitle,supportedNote);
  const keptDetails=document.createElement('details');
  const keptTitle=document.createElement('summary');
  keptTitle.textContent='Show '+confirmed.length+' manually confirmed groups (retained)';
  keptDetails.append(keptTitle);
  const manualButtons=[];
  let reviewSaving=false;
  for(const group of [...unresolved,...confirmed,...supported]){
   const title=document.createElement('h4');
   title.textContent=group.date+' · '+group.account+' · '+(group.amount===null?'—':dollars.format(Number(group.amount)))+' · '+group.entries.length+' matching entries'+(group.multiple_formats?' · Multiple import formats':'');
   const description=document.createElement('p');description.textContent=[group.action,group.symbol,group.description].filter(Boolean).join(' · ');
   const wrap=document.createElement('div');wrap.style.overflowX='auto';
   const table=document.createElement('table');
   const labels=['Import format','Occurrence','Fingerprint','Account type','Cash balance','Settlement date','Note'];
   const header=table.createTHead().insertRow();
   labels.forEach(label=>{const th=document.createElement('th');th.scope='col';th.textContent=label;header.append(th);});
   const body=table.createTBody();
   for(const entry of group.entries){
    const row=body.insertRow();
    [entry.format,entry.occurrence,entry.fingerprint,entry.account_type,entry.cash_balance,entry.settlement_date,entry.note].forEach((value,index)=>{
     const cell=row.insertCell();cell.dataset.label=labels[index];cell.textContent=value==null||value===''?'—':String(value);
    });
   }
   wrap.append(table);
   const target=group.balance_supported?supportedDetails:group.decision==='keep'?keptDetails:review;
   target.append(title,description,wrap);
   if(!group.balance_supported&&!group.multiple_formats&&group.revision){
    const controls=document.createElement('div');controls.className='cash-review-controls';
    const feedback=document.createElement('p');feedback.setAttribute('role','status');
    feedback.textContent=group.decision==='defer'?'Deferred — both records remain in totals.':group.decision==='keep'?'Confirmed — all records remain in totals.':'';
    const choices=[['keep',group.entries.length===2?'Keep both':'Keep all'],['archive','Reconcile duplicates'],...(group.archive_processing?[['archive_processing','Archive both processing entries']]:[]),['defer','Defer']];
    for(const [decision,label] of choices){
     const button=document.createElement('button');button.type='button';button.className='trade-action';button.textContent=label;
     const unavailable=decision==='archive'&&!group.manual_reconcile;
     button.disabled=unavailable;
     if(unavailable)button.title='Archival requires two matching occurrences without conflicting source metadata.';
     manualButtons.push([button,unavailable]);
     button.onclick=async()=>{
      if(reviewSaving)return;
      const context=group.date+' · '+group.account+' · '+dollars.format(Number(group.amount));
      if(decision==='archive'&&!window.confirm('Confirm from your brokerage statement that only ONE transaction occurred: '+context+'? Keep occurrence 1, archive occurrence 2, and correct report totals. Reimporting this duplicate occurrence will be suppressed.'))return;
      if(decision==='archive_processing'&&!window.confirm('Confirm both entries are obsolete Processing records: '+context+'? Archive BOTH entries, remove both from active reports, and retain the original records in the audit archive. Confirm the completed payment(s) separately. Continue?'))return;
      reviewSaving=true;manualButtons.forEach(([b])=>b.disabled=true);
      incomeGrouping.disabled=true;cashDetails.disabled=true;cashNoteApply.disabled=true;
      feedback.textContent='Saving decision…';
      try{
       const response=await fetch('/options/api/cash-activity-report/review-group',{
        method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Confirm':'review-cash-group'},
        body:JSON.stringify({accounts:params.accounts,year:Number(params.year),revision:group.revision,decision})
       });
       const result=await response.json();
       if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Review failed.');
       if(preview.open&&incomeParams===params){
        const refreshed=await reloadPeriodReport(params,cashDuplicates);
        if(refreshed)cashDuplicates.click();
        const message=decision==='archive_processing'?'Both processing entries archived.':decision==='archive'?'Duplicate archived; one transaction retained.':decision==='keep'?'Confirmed; all transactions retained.':'Deferred; all transactions retained.';
        printStatus.textContent=message+(refreshed?' Report refreshed.':' Reopen the report to refresh totals.');
        feedback.textContent=message;
       }
      }catch(error){feedback.textContent=error.message;}
      finally{reviewSaving=false;manualButtons.forEach(([b,disabled])=>b.disabled=disabled);incomeGrouping.disabled=false;cashDetails.disabled=false;cashNoteApply.disabled=false;}
     };
     controls.append(button);
    }
    target.append(controls,feedback);
   }
  }
  if(confirmed.length)review.append(keptDetails);
  if(supported.length)review.append(supportedDetails);
  results.append(review);
  for(const period of data.activity_periods){
   const periodHeading=document.createElement('h3');
   periodHeading.textContent=period.label+' · Net '+dollars.format(Number(period.subtotal));
   results.append(periodHeading);
   const summary=document.createElement('div');summary.dataset.cashSummary='';
   const summaryTable=document.createElement('table');summaryTable.className='cash-summary-table';
   const summaryLabels=['Activity type','Transactions','Net amount'];
   const summaryHead=summaryTable.createTHead().insertRow();
   summaryLabels.forEach(label=>{const th=document.createElement('th');th.scope='col';th.textContent=label;summaryHead.append(th);});
   const summaryBody=summaryTable.createTBody();
   for(const group of period.groups){
    const row=summaryBody.insertRow();
    [group.type,group.rows.length,dollars.format(Number(group.subtotal))].forEach((value,index)=>{
     const cell=row.insertCell();cell.dataset.label=summaryLabels[index];cell.textContent=value;
    });
   }
   summary.append(summaryTable);
   summary.hidden=params.show_details!=='false';
   results.append(summary);
   const details=document.createElement('div');details.dataset.cashDetail='';
   details.hidden=params.show_details==='false';
   results.append(details);
   for(const group of period.groups){
    const heading=document.createElement('h4');heading.textContent=group.type;
    const wrap=document.createElement('div');wrap.style.overflowX='auto';
    const table=document.createElement('table');table.className='cash-activity-columns';
    const head=table.createTHead().insertRow();
    for(const label of labels){const th=document.createElement('th');th.scope='col';if(label==='Notes')th.setAttribute('aria-label',label);else th.textContent=label;head.append(th);}
    const body=table.createTBody();
    for(const entry of group.rows){
     const row=body.insertRow();
     const noteLine=document.createElement('div');
     noteLine.textContent=entry.note||'';
     [entry.date,...(showAccount?[entry.account]:[]),entry.action,entry.symbol,entry.transaction?entry.original_description:entry.description,entry.amount===null?'—':dollars.format(Number(entry.amount))].forEach((value,index)=>{
      const cell=row.insertCell();cell.dataset.label=labels[index];
      cell.textContent=labels[index]==='Notes'
       ? (/^no description$/i.test(value?.trim()||'')?'':value||'')
       : value||'—';
      if(labels[index]==='Transaction')cell.append(noteLine);
      if(labels[index]==='Notes'&&entry.transaction)cashNoteControl(cell,entry,noteState,noteLine);
     });
    }
    const footer=table.createTFoot().insertRow();
    const label=document.createElement('th');label.colSpan=labels.length-1;label.scope='row';label.textContent='Subtotal';
    footer.append(label);footer.insertCell().textContent=dollars.format(Number(group.subtotal));
    wrap.append(table);details.append(heading,wrap);
   }
  }
  const message=data.groups.length?'Grouped by '+incomePeriodHeadings[params.grouping].toLowerCase()+' and activity type.':(params.no_notes||params.note_query?'No transactions match the Notes filter.':'No cash activity for the selected accounts and year.');
  showReport(results,params,message+(unresolved.length||reconciliation?.pairs||reconciliation?.blocked?' Unresolved matches are included in stored totals; review against brokerage statements.':''),Boolean(data.groups.length));
  cashDuplicates.hidden=!(reconciliation||candidates.length);
  cashDuplicates.dataset.groupCount=String(unresolved.length);
  cashDuplicates.textContent='Reconciliation ('+unresolved.length+' cash groups to review)';
  cashDuplicates.setAttribute('aria-expanded','false');
 }
 function showReport(results, params, message, hasRows){
   printRequest?.abort();
   printRequest=undefined;
   printFile=undefined;
   printStatus.textContent='';
   incomeParams=reportMode==='weekly-detail'||isCash()?params:undefined;
   incomeGrouping.hidden=!incomeParams;
   const annualOption=incomeGrouping.querySelector('option[value="annual"]');
   annualOption.hidden=annualOption.disabled=!isCash();
   cashDuplicates.hidden=true;
   cashDetails.hidden=!isCash()||!hasRows;
   cashDetails.disabled=false;
   cashDetails.textContent=params.show_details==='false'?'Show details':'Hide details';
   cashDetails.setAttribute('aria-pressed',String(params.show_details!=='false'));
   cashNoteFilter.hidden=!isCash();
   cashNoNotes.checked=params.no_notes==='true';
   cashNoteSearch.disabled=cashNoNotes.checked;
   cashNoteSearch.value=params.note_query||'';
   tradeTicker.hidden=reportMode!=='trade'||!hasRows;
   incomeGrouping.disabled=false;
   incomeGrouping.value=params.grouping||'weekly';
   const logo=document.createElement('img');logo.src='/apple-touch-icon.png';logo.width=44;logo.height=44;logo.alt='RHTC';
   const title=document.createElement('h2');title.id='preview-title';title.textContent=reportTitle();
   if(incomeParams&&!isCash()&&incomeGrouping.value!=='weekly'){
     const view=incomeGrouping.selectedOptions[0].text;
     title.textContent=/^Weekly\s/i.test(title.textContent)
       ?title.textContent.replace(/^Weekly/i,view):title.textContent+' ('+view+')';
   }
   const accountCaption=params.accounts
     ?'Accounts '+params.accounts.map(reportAccountLabel).join(', ')
     :'Account '+reportAccountLabel(params.account);
   const caption=document.createElement('p');caption.textContent=accountCaption+' · '+(params.year==='0'?(reportMode==='open-tax'?'Latest available':'All years'):params.year)+(isWeekly()?' · All tickers':params.ticker?' · '+(params.account===allIncomeAccounts&&reportMode==='trade'?tradeTicker.selectedOptions[0]?.text:'Ticker '+params.ticker):'');
   const note=document.createElement('p');note.textContent=params.transaction_types?message+' Types: '+params.transaction_types.split(',').join(', ')+'.':message;
   pages.replaceChildren(logo,title,caption,note,results);
   pages.hidden=false;
   updateReportPdf(params,title.textContent,hasRows);
   status.textContent='';
   if(!preview.open){
     dialog.close();
     preview.showModal();
     get('preview-close').focus();
   }
   pages.scrollTop=0;
 }
 function updateReportPdf(params,title,hasRows){
   printRequest?.abort();
   printRequest=undefined;
   printFile=undefined;
   printStatus.textContent='';
   setInlinePrintPdf();
   previewDownload.hidden=!hasRows;
   printButton.hidden=combinedPdfAction&&hasRows;
   if(hasRows){
     const pdfUrl='/options/api/'+reportRoute()+'/pdf?'+reportQuery({...params,title});
     previewDownload.href=pdfUrl+'&download=true';
     previewDownload.download=pdfFilename();
     if(appleMobile)setInlinePrintPdf(pdfUrl);
     if(canShareFiles&&(appleMobile||!window.showSaveFilePicker))preparePrintFile(previewDownload.href,previewDownload.download);
   }else{
     previewDownload.removeAttribute('href');
   }
 }
 async function loadListingTickers(){
   const revision=++tickerRequest,selected=new Set(selectedListingTickers());
   loadingListingTickers=Boolean(account.value&&year.value);
   updatePreviewButton();
   if(!loadingListingTickers)return;
   for(const check of listingTickers.querySelectorAll('input'))check.disabled=true;
   listingTickerStatus.hidden=false;
   listingTickerStatus.textContent='Loading tickers…';
   const isCurrent=()=>dialog.open&&reportMode==='trade'&&revision===tickerRequest;
   try{
     const data=await request('?'+new URLSearchParams({account:account.value,year:year.value,metadata_only:'true'}));
     if(!isCurrent())return;
     listingTickers.replaceChildren();
     for(const ticker of (data.tickers||[]).sort((a,b)=>a.localeCompare(b))){
       const label=document.createElement('label'),check=document.createElement('input');
       check.type='checkbox';check.value=ticker;check.checked=selected.has(ticker);
       label.append(check,ticker);listingTickers.append(label);
     }
     listingTickerStatus.hidden=Boolean(listingTickers.children.length);
     listingTickerStatus.textContent='No tickers match this account and year.';
     updateListingTickerLabel();
   }catch(error){
     if(isCurrent()){
       listingTickerStatus.textContent='Unable to load tickers. You can preview all tickers or change the account or year to retry.';
       listingTickers.replaceChildren();
       updateListingTickerLabel();
     }
   }finally{
     if(isCurrent()){loadingListingTickers=false;updatePreviewButton();}
   }
 }
 async function loadTickers(){
  tickerInput.replaceChildren(new Option('Select ticker',''));
  updatePreviewButton();
  if(reportMode!=='ticker-tax'||!account.value)return;
  const selectedAccount=account.value,placeholder=tickerInput.firstElementChild;
  try{
   const data=await request('?'+new URLSearchParams({account:selectedAccount,year:'0',metadata_only:'true'}));
   if(!dialog.open||placeholder!==tickerInput.firstElementChild||reportMode!=='ticker-tax')return;
   tickerInput.replaceChildren(new Option('Select ticker',''),...(data.tickers||[]).map(ticker=>new Option(ticker,ticker)));
  }catch(error){if(dialog.open&&placeholder===tickerInput.firstElementChild)status.textContent=error.message;}
 }
 function years(selectedYear){
   clear();
   const selected=usesAccountPicker()?selectedIncomeAccounts():[account.value];
   const matchingPeriods=periods.filter(([id])=>selected.includes(allIncomeAccounts)||selected.includes(id));
   const options=[...new Set(matchingPeriods.map(([,value])=>value))]
     .sort((a,b)=>Number(b)-Number(a)).map(value=>new Option(value,value));
   if(isWeekly()&&matchingPeriods.length)options.unshift(new Option('All','0'));
   if(reportMode!=='federal-tax'&&(!usesAccountPicker()||(isCash()&&matchingPeriods.length)))options.push(new Option('All','0'));
   year.replaceChildren(...options);
   if(options.some(option=>option.value===selectedYear))year.value=selectedYear;
   if(reportMode==='trade')loadListingTickers();else loadTickers();
 }
 account.addEventListener('change',()=>years());year.addEventListener('change',()=>{clear();if(reportMode==='trade')loadListingTickers();else updatePreviewButton();});
 tickerInput.addEventListener('change',()=>{clear();updatePreviewButton();});
 async function request(query){const response=await fetch('/options/api/'+reportRoute()+query,{cache:'no-store'});if(!response.ok)throw Error(response.status===401?'Sign in again to view trades.':'Unable to load transaction history.');return response.json();}
 async function openReport(mode,title){
  reportMode=mode;get('trade-title').textContent=title;
  transactionFilter.hidden=mode!=='trade';transactionFilter.open=false;
  transactionFilter.querySelector('summary').textContent='Transactions · All';
  transactionTypes.replaceChildren();
  tickerRequest++;loadingListingTickers=false;
  get('trade-ticker-controls').hidden=mode!=='trade';listingTickerPicker.open=false;
  listingTickers.replaceChildren();listingTickerStatus.hidden=true;updateListingTickerLabel();
  get('trade-account-filter').hidden=usesAccountPicker();account.required=!usesAccountPicker();
  incomeAccountPicker.hidden=!usesAccountPicker();incomeAccountPicker.open=false;
  incomeAccountPicker.querySelector('summary').textContent='Select accounts';
  incomeAccountOptions.replaceChildren();
  get('trade-ticker-filter').hidden=reportMode!=='ticker-tax';tickerInput.required=reportMode==='ticker-tax';tickerInput.value='';
  get('guide-menu').hidden=true;get('guide-menu-toggle').setAttribute('aria-expanded','false');
  dialog.showModal();clear();account.replaceChildren();year.replaceChildren();periods=[];updatePreviewButton();const next=sequence;status.textContent='Loading accounts…';
  try{const data=await request('');if(next!==sequence)return;periods=data.periods;reportAccountLabels=data.account_labels||{};
   if(mode==='trade'){
    for(const type of (data.transaction_types||[]).sort()){
      const label=document.createElement('label'),check=document.createElement('input');
      check.type='checkbox';check.value=type;
      label.append(check,type);transactionTypes.append(label);
    }
   }
   const choices=[...new Set(periods.map(p=>p[0]))].map(value=>new Option(value,value));
   if(usesAccountPicker()){
     if(isCash()&&choices.length){
       const label=document.createElement('label'),check=document.createElement('input');
       check.type='checkbox';check.dataset.allCashAccounts='';
       label.append(check,'All accounts');incomeAccountOptions.append(label);
     }
     for(const id of choices.map(choice=>choice.value).sort((a,b)=>reportAccountLabel(a).localeCompare(reportAccountLabel(b)))){
       const label=document.createElement('label'),check=document.createElement('input');
       check.type='checkbox';check.value=id;
       label.append(check,reportAccountLabel(id));incomeAccountOptions.append(label);
     }
     years();
   }
   else{account.replaceChildren(...((mode==='trade')&&choices.length?[new Option('All',allIncomeAccounts)]:[]),...choices.map(choice=>new Option(reportAccountLabel(choice.value),choice.value)).sort((a,b)=>a.text.localeCompare(b.text)));if(mode==='trade'&&choices.length)account.selectedIndex=1;years();}
   status.textContent=periods.length?'Select your filters, then choose Preview report.':'Import trading history to view a report.';}catch(e){if(next===sequence)status.textContent=e.message;}
 }
 get('open-trade-report').addEventListener('click',event=>openReport('trade',event.currentTarget.textContent.trim()));
 get('open-tax-lot-report').addEventListener('click',event=>openReport('tax',event.currentTarget.textContent.trim()));
 get('open-weekly-income-detail').addEventListener('click',event=>openReport('weekly-detail',event.currentTarget.textContent.trim()));
 get('open-weekly-income-report').addEventListener('click',event=>openReport('weekly-income',event.currentTarget.textContent.trim()));
 get('open-ticker-tax-lot-report').addEventListener('click',event=>openReport('ticker-tax',event.currentTarget.textContent.trim()));
 get('open-federal-tax-guideline').addEventListener('click',()=>openReport('federal-tax','Federal Tax Filing Guideline'));
 get('open-open-tax-lot-report').addEventListener('click',event=>openReport('open-tax',event.currentTarget.textContent.trim()));
 get('open-cash-activity-report').addEventListener('click',event=>openReport('cash',event.currentTarget.textContent.trim()));
 const preview=get('trade-preview'),expand=get('preview-expand'),pages=get('preview-pages');
 const printButton=get('preview-print'),printStatus=get('preview-print-status');
 const inlinePrintPdf=get('preview-open-print-pdf');
 const previewDownload=get('preview-download'),incomeGrouping=get('preview-income-grouping');
 const tradeTicker=get('preview-trade-ticker');
 const incomePeriodHeadings={weekly:'Week',monthly:'Month',quarterly:'Quarter',annual:'Year'};
 const cashDetails=get('preview-cash-details');
 const cashDuplicates=get('preview-cash-duplicates');
 let incomeParams;
 const cashNoteFilter=get('preview-cash-note-filter');
 const cashNoteSearch=get('preview-cash-note-search');
 const cashNoNotes=get('preview-cash-no-notes');
 const cashNoteApply=get('preview-cash-note-apply');
 get('preview-cash-uncheck-selected').addEventListener('click',()=>{
   for(const checkbox of pages.querySelectorAll('.cash-note-controls input[type="checkbox"]:checked')){
     checkbox.checked=false;
     checkbox.dispatchEvent(new Event('change'));
   }
 });
 cashNoNotes.addEventListener('change',()=>{cashNoteSearch.disabled=cashNoNotes.checked;});
 cashNoteFilter.addEventListener('submit',event=>{
   event.preventDefault();
   const params={...incomeParams};
   delete params.no_notes;
   delete params.note_query;
   if(cashNoNotes.checked)params.no_notes='true';
   else if(cashNoteSearch.value.trim())params.note_query=cashNoteSearch.value.trim();
   void reloadPeriodReport(params,cashNoteApply);
 });
 cashDuplicates.addEventListener('click',()=>{
   const review=get('cash-duplicate-review');
   if(!review)return;
   review.hidden=!review.hidden;
   cashDuplicates.setAttribute('aria-expanded',String(!review.hidden));
   cashDuplicates.textContent=review.hidden?'Reconciliation ('+cashDuplicates.dataset.groupCount+' cash groups to review)':'Close duplicate review';
   if(!review.hidden)pages.scrollTop=0;
 });
 cashDetails.addEventListener('click',()=>{
   if(!isCash()||!incomeParams)return;
   const show=incomeParams.show_details==='false';
   incomeParams.show_details=String(show);
   for(const detail of pages.querySelectorAll('[data-cash-detail]'))detail.hidden=!show;
   for(const summary of pages.querySelectorAll('[data-cash-summary]'))summary.hidden=show;
   cashDetails.textContent=show?'Hide details':'Show details';
   cashDetails.setAttribute('aria-pressed',String(show));
   updateReportPdf(incomeParams,get('preview-title').textContent,true);
   pages.scrollTop=0;
 });
 incomeGrouping.addEventListener('change',()=>{
   void reloadPeriodReport({...incomeParams,grouping:incomeGrouping.value},incomeGrouping);
 });
 async function reloadPeriodReport(params,control){
   const previous=incomeParams;
   incomeGrouping.disabled=true;
   cashDetails.disabled=true;
   cashNoteApply.disabled=true;
   printStatus.textContent='Loading report…';
   const isCurrent=()=>preview.open&&incomeParams===previous;
   try{
     const data=await request('?'+reportQuery(params));
     if(isCurrent()){
       const results=document.createElement('div');
       if(isCash())showCashReport(results,params,data);
       else showIncomeReport(results,params,data);
       control?.focus();
       return true;
     }
   }catch(error){
     if(isCurrent()){
       incomeGrouping.value=previous.grouping||'weekly';
       incomeGrouping.disabled=false;
       printStatus.textContent=error.message;
       control?.focus();
     }
   }finally{
     cashNoteApply.disabled=false;
     cashDetails.disabled=false;
   }
   return false;
 }
 const appleMobile=/iPad|iPhone|iPod/.test(navigator.userAgent)||
   (navigator.platform==='MacIntel'&&navigator.maxTouchPoints>1);
 const canShareFiles=Boolean(navigator.share&&navigator.canShare);
 const combinedPdfAction=appleMobile||(canShareFiles&&!window.showSaveFilePicker);
 if(combinedPdfAction){
   printButton.hidden=true;
   previewDownload.textContent='Print or save PDF';
 }
 function setInlinePrintPdf(url){
   inlinePrintPdf.hidden=!url;
   if(url)inlinePrintPdf.href=url;
   else inlinePrintPdf.removeAttribute('href');
   previewDownload.textContent=url?'Save PDF':combinedPdfAction?'Print or save PDF':'Download PDF';
 }
 let printRequest,printFile,preparedPdfUrl;
 let recommendedTradeTrigger;
 window.openRecommendedTradePreview=async(snapshot,trigger)=>{
   const response=await fetch('/options/api/dashboard-review/recommended-trade/pdf',{
     method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(snapshot)
   });
   if(response.status===401)throw Error('Sign in again to prepare the PDF.');
   if(!response.ok||!response.headers.get('Content-Type')?.includes('application/pdf'))throw Error('Could not prepare the recommended trade PDF. Try again.');
   const pdf=await response.blob();
   if(!trigger.isConnected||preview.open)return;
   clear();
   reportMode='recommended-trade';
   recommendedTradeTrigger=trigger;
   const title='Recommended Covered Call Trade';
   const filename='RHTC_Recommended_Trade.pdf';
   const element=(tag,value)=>{
     const result=document.createElement(tag);
     result.textContent=value;
     return result;
   };
   const heading=element('h2',title);
   heading.id='preview-title';
   const copy=element('button','Copy trade details');
   copy.type='button';
   copy.className='trade-action';
   copy.onclick=async()=>{
     try{
       await navigator.clipboard.writeText([title,snapshot.subtitle,...snapshot.sections.flatMap(section=>
         ['',section.title,...section.items])].join('\n'));
       printStatus.textContent='Trade details copied.';
     }catch{
       printStatus.textContent='Could not copy the trade details. Open the PDF to select and copy text.';
     }
   };
   preparedPdfUrl=URL.createObjectURL(pdf);
   printFile=new File([pdf],filename,{type:'application/pdf'});
   previewDownload.href=preparedPdfUrl;
   previewDownload.download=filename;
   previewDownload.hidden=false;
   setInlinePrintPdf(preparedPdfUrl);
   if(navigator.canShare?.({files:[printFile]}))previewDownload.textContent='Share PDF';
   printButton.hidden=true;
   incomeGrouping.hidden=true;
   tradeTicker.hidden=true;
   cashNoteFilter.hidden=true;
   pages.replaceChildren(heading,copy);
   if(appleMobile){
     pages.append(element('p',snapshot.subtitle));
     for(const section of snapshot.sections){
       pages.append(element('h3',section.title),...section.items.map(item=>element('div',item)));
     }
   }else{
     const frame=document.createElement('iframe');
     frame.title=title+' PDF';
     frame.src=preparedPdfUrl;
     frame.style.cssText='display:block;width:100%;height:70vh;border:0;margin-top:12px';
     pages.append(frame);
   }
   pages.hidden=false;
   printStatus.textContent='';
   preview.showModal();
   pages.scrollTop=0;
   get('preview-close').focus();
 };
 const holdingsTrigger=get('holdings-preview-open'),tradeSheetTrigger=get('trade-sheet-open');
 const guideDialog=get('user-guide-report-dialog'),guidePreview=get('user-guide-preview-open'),guideStatus=get('user-guide-report-status');
 let guideRequest;
 get('open-application-user-guide').addEventListener('click',()=>{
   get('guide-menu').hidden=true;
   get('guide-menu-toggle').setAttribute('aria-expanded','false');
   guideStatus.textContent='';
   guideDialog.showModal();
 });
 get('user-guide-return').onclick=()=>guideDialog.close();
 guideDialog.addEventListener('close',()=>{
   guideRequest?.abort();
   guideRequest=undefined;
   guidePreview.disabled=false;
   if(!preview.open)get('guide-menu-toggle').focus();
 });
 guidePreview.onclick=async()=>{
   const request=new AbortController();
   guideRequest=request;
   guidePreview.disabled=true;
   guideStatus.textContent='Building Application User Guide PDF…';
   try{
     const [response,pdf]=await Promise.all([
       fetch('/options/api/user-guide/preview',{signal:request.signal,cache:'no-store'}),
       fetchPdf('/options/api/user-guide/pdf',request.signal)
     ]);
     if(!response.ok||!response.headers.get('Content-Type')?.includes('text/html'))throw Error('Guide preview unavailable.');
     const markup=await response.text();
     if(request.signal.aborted||!guideDialog.open)return;
     clear();
     reportMode='user-guide';
     incomeGrouping.hidden=true;
     tradeTicker.hidden=true;
     const title=document.createElement('h2');title.id='preview-title';title.textContent='Application User Guide';
     const content=document.createElement('article');content.className='user-guide-content';content.innerHTML=markup;
     pages.replaceChildren(title,content);
     pages.hidden=false;
     printFile=new File([pdf],pdfFilename(),{type:'application/pdf'});
     preparedPdfUrl=URL.createObjectURL(pdf);
     previewDownload.href=preparedPdfUrl;
     previewDownload.download=pdfFilename();
     previewDownload.hidden=false;
     printButton.hidden=combinedPdfAction;
     printStatus.textContent='';
     guideStatus.textContent='';
     guideRequest=undefined;
     guideDialog.close();
     preview.showModal();
     pages.scrollTop=0;
     get('preview-close').focus();
   }catch(error){
     if(!request.signal.aborted)guideStatus.textContent='Could not prepare the user guide. Try Preview report again.';
     request.abort();
   }finally{
     if(guideRequest===request){
       guideRequest=undefined;
       guidePreview.disabled=false;
     }
   }
 };
 function openTablePreview(snapshot, mode, pdfSnapshot=snapshot){
   clear();
   reportMode=mode;
   printStatus.textContent='';
   const isTradeSheet=mode==='trade-sheet';
   incomeGrouping.hidden=true;
   tradeTicker.hidden=true;
   const logo=document.createElement('img');logo.src='/apple-touch-icon.png';logo.width=44;logo.height=44;logo.alt='RHTC';
   const title=document.createElement('h2');title.id='preview-title';title.textContent=(isTradeSheet?'Trade Sheet for ':'Holdings Report for ')+snapshot.account;
   const caption=document.createElement('p');caption.textContent='As of '+snapshot.timestamp;
   const summary=document.createElement('p');
   summary.textContent=snapshot.rows.length?(isTradeSheet?'':snapshot.summary):'No holdings for this account.';
   const results=document.createElement('div');
   if(snapshot.note){
     const note=document.createElement('p');note.textContent='Totals exclude missing values ('+snapshot.note+').';results.append(note);
   }
   if(snapshot.rows.length){
     const table=document.createElement('table');table.className=isTradeSheet?'trade-sheet-table':'holdings-report-table';
     if(snapshot.dte_grouped)table.classList.add('trade-sheet-dte-grouped');
     const ledgerHeadings=new Set(isTradeSheet?['Shares held','Held','Action','Last','Action Value','DTE','# Calls','Contracts','Bid / Ask','Cost','Income','Return %','Assigned','Maximum']:[]);
     const header=table.createTHead().insertRow();
     const displayedHeadings=snapshot.headings.map(label=>isTradeSheet&&label==='Contracts'?'# Calls':label);
     for(const [index,label] of snapshot.headings.entries()){
       const cell=document.createElement('th');cell.scope='col';cell.textContent=displayedHeadings[index];
       if(ledgerHeadings.has(label))cell.classList.add('trade-sheet-number');
       header.append(cell);
     }
     const body=table.createTBody();
     const totalRows=new Set(snapshot.total_rows);
     const monthRows=new Set(isTradeSheet?snapshot.month_rows:[]);
     let shadeTicker=false;
     for(const [rowIndex,values] of snapshot.rows.entries()){
       const row=body.insertRow();
       if(monthRows.has(rowIndex)){
         row.className='trade-sheet-month';
         const cell=row.insertCell();
         cell.colSpan=snapshot.headings.length;
         cell.textContent=values[0];
         shadeTicker=false;
         continue;
       }
       const isTotal=totalRows.has(rowIndex);
       const isMonthSubtotal=isTotal&&isTradeSheet&&monthRows.size>0
         && (monthRows.has(rowIndex+1)||rowIndex===snapshot.rows.length-2);
       const isGrandTotal=isTotal&&values[0]==='Grand total';
       const spanTotal=isTradeSheet&&isTotal&&values[1]==='';
       if(isTotal)row.classList.add('trade-sheet-total');
       if(snapshot.dte_grouped&&values[0]==='DTE subtotal')row.classList.add('trade-sheet-dte-subtotal');
       if(isTradeSheet&&!snapshot.dte_grouped&&shadeTicker&&!isGrandTotal&&!isMonthSubtotal)row.classList.add('trade-sheet-gold');
       values.forEach((value,index)=>{
         if(spanTotal&&index===1)return;
         const cell=row.insertCell();cell.dataset.label=displayedHeadings[index];cell.textContent=value;
         if(ledgerHeadings.has(snapshot.headings[index]))cell.classList.add('trade-sheet-number');
         if(isTradeSheet&&/^\s*(?:[-−]\$?|\$[-−])\d[\d,]*(?:\.\d+)?%?\s*$/.test(value)){
           cell.classList.add('trade-sheet-negative');
         }
         if(spanTotal&&index===0)cell.colSpan=2;
       });
       if(isTotal&&!isGrandTotal)shadeTicker=!shadeTicker;
     }
     results.append(table);
   }
   pages.replaceChildren(logo,title,caption);
   if(isTradeSheet)pages.append(tradeSheetOrderControl(pdfSnapshot));
   if(summary.textContent)pages.append(summary);
   pages.append(results);
   pages.hidden=false;
   previewDownload.hidden=!snapshot.rows.length;
   previewDownload.removeAttribute('href');
   previewDownload.download=pdfFilename();
   printButton.hidden=combinedPdfAction&&Boolean(snapshot.rows.length);
   if(!preview.open){
     preview.showModal();
     get('preview-close').focus();
   }
   pages.scrollTop=0;
   if(snapshot.rows.length)void prepareTablePdf(pdfSnapshot,mode);
 }
 async function prepareTablePdf(snapshot,mode){
   const request=new AbortController();printRequest=request;
   try{
     printStatus.textContent='Preparing PDF…';
     previewDownload.hidden=true;
     const endpoint=mode==='trade-sheet'?'/options/api/trade-sheet/pdf':'/options/api/holdings-report/pdf';
     const response=await fetch(endpoint,{
       method:'POST',credentials:'same-origin',signal:request.signal,headers:{'Content-Type':'application/json'},
       body:JSON.stringify(snapshot)
     });
     if(request.signal.aborted)return;
     if(response.status===401){
       const signIn=document.createElement('a');
       signIn.href='/options/login';
       signIn.target='_blank';
       signIn.rel='noopener';
       signIn.className='trade-action';
       signIn.textContent='Sign in';
       const retry=document.createElement('button');
       retry.type='button';
       retry.className='trade-action';
       retry.textContent='Retry PDF';
       retry.onclick=()=>void prepareTablePdf(snapshot,mode);
       printButton.hidden=false;
       printStatus.replaceChildren('Dashboard sign-in expired. Sign in, then retry the PDF. ',signIn,' ',retry);
       return;
     }
     if(!response.ok||!response.headers.get('Content-Type')?.includes('application/pdf')){
       throw Error('PDF unavailable (HTTP '+response.status+').');
     }
     const blob=await response.blob();
     if(request.signal.aborted)return;
     preparedPdfUrl=URL.createObjectURL(blob);
     previewDownload.href=preparedPdfUrl;
     previewDownload.hidden=false;
     if(appleMobile)setInlinePrintPdf(preparedPdfUrl);
     else if(typeof File==='function')printFile=new File([blob],pdfFilename(),{type:'application/pdf'});
     printStatus.textContent='';
   }catch(error){
     if(!request.signal.aborted){
       printButton.hidden=false;
       previewDownload.hidden=!preparedPdfUrl;
       printStatus.textContent=error.message+' Use Print report to print or save.';
     }
   }finally{
     if(!request.signal.aborted){printButton.disabled=false;printRequest=undefined;}
   }
 }
 holdingsTrigger.addEventListener('click',()=>openTablePreview(holdingsReportSnapshot(),'holdings'));
 function tradeSheetOrderControl(snapshot){
   const label=document.createElement('label');
   label.textContent='Order by ';
   const select=document.createElement('select');
   select.className='trade-action';
   for(const column of ['Ticker','Held','Last','DTE','Cost','Income','Return %']){
     for(const descending of [false,true]){
       const direction=column==='Ticker'?(descending?'Z–A':'A–Z'):(descending?'High to low':'Low to high');
       select.add(new Option(column+' · '+direction,JSON.stringify([column,descending])));
     }
   }
   const currentOrder=JSON.stringify([snapshot.order_by,snapshot.descending]);
   select.value=currentOrder;
   select.onchange=async()=>{
     const [order_by,descending]=JSON.parse(select.value);
     select.disabled=true;
     try{
       await showTradeSheet({...snapshot,order_by,descending},select);
     }catch(error){
       select.value=currentOrder;
       printStatus.textContent=error.message;
     }finally{
       select.disabled=false;
     }
   };
   label.append(select);
   return label;
 }
 async function showTradeSheet(snapshot, previousControl){
   const response=await fetch('/options/api/trade-sheet/pdf?preview_table=true',{
     method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},
     body:JSON.stringify(snapshot)
   });
   if(!response.ok)throw Error(response.status===401?'Dashboard sign-in expired. Sign in and reopen the Trade Sheet.':'Trade Sheet preview unavailable.');
   const table=await response.json();
   if(previousControl?(!preview.open||!previousControl.isConnected):preview.open)return;
   setInlinePrintPdf();
   if(preparedPdfUrl)URL.revokeObjectURL(preparedPdfUrl);
   preparedPdfUrl=undefined;
   openTablePreview({...snapshot,...table},'trade-sheet',snapshot);
   if(previousControl)pages.querySelector('select').focus();
 }
 tradeSheetTrigger.addEventListener('click',async()=>{
   if(tradeSheetTrigger.getAttribute('aria-busy')==='true')return;
   const snapshot={...tradeSheetSnapshot(),order_by:'Income',descending:true};
   if(!snapshot.rows.length)return;
   tradeSheetTrigger.setAttribute('aria-busy','true');
   try{
     await showTradeSheet(snapshot);
   }catch(error){
     alert(error.message);
   }finally{
     tradeSheetTrigger.removeAttribute('aria-busy');
   }
 });
 function pdfFilename(){if(reportMode==='federal-tax')return 'RHTC_Federal_Tax_Filing_Guideline_'+year.value+'.pdf';if(reportMode==='trade-sheet')return 'RHTC_Trade_Sheet.pdf';if(reportMode==='user-guide')return 'RHTC_User_Guide.pdf';if(reportMode==='holdings')return 'RHTC_Holdings_Report.pdf';if(isCash())return 'RHTC_Cash_Activity_Report.pdf';return (reportMode==='trade'?'RHTC_Trade_Report_':reportMode==='open-tax'?'RHTC_Open_Tax_Lots_':isWeekly()?(reportMode==='weekly-detail'?'RHTC_'+incomeGrouping.selectedOptions[0].text+'_Income_Detail_Report_':'RHTC_Weekly_Income_Summary_Report_'):'RHTC_Form_8949_')+(year.value==='0'?(reportMode==='trade'?'All':'Latest'):year.value)+(reportMode==='ticker-tax'?'_'+tickerInput.value.trim().toUpperCase():'')+'.pdf';}
 async function fetchPdf(url,signal){
   const response=await fetch(url,{signal,cache:'no-store'});
   if(!response.ok||!response.headers.get('Content-Type')?.includes('application/pdf'))throw Error('PDF unavailable');
   return response.blob();
 }
 async function preparePrintFile(url,filename){
   const request=new AbortController();
   printRequest=request;
   try{
     const blob=await fetchPdf(url,request.signal);
     if(!request.signal.aborted)printFile=new File([blob],filename,{type:'application/pdf'});
   }catch{
     // The download link remains available if preparing the shareable file fails.
   }finally{
     if(!request.signal.aborted){
       printRequest=undefined;
     }
   }
 }
 async function savePdf(event){
   if((reportMode==='holdings'||reportMode==='trade-sheet')&&!preparedPdfUrl){
     event.preventDefault();
     return;
   }
   const url=event.currentTarget.href;
   const file=printFile;
   const feedback=printStatus;
   if(!combinedPdfAction&&window.showSaveFilePicker&&(reportMode!=='recommended-trade'||!file||!navigator.canShare?.({files:[file]}))){
     event.preventDefault();
     try{
       const handle=await window.showSaveFilePicker({
         suggestedName:event.currentTarget.download,
         types:[{description:'PDF document',accept:{'application/pdf':['.pdf']}}]
       });
       const blob=file||await fetchPdf(url);
       const writer=await handle.createWritable();
       await writer.write(blob);
       await writer.close();
       feedback.textContent='PDF saved.';
     }catch(error){
       if(error.name!=='AbortError')feedback.textContent='Could not save the PDF. Please try again.';
     }
     return;
   }
   if(printFile&&navigator.canShare?.({files:[printFile]})){
     event.preventDefault();
     feedback.textContent='Choose Print or Save to Files.';
     try{await navigator.share({files:[printFile]});}
     catch(error){
       if(error.name!=='AbortError')feedback.textContent='Could not open PDF options. Please try again.';
     }
   }else if(printRequest&&!printRequest.signal.aborted){
     event.preventDefault();
     feedback.textContent='Preparing the PDF. Try again in a moment.';
   }
 }
 previewDownload.onclick=savePdf;
 function expanded(active){
   preview.classList.toggle('expanded',active);
   expand.textContent=active?'Exit full screen':'Full screen';
   expand.setAttribute('aria-pressed',String(active));
 }
 expand.onclick=()=>expanded(!preview.classList.contains('expanded'));
 printButton.onclick=()=>window.print();
 function closePreview(){
   preview.close();
   if(reportMode==='recommended-trade'){
     recommendedTradeTrigger?.focus();
     recommendedTradeTrigger=undefined;
     return;
   }
   if(reportMode==='user-guide'){
     guideDialog.showModal();
     guidePreview.focus();
     return;
   }
   if(reportMode==='holdings'||reportMode==='trade-sheet'){
     const trigger=reportMode==='trade-sheet'?tradeSheetTrigger:holdingsTrigger;
     clear();
     trigger.focus();
     return;
   }
   dialog.showModal();
   get('trade-preview-open').focus();
 }
 get('preview-close').onclick=closePreview;
 preview.addEventListener('cancel',event=>{event.preventDefault();closePreview();});
 get('preview-return').onclick=()=>{if(reportMode==='trade-sheet'||reportMode==='recommended-trade'){closePreview();return;}preview.close();clear();if(reportMode==='holdings')window.hideSymbols();get('guide-menu-toggle').focus();};
 preview.addEventListener('close',()=>{
   setInlinePrintPdf();
   if(preparedPdfUrl){
     URL.revokeObjectURL(preparedPdfUrl);
     preparedPdfUrl=undefined;
   }
   incomeParams=undefined;
   cashDetails.hidden=true;
   cashDuplicates.hidden=true;
   tradeTicker.hidden=true;
   tradeTicker.onchange=null;
   tradeTicker.disabled=false;
   incomeGrouping.hidden=true;
   cashNoteFilter.hidden=true;
   printRequest?.abort();
   printRequest=undefined;
   printFile=undefined;
   printStatus.textContent='';
   expanded(false);pages.replaceChildren();pages.hidden=true;
 });
 get('trade-close').onclick=()=>{dialog.close();get('guide-menu-toggle').focus();};dialog.addEventListener('close',()=>{if(!preview.open&&!dialog.open)clear();});
 function showIncomeReport(results,params,data){
  const periods=data.income_periods||data.weeks||[];
  const grouping=params.grouping||'weekly';
  const periodHeading=incomePeriodHeadings[grouping];
  if(!periods.length){showReport(results,params,'No completed tax lots for this account and tax year.',false);return;}
  const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
  const wrap=document.createElement('div');
  wrap.style.overflowX='auto';
  const table=document.createElement('table');
  table.style.cssText='width:100%;min-width:540px;text-align:left';
  const header=table.createTHead().insertRow();
  const showYear=params.year==='0'&&
   new Set(periods.map(period=>period.dates.split(' | ')[0])).size>1;
  const periodColumn=showYear?1:0;
  const numericStart=periodColumn+2;
  const labels=[...(showYear?['Year']:[]),periodHeading,'Date range','Closed lots','Proceeds','Cost basis','Net gain/loss'];
  labels.forEach((label,index)=>{
   const cell=document.createElement('th');
   cell.textContent=label;
   if(index>=numericStart)cell.style.textAlign='right';
   header.append(cell);
  });
  const body=table.createTBody();
  let previousYear;
  const markIncomeLoss=(element,value)=>{
   if(reportMode==='weekly-detail' && typeof value==='string' && value.startsWith('-$')){
    element.classList.add('income-detail-negative');
   }
  };
  function addPeriod(period,level=0){
   const row=body.insertRow();
   const periodType=level===0?periodHeading:period.week?'Week':'Month';
   const periodName=period.label??(level?'Week '+period.week:period.week);
   if(level)row.classList.add('income-period-child');
   if(level===2)row.classList.add('income-period-grandchild');
   const amounts=['proceeds','basis','gain'].map(key=>period[key]==null?'—':dollars.format(Number(period[key])));
   let dates=period.dates;
   const yearCells=showYear?['']:[];
   if(showYear&&!level){
    const [calendarYear,range]=dates.split(' | ');
    yearCells[0]=calendarYear===previousYear?'':calendarYear;
    previousYear=calendarYear;
    dates=range;
   }
   [...yearCells,periodName,dates,period.count,...amounts].forEach((value,index)=>{
    const cell=row.insertCell();
    cell.dataset.label=index===periodColumn?periodType:labels[index];
    cell.textContent=value;
    if(index>=numericStart)cell.style.textAlign='right';
    markIncomeLoss(cell,value);
   });

   const children=(period.children||[]).map(child=>addPeriod(child,level+1));
   let expanded=false;
   if(children.length){
    const toggle=document.createElement('button');
    toggle.type='button';
    toggle.className='trade-action income-period-toggle';
    toggle.textContent=periodName;
    toggle.setAttribute('aria-expanded','false');
    toggle.onclick=()=>{
     expanded=!expanded;
     toggle.setAttribute('aria-expanded',String(expanded));
     children.forEach(setVisible=>setVisible(expanded));
    };
    row.cells[periodColumn].replaceChildren(toggle);
   }
   row.hidden=level!==0;
   return visible=>{
    row.hidden=!visible;
    children.forEach(setVisible=>setVisible(visible&&expanded));
   };
  }
  periods.forEach(period=>addPeriod(period));
  const footer=table.createTFoot().insertRow();
  const totalLabel=document.createElement('th');
  totalLabel.scope='row';
  totalLabel.colSpan=numericStart;
  totalLabel.textContent='Total';
  footer.append(totalLabel);
  const totals=data.totals;
  const amounts=['proceeds','basis','gain'].map(key=>totals[key]==null?'—':dollars.format(Number(totals[key])));
  [totals.count,...amounts].forEach((value,index)=>{
   const cell=footer.insertCell();
   cell.dataset.label=labels[index+numericStart];
   cell.textContent=value;
   cell.style.textAlign='right';
   markIncomeLoss(cell,value);
  });
  for(const cell of footer.cells){
   cell.style.fontWeight='700';
   cell.style.borderTop='2px solid #c6a45c';
  }
  wrap.append(table);
  results.append(wrap);
  if(reportMode==='weekly-detail'){
   const columns=['Description','Acquired','Sold','Proceeds','Cost basis','Code','Adjustment','Net gain/loss'];
   for(const period of periods){
    if(!period.lots?.length)continue;
    const heading=document.createElement('h3');
    const periodLabel=period.label??('Week '+period.week);
    const gain=document.createElement('span');
    gain.textContent=period.gain==null?'—':dollars.format(Number(period.gain));
    markIncomeLoss(gain,gain.textContent);
    heading.append(periodLabel+' · '+period.dates+' · Net gain/loss ',gain);
    const container=document.createElement('div');
    container.style.overflowX='auto';
    const detail=document.createElement('table');
    detail.style.cssText='width:100%;min-width:760px';
    const header=detail.createTHead().insertRow();
    columns.forEach((label,index)=>{
     const cell=document.createElement('th');
     cell.textContent=label;
     if(index>=3 && index!==5)cell.style.textAlign='right';
     header.append(cell);
    });
    const lotBody=detail.createTBody();
    const addLotRow=(lot,subtotal=false)=>{
     const row=lotBody.insertRow();
     if(subtotal)row.className='weekly-ticker-subtotal';
     ['description','acquired','sold','proceeds','basis','code','adjustment','gain'].forEach((key,index)=>{
      const cell=row.insertCell();
      const numeric=index>=3 && index!==5;
      cell.dataset.label=columns[index];
      cell.textContent=lot[key]==null||lot[key]===''?'—':numeric?dollars.format(Number(lot[key])):lot[key];
      if(numeric){
       cell.style.textAlign='right';
       markIncomeLoss(cell,cell.textContent);
      }
     });
    }
    for(const group of period.ticker_groups){
     group.lots.forEach(lot=>addLotRow(lot));
     addLotRow({...group,description:(group.ticker||'Unknown ticker')+' subtotal'},true);
    }
    container.append(detail);
    results.append(heading,container);
   }
  }
  showReport(results,params,(grouping==='weekly'?'Weeks 1–'+periods.length+' by closing date':'Grouped by closing '+periodHeading.toLowerCase())+' · All tickers',true);
 }
 async function transactionRemovalRequest(path,params,payload){
   const response=await fetch('/options/api/trade-report/'+path+(params?'?'+new URLSearchParams(params):''),{
     cache:'no-store',
     ...(payload?{method:'POST',headers:{'Content-Type':'application/json','X-RHTC-Confirm':'remove-transactions'},body:JSON.stringify(payload)}:{})
   });
   if(response.status===401)throw Error('Sign in again to manage transactions.');
   const result=await response.json();
   if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Unable to remove transactions.');
   return result;
 }
 function showTransactionPreview(params,data,ticker=''){
   const groupLabel=key=>data.group_labels?.[key]||key;
   const tickers=Object.keys(data.groups).sort((a,b)=>groupLabel(a).localeCompare(groupLabel(b)));
   tradeTicker.setAttribute('aria-label',params.account===allIncomeAccounts?'Account and ticker':'Transaction ticker');
   tradeTicker.replaceChildren(new Option(params.account===allIncomeAccounts?'All account groups':'All tickers',''),...tickers.map(key=>new Option(groupLabel(key),key)));
   tradeTicker.value=tickers.includes(ticker)?ticker:'';
   tradeTicker.onchange=()=>showTransactions({...params,ticker:tradeTicker.value},data);
   tradeTicker.onchange();
 }
 function transactionRemovalTools(params,heading){
   const tools=document.createElement('div');tools.className='transaction-remove-tools';
   const deleteButton=document.createElement('button'),purgeButton=document.createElement('button');
   for(const button of [deleteButton,purgeButton]){
     button.type='button';button.className='trade-action';tools.append(button);
   }
   purgeButton.classList.add('transaction-purge');purgeButton.textContent='Purge ticker';
   const selected=new Map(),checks=[];
   let busy=false;
   const isCurrent=()=>preview.open&&heading.isConnected;
   function update(){
     deleteButton.disabled=busy||!selected.size;
     deleteButton.textContent='Delete selected'+(selected.size?' ('+selected.size+')':'');
     purgeButton.disabled=busy;
     for(const check of checks)check.disabled=busy;
   }
   async function remove(operation){
     if(busy||(operation==='delete'&&!selected.size))return;
     const {account,ticker,year}=params;
     const scope={account,ticker};
     busy=true;tradeTicker.disabled=true;update();
     let deleted=0;
     try{
       let payload={...scope,operation};
       if(operation==='purge'){
         const {count,snapshot}=await transactionRemovalRequest('purge-preview',scope);
         if(!isCurrent())return;
         if(!count)throw Error('No transactions remain for this account and ticker. Reopen the report.');
         if(!confirm('Permanently purge all '+count+' transactions for '+ticker+' in account '+account+' across all years? This includes stock, options, and other activity recorded with this ticker.'))return;
         payload.snapshot=snapshot;
       }else{
         if(!confirm('Permanently delete '+selected.size+' selected transactions for '+ticker+' in account '+account+'?'))return;
         payload={...payload,year:Number(year),ids:[...selected.values()]};
       }
       ({deleted}=await transactionRemovalRequest('remove',null,payload));
       if(!isCurrent())return;
       const {ticker:activeTicker,...reportParams}=params;
       const refreshed=await request('?'+new URLSearchParams({...reportParams,selection:'true'}));
       if(isCurrent()){
         showTransactionPreview(reportParams,refreshed,activeTicker);
         tradeTicker.disabled=false;
         printStatus.textContent=deleted+' transactions removed from '+account+' · '+ticker+'.';
       }
     }catch(error){
       if(isCurrent()){
         if(deleted){
           closePreview();
           status.textContent=deleted+' transactions removed. Choose Preview report to reload the listing.';
         }else printStatus.textContent=error.message;
       }
     }finally{
       if(isCurrent())tradeTicker.disabled=false;
       busy=false;update();
     }
   }
   deleteButton.onclick=()=>remove('delete');
   purgeButton.onclick=()=>remove('purge');
   update();
   return {tools,checkbox(key,values){
     const label=document.createElement('label');label.className='transaction-select';
     const check=document.createElement('input');check.type='checkbox';
     check.setAttribute('aria-label','Select '+values[1]+' '+values[2]+' on '+values[0]);
     check.addEventListener('change',()=>{
       if(check.checked)selected.set(check,key);
       else selected.delete(check);
       update();
     });
     checks.push(check);label.append(check);return label;
   }};
 }
 function showTransactions(params,data){
   const results=document.createElement('div');
   let count=0;
   for(const [ticker,rows] of Object.entries(data.groups)){
    if(params.ticker&&ticker!==params.ticker)continue;
    const groupLabel=data.group_labels?.[ticker]||ticker;
    const title=document.createElement('h3');title.textContent=groupLabel+' ('+rows.length+')';
    const heading=document.createElement('div');heading.className='transaction-heading';heading.append(title);
    const keys=data.row_ids?.[ticker];
    const removal=params.ticker&&ticker!=='Unspecified ticker'&&keys?.length===rows.length
      ?transactionRemovalTools(params,heading):null;
    if(removal)heading.append(removal.tools);
    results.append(heading);
    for(const line of data.summaries[ticker].filter(line=>line.endsWith(' | OPEN'))){const summary=document.createElement('p');summary.textContent=line;results.append(summary);}
    const wrap=document.createElement('div');wrap.style.overflowX='auto';const table=document.createElement('table');table.className='transaction-columns';table.style.cssText='width:100%;min-width:620px;text-align:left;border-spacing:8px';wrap.append(table);results.append(wrap);
    const header=table.createTHead().insertRow();for(const label of ['Date','Action','Security','Quantity','Price ($)','Amount ($)']){const th=document.createElement('th');th.textContent=label;header.append(th);}
    const body = table.createTBody();
    const dollars = new Intl.NumberFormat('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
    let totalCents = 0;
    let amountCount = 0;
    for (const [rowIndex,values] of rows.entries()) {
      count++;
      const row = body.insertRow();
      const labels = ['Date','Action','Security','Quantity','Price ($)','Amount ($)'];
      values.forEach((value, index) => {
        const cell = row.insertCell();
        cell.dataset.label = labels[index];
        const missing = value == null || value === '';
        const monetary = index === 4 || index === 5;
        cell.textContent = missing ? '—' : monetary ? dollars.format(value) : value;
        if(index===0&&removal)cell.prepend(removal.checkbox(keys[rowIndex],values));
        if (monetary) cell.style.textAlign = 'right';
        if (index === 5 && !missing) {
          const amount = Number(value);
          totalCents += Math.sign(amount) * Math.round((Math.abs(amount) + Number.EPSILON) * 100);
          amountCount++;
        }
      });
    }
    const subtotal = table.createTFoot().insertRow();
    const label = document.createElement('th');
    label.colSpan = 5;
    label.scope = 'row';
    label.textContent = groupLabel + ' net amount total ($)';
    subtotal.append(label);
    const total = subtotal.insertCell();
    total.style.textAlign = 'right';
    total.style.fontWeight = 'bold';
    total.textContent = amountCount ? dollars.format(totalCents / 100) : '—';
   }
   showReport(results,params,count?count+' trades, oldest first within each ticker.':'No trades match the selected filters.',Boolean(count));
 }
 get('trade-filters').onsubmit=async e=>{
  e.preventDefault();
  if(previewButton.disabled)return;
  clear();
  const next=sequence;
  const results=document.createElement('div');
  previewButton.disabled=true;
  status.textContent='Loading report…';
  try{const params={account:account.value,year:year.value};
   if(reportMode==='trade'){
     const types=selectedTransactionTypes(),tickers=selectedListingTickers();
     if(types.length)params.transaction_types=types.join(',');
     if(tickers.length)params.tickers=tickers.join(',');
   }
   if(usesAccountPicker()){
     const selected=selectedIncomeAccounts();
     params.account=selected[0];
     if(isCash()||selected.length>1){
       delete params.account;
       params.accounts=selected;
     }
     if(isWeekly())params.weekly_income='true';
   }
   if(reportMode==='weekly-detail')params.weekly_detail='true';
   if(isCash())params.grouping='weekly';
   if(reportMode==='ticker-tax')params.ticker=tickerInput.value.trim().toUpperCase();
   const data=await request('?'+reportQuery(reportMode==='trade'?{...params,selection:'true'}:params));if(next!==sequence||!dialog.open)return;
   if(reportMode==='federal-tax'){
    for(const section of data.sections){
     const heading=document.createElement('h3');heading.textContent=section.title;results.append(heading);
     const list=document.createElement('ul');
     for(const item of section.items){
      const entry=document.createElement('li');entry.textContent=item;list.append(entry);
     }
     results.append(list);
    }
    showReport(results,params,data.classification,true);
    return;
   }
   if(isCash()){
    showCashReport(results,params,data);
    return;
   }
   if(reportMode==='open-tax'){
    const rows=data.lots||[],labels=['Ticker / security','Side','Date acquired','Holding period','Open quantity','Cost/Premium','Per unit'];
    const selected=new Map();
    const deleteButton=document.createElement('button');deleteButton.type='button';deleteButton.className='trade-action';deleteButton.textContent='Delete selected';deleteButton.disabled=true;deleteButton.style.cssText='background:#e2c778;color:#171717;min-height:44px;margin:8px 0';
    const deleteTools=document.createElement('div');deleteTools.className='active-lot-delete-tools';deleteTools.append(deleteButton);
    const deletionNote=document.createElement('span');deletionNote.textContent=' Select fully open, unprotected trades to delete. Historical and partially closed lots are protected.';deleteTools.append(deletionNote);results.append(deleteTools);
    const updateSelection=()=>{deleteButton.disabled=!selected.size;deleteButton.textContent='Delete selected'+(selected.size?' ('+selected.size+')':'');};
    deleteButton.onclick=async()=>{if(!selected.size)return;const ids=[...selected.keys()];if(!confirm('Permanently delete the imported transactions for these active lots from account '+params.account+'?\n\n'+[...selected.values()].join('\n')+'\n\nOnly fully open original transactions can be deleted. Completed trades are protected. This cannot be undone.'))return;deleteButton.disabled=true;const checks=results.querySelectorAll('.active-lot-select');checks.forEach(c=>c.disabled=true);try{const response=await fetch('/options/api/open-tax-lot-report/delete',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({account:params.account,year:Number(params.year),ids})});const result=await response.json();if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Unable to delete selected trades.');closePreview();get('trade-filters').requestSubmit();}catch(error){alert(error.message);checks.forEach(c=>c.disabled=c.dataset.protected==='true');updateSelection();}};
    const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
    if(rows.length){
     const wrap=document.createElement('div');wrap.style.overflowX='auto';
     const table=document.createElement('table');table.className='open-lot-columns';table.style.cssText='width:100%;min-width:760px;text-align:left;border-spacing:8px';wrap.append(table);results.append(wrap);
     const head=table.createTHead().insertRow();for(const label of labels){const th=document.createElement('th');th.textContent=label;head.append(th);}
     const body=table.createTBody(),footer=table.createTFoot(),quantityFormat=new Intl.NumberFormat('en-US',{maximumFractionDigits:6});
     const contractSecurity=lot=>lot.description.split(/\s+/).slice(2).join(' ');
     const groupKey=lot=>lot.amount_type==='Cost'||lot.amount_type==='Proceeds'?'stock:'+lot.ticker:lot.amount_type==='Premium'?'contract:'+lot.ticker+':'+contractSecurity(lot):null;
     const sumQuantity=group=>group.reduce((sum,lot)=>sum+(Number(lot.quantity)||0),0),sumAmount=group=>group.reduce((sum,lot)=>sum+(Number(lot.amount)||0),0);
     const addSubtotal=(group)=>{
      const longLots=group.filter(lot=>lot.amount_type==='Cost'),shortLots=group.filter(lot=>lot.amount_type==='Premium'&&lot.side==='short');
      const addTotal=(title,quantity,amount,unit)=>{const row=footer.insertRow(),label=row.insertCell();row.style.backgroundColor='#f7f3e8';label.colSpan=4;label.textContent=title;label.style.fontWeight='700';const qtyCell=row.insertCell();qtyCell.textContent=quantityFormat.format(quantity);qtyCell.style.textAlign='right';qtyCell.style.fontWeight='700';const amountCell=row.insertCell();amountCell.textContent=dollars.format(amount);amountCell.style.textAlign='right';amountCell.style.fontWeight='700';const unitCell=row.insertCell();unitCell.textContent=dollars.format(unit);unitCell.style.textAlign='right';unitCell.style.fontWeight='700';};
      if(longLots.length){const quantity=sumQuantity(longLots),amount=sumAmount(longLots);addTotal('Total Long · '+group[0].ticker,quantity,amount,quantity?amount/quantity:0);}
      if(shortLots.length){const quantity=sumQuantity(shortLots),amount=sumAmount(shortLots),security=contractSecurity(shortLots[0]);addTotal('Total Short · '+group[0].ticker+' · '+security,quantity,amount,quantity?amount/(quantity*100):0);}
     };
     let activeKey=null,activeLots=[];
     for(const lot of rows){
      const key=groupKey(lot);if(key!==activeKey){if(activeLots.length)addSubtotal(activeLots);activeKey=key;activeLots=[];}
      const row=body.insertRow(),values=[lot.ticker+' · '+lot.description,lot.side,lot.acquired,lot.term,lot.quantity,lot.amount,lot.unit_amount];values.forEach((value,index)=>{const cell=row.insertCell();cell.dataset.label=labels[index];cell.textContent=value==null||value===''?'—':index===5||index===6?dollars.format(Number(value)):value;if(index===0){const check=document.createElement('button');check.type='button';check.className='active-lot-select';check.value=lot.delete_id||'';check.dataset.protected=String(lot.deletable!==true||!check.value);check.disabled=check.dataset.protected==='true';check.setAttribute('aria-pressed','false');check.setAttribute('aria-label','Select '+lot.description+' acquired '+lot.acquired);check.textContent='☐';check.style.cssText='display:inline-flex;align-items:center;justify-content:center;width:44px;height:44px;min-width:44px;vertical-align:middle;margin:0 8px 0 0;border:2px solid #987c38;border-radius:8px;background:#f7f3e8;color:#302719;font-size:26px;touch-action:manipulation;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;cursor:pointer';cell.style.userSelect='none';cell.style.webkitUserSelect='none';check.onclick=event=>{event.preventDefault();event.stopPropagation();if(check.disabled||lot.deletable!==true||!check.value)return;const active=!selected.has(check.value);if(active)selected.set(check.value,lot.description+' · '+lot.acquired);else selected.delete(check.value);check.setAttribute('aria-pressed',String(active));check.textContent=active?'✓':'☐';check.style.background=active?'#e2c778':'#f7f3e8';updateSelection();};if(check.disabled){check.style.opacity='.5';check.style.cursor='not-allowed';check.textContent='🔒';check.title=lot.delete_reason||'Refresh report to obtain deletion eligibility';check.setAttribute('aria-label',check.title);const note=document.createElement('span');note.textContent=' · Protected: '+check.title;cell.append(note);}cell.prepend(check);}if(index>=4)cell.style.textAlign='right';});
      if(key)activeLots.push(lot);
     }
     if(activeLots.length)addSubtotal(activeLots);
    }
    showReport(results,params,rows.length?rows.length+' open lots as of '+(params.year==='0'?'the latest available transaction':params.year+' year-end')+'.':'No open tax lots for this account as of the selected year-end.',Boolean(rows.length));
    return;
   }
   if(isWeekly()){
    showIncomeReport(results,params,data);
    return;
   }
   if(reportMode!=='trade'){
    const rows=data.lots||[],labels=['(a) Description','(b) Date acquired','(c) Date sold','(d) Proceeds','(e) Cost or other basis','(f) Code','(g) Adjustment','(h) Gain or loss'];
    const dollars=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'});
    const sections=[['short','Part I - Short-term transactions (held 1 year or less)'],['long','Part II - Long-term transactions (held more than 1 year)']];
    for(const [term,titleText] of sections){const termRows=rows.filter(lot=>lot.term===term);if(!termRows.length)continue;const title=document.createElement('h3');title.textContent=titleText;results.append(title);const wrap=document.createElement('div');wrap.style.overflowX='auto';const table=document.createElement('table');table.className='tax-lot-columns';table.style.cssText='width:100%;min-width:850px;text-align:left;border-spacing:8px';wrap.append(table);results.append(wrap);const head=table.createTHead().insertRow();for(const label of labels){const th=document.createElement('th');th.textContent=label;head.append(th);}const body=table.createTBody();for(const [index,lot] of termRows.entries()){const tr=body.insertRow();const nextLot=termRows[index+1];if(nextLot&&lot.sold!==nextLot.sold)tr.classList.add('tax-date-divider');const values=[lot.description,lot.acquired,lot.sold,lot.proceeds,lot.basis,lot.code,lot.adjustment,lot.gain];values.forEach((value,i)=>{const td=tr.insertCell();td.dataset.label=labels[i];const blankField=(i===5||i===6)&&!value;const dateValue=(i===1||i===2)&&value?value.split('-').slice(1).concat(value.split('-')[0]).join('/'):value;td.textContent=blankField?'':value==null||value===''?'—':i===3||i===4||i===6||i===7?dollars.format(Number(value)):dateValue;if(i>=3&&i!==5)td.style.textAlign='right';});}}
    if(rows.length){const heading=document.createElement('h3');heading.textContent='Capital gain/(loss) totals';results.append(heading);const wrap=document.createElement('div');wrap.style.overflowX='auto';const table=document.createElement('table');table.className='tax-total-columns';table.style.cssText='width:100%;min-width:560px;text-align:left;border-spacing:8px';wrap.append(table);results.append(wrap);const header=table.createTHead().insertRow();for(const label of ['Holding period','Proceeds','Cost or basis','Net gain/(loss)']){const th=document.createElement('th');th.textContent=label;header.append(th);}const body=table.createTBody();for(const [term,label] of [['short','Short-term'],['long','Long-term']]){const values=data.summary?.[term]||{};const tr=body.insertRow();const termCell=tr.insertCell();termCell.textContent=label;termCell.dataset.label='Holding period';for(const [key,column] of [['proceeds','Proceeds'],['basis','Cost or basis'],['gain','Net gain/(loss)']]){const td=tr.insertCell();td.dataset.label=column;td.style.textAlign='right';td.textContent=values[key]==null?'—':dollars.format(Number(values[key]));}}}
    showReport(results,params,rows.length?rows.length+' completed tax lots. Matched FIFO using the full account history; open lots are omitted.':'No completed tax lots match the selected filters.',Boolean(rows.length));
    return;
   }
   showTransactionPreview(params,data);
  }catch(error){
   if(next===sequence&&dialog.open)status.textContent=error.message;
  }finally{
   if(next===sequence)updatePreviewButton();
  }
 };
})();
