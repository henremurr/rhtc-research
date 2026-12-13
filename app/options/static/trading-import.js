const importForm=document.querySelector('#history-import-form');
const file=document.querySelector('#file'),account=document.querySelector('#account'),statusText=document.querySelector('#import-status'),button=importForm.querySelector('button');
const broker=document.querySelector('#broker'),savedAccount=document.querySelector('#saved-account');
const guides={'Fidelity IRA':'Fidelity Accounts History CSV. Leave Account ID blank to use the account numbers in the CSV, or enter an account number to import only its matching rows.',Fidelity:'Fidelity account history CSV. Run Date sets the trade date and Amount ($) supplies the cash movement.',Schwab:'Schwab transaction history CSV. Date sets the trade date, Amount supplies the cash movement, and Fees & Comm maps to fees.',Vanguard:'Vanguard transaction history CSV. Trade Date sets the trade date, Transaction Type maps to action, Shares maps to quantity, and Net Amount supplies the cash movement.'};
function showFormat(){account.required=broker.value!=='Fidelity IRA';account.placeholder=account.required?'Enter an account ID':'Optional for Fidelity IRA';document.querySelector('#format-help').textContent=Object.hasOwn(guides,broker.value)?guides[broker.value]:'Use a CSV with the headings and number format saved for this format.';}
let accountsRequest=0;
function syncAccountSelection(){savedAccount.value=account.value.trim().toUpperCase();if(!savedAccount.value)savedAccount.selectedIndex=0;}
async function loadAccounts(){
  const request=++accountsRequest;
  savedAccount.replaceChildren(new Option('Loading accounts…',''));
  savedAccount.disabled=true;
  try{
    const response=await fetch('/options/api/trading-import/accounts?'+new URLSearchParams({broker:broker.value}),{cache:'no-store'});
    if(!response.ok)throw Error('Could not load accounts');
    const {accounts}=await response.json();
    if(request!==accountsRequest)return;
    savedAccount.replaceChildren(new Option(accounts.length?'Select an account':'No saved accounts',''),...accounts.map(id=>new Option(id,id)));
    savedAccount.disabled=!accounts.length;
    syncAccountSelection();
  }catch{
    if(request===accountsRequest)savedAccount.replaceChildren(new Option('Saved accounts unavailable',''));
  }
}
savedAccount.onchange=()=>{account.value=savedAccount.value;statusText.textContent='';};
account.oninput=()=>{syncAccountSelection();statusText.textContent='';};
broker.onchange=()=>{showFormat();file.value='';account.value='';statusText.textContent='';loadAccounts();};
showFormat();loadAccounts();
file.onchange=()=>{
  const match=file.files[0]?.name.match(/History_for_Account_([a-z0-9]+)/i);
  if(broker.value==='Fidelity'&&!account.value.trim()&&match)account.value=match[1];
  syncAccountSelection();
  statusText.textContent='';
};
importForm.onsubmit=async event=>{event.preventDefault();button.disabled=true;statusText.textContent='Importing…';try{const response=await fetch('/options/api/trading-import?account='+encodeURIComponent(account.value.trim())+'&broker='+encodeURIComponent(broker.value),{method:'POST',headers:{'Content-Type':'text/csv'},body:file.files[0]});if(response.status===401)throw Error('Sign in again to import.');const result=await response.json();if(!response.ok)throw Error(result.detail||'Import failed.');statusText.textContent=result.added+' added. '+result.skipped+' already loaded.';loadAccounts()}catch(error){statusText.textContent=error.message}finally{button.disabled=false}};
const purge = document.getElementById('purge');
purge.onclick = async () => {
  purge.disabled = true;
  button.disabled = true;
  try {
    const endpoint = '/options/api/trading-import';
    const id = account.value.trim().toUpperCase();
    const format = broker.value;
    if (!id) throw Error('Select or enter the account ID to purge.');
    const scope = new URLSearchParams({broker:format, account:id});
    const preview = await fetch(endpoint + '/count?' + scope, {cache:'no-store'});
    if (!preview.ok) throw Error('Unable to read the transaction count. Check your sign-in and try again.');
    const {count} = await preview.json();
    if (!count) { statusText.textContent = 'No imported transactions to purge.'; return; }
    if (!window.confirm('Permanently delete ' + count + ' transactions for ' + format + ' account ' + id + '?')) return;
    const response = await fetch(endpoint + '?' + scope + '&expected_count=' + count, {
      method:'DELETE', headers:{'X-RHTC-Confirm':'purge-trading-history'}
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.detail || 'Purge failed.');
    statusText.textContent = result.deleted + ' imported transactions deleted.';
    loadAccounts();
  } catch (error) { statusText.textContent = error.message; }
  finally { purge.disabled = false; button.disabled = false; }
};

const formatEndpoint='/options/api/trading-import/formats';
const formatEditor=document.querySelector('#custom-format-editor');
const formatForm=document.querySelector('#custom-format-form');
const sample=document.querySelector('#custom-format-file');
const delimiter=document.querySelector('#custom-format-delimiter');
const headerRow=document.querySelector('#custom-format-header');
const mapping=document.querySelector('#custom-format-mapping');
const columns=document.querySelector('#custom-format-columns');
const formatStatus=document.querySelector('#custom-format-status');
const readColumns=document.querySelector('#read-format-columns');
const fields=[
  ['trade_date','Trade date',true], ['action','Action',true], ['amount','Net cash amount',true],
  ['symbol','Ticker'], ['description','Description'], ['account_type','Account type'],
  ['price','Price'], ['quantity','Quantity'], ['commission','Commission'], ['fees','Fees'],
  ['interest','Accrued interest'], ['cash_balance','Cash balance'], ['settlement_date','Settlement date'],
];

async function formatResponse(response,fallback){
  const result=await response.json();
  if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:fallback);
  return result;
}

