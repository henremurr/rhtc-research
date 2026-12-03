const file=document.querySelector('#file'),account=document.querySelector('#account'),statusText=document.querySelector('[role=status]'),button=document.querySelector('button');
const broker=document.querySelector('#broker'),savedAccount=document.querySelector('#saved-account');
const guides={'Fidelity IRA':'Fidelity Accounts History CSV. Leave Account ID blank to use the account numbers in the CSV, or enter an account number to import only its matching rows.',Fidelity:'Fidelity account history CSV. Run Date sets the trade date and Amount ($) supplies the cash movement.',Schwab:'Schwab transaction history CSV. Date sets the trade date, Amount supplies the cash movement, and Fees & Comm maps to fees.',Vanguard:'Vanguard transaction history CSV. Trade Date sets the trade date, Transaction Type maps to action, Shares maps to quantity, and Net Amount supplies the cash movement.'};
function showFormat(){account.required=broker.value!=='Fidelity IRA';account.placeholder=account.required?'Enter an account ID':'Optional for Fidelity IRA';document.querySelector('#format-help').textContent=guides[broker.value];}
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
document.querySelector('form').onsubmit=async event=>{event.preventDefault();button.disabled=true;statusText.textContent='Importing…';try{const response=await fetch('/options/api/trading-import?account='+encodeURIComponent(account.value.trim())+'&broker='+encodeURIComponent(broker.value),{method:'POST',headers:{'Content-Type':'text/csv'},body:file.files[0]});if(response.status===401)throw Error('Sign in again to import.');const result=await response.json();if(!response.ok)throw Error(result.detail||'Import failed.');statusText.textContent=result.added+' added. '+result.skipped+' already loaded.';loadAccounts()}catch(error){statusText.textContent=error.message}finally{button.disabled=false}};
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