async function loadFormats(){
  try{
    const {formats}=await formatResponse(await fetch(formatEndpoint,{cache:'no-store'}),'Could not load saved formats.');
    for(const name of formats){
      if(!Array.from(broker.options).some(option=>option.value===name))broker.add(new Option(name,name));
    }
  }catch(error){
    formatStatus.textContent=error.message;
  }
}

let sampleVersion=0;
function resetMapping(){
  sampleVersion++;
  columns.replaceChildren();
  mapping.hidden=true;
  formatStatus.textContent='';
}
for(const input of [sample,delimiter,headerRow])input.addEventListener('change',resetMapping);
readColumns.addEventListener('click',async()=>{
  if(!sample.reportValidity()||!headerRow.reportValidity())return;
  resetMapping();
  const version=sampleVersion;
  const params=new URLSearchParams({delimiter:delimiter.value,header_row:headerRow.value});
  readColumns.disabled=true;
  formatStatus.textContent='Reading columns…';
  try{
    const response=await fetch(formatEndpoint+'/columns?'+params,{
      method:'POST',headers:{'Content-Type':'text/csv'},body:sample.files[0],
    });
    const {headers}=await formatResponse(response,'Could not read CSV columns.');
    if(version!==sampleVersion)return;
    for(const [field,title,required] of fields){
      const label=document.createElement('label');
      const select=document.createElement('select');
      select.name=field;
      select.id='custom-format-field-'+field;
      label.htmlFor=select.id;
      select.required=Boolean(required);
      select.add(new Option(required?'Select a column':'Skip this field',''));
      for(const header of headers)select.add(new Option(header,header));
      label.textContent=title;
      columns.append(label,select);
    }
    mapping.hidden=false;
    formatStatus.textContent='';
  }catch(error){
    if(version===sampleVersion)formatStatus.textContent=error.message;
  }finally{
    readColumns.disabled=false;
  }
});

formatForm.addEventListener('submit',async event=>{
  event.preventDefault();
  if(mapping.hidden)return;
  const save=mapping.querySelector('button');
  if(save.disabled)return;
  const selected=Object.fromEntries(Array.from(columns.querySelectorAll('select'))
    .filter(select=>select.value).map(select=>[select.name,select.value]));
  const data={
    name:document.querySelector('#custom-format-name').value,
    columns:selected,
    delimiter:delimiter.value,
    date_order:document.querySelector('#custom-format-date').value,
    decimal_style:document.querySelector('#custom-format-decimal').value,
  };
  save.disabled=true;
  formatStatus.textContent='Saving format…';
  try{
    const response=await fetch(formatEndpoint,{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),
    });
    const {name}=await formatResponse(response,'Could not save format.');
    if(!Array.from(broker.options).some(option=>option.value===name))broker.add(new Option(name,name));
    broker.value=name;
    broker.dispatchEvent(new Event('change'));
    formatForm.reset();
    resetMapping();
    formatEditor.open=false;
    statusText.textContent='Format saved. Select a transaction file to import.';
  }catch(error){
    formatStatus.textContent=error.message;
  }finally{
    save.disabled=false;
  }
});
void loadFormats();
