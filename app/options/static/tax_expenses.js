"use strict";
const $ = id => document.getElementById(id);
const money = c => new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"}).format(c/100);
const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
const section=(title,description)=>{const s=node("section");s.append(node("h2",title));if(description)s.append(node("p",description));$("output").append(s);return s;};
function table(parent,heads,rows){
 const wrap=node("div");wrap.className="table-wrap";const t=node("table"),h=node("thead"),tr=node("tr");
 heads.forEach(x=>tr.append(node("th",x)));h.append(tr);t.append(h);
 const b=node("tbody");for(const row of rows){const r=node("tr");for(const x of row){const c=node("td");if(x instanceof Node)c.append(x);else c.textContent=x??"Unavailable";r.append(c);}b.append(r);}
 if(!rows.length){const r=node("tr"),c=node("td","No recorded entries");c.colSpan=heads.length;r.append(c);b.append(r);}
 t.append(b);wrap.append(t);parent.append(wrap);
}
const headers={"Content-Type":"application/json","X-RHTC-Action":"tax-expenses"};
let data, generation=0;
async function request(path="",options={}){
 const r=await fetch("/options/api/tax-expenses"+path,{cache:"no-store",...options});
 if(!r.ok){if(r.status===401)throw new Error("Sign in again to access your tax records.");const d=await r.json().catch(()=>({}));throw new Error(typeof d.detail==="string"?d.detail:"Check required fields and valid values.");}return r.json();
}
function allocation(row){
 if(row.investment_bps===null)return [0,0,row.cents];
 const inv=Math.round(row.cents*row.investment_bps/10000);
 return [inv,row.cents-inv,0];
}
function assess(a){
 const s=section("Trader Tax Status — preliminary assessment","IRS Topic 429 considers trading for short-term price movements, substantial activity and continuity, along with holding periods, frequency, dollar volume, livelihood and time devoted. No numeric safe harbor or automatic determination.");
 table(s,["Metric","Imported taxable brokerage only"],[
 ["Through",a.through],["Included / other-account excluded rows",a.included_rows+" / "+a.excluded_rows],
 ["Executed buy/sell records (not broker fill count)",a.executed],["Gross absolute reported trade cash",money(a.gross_trade_cents)],["Distinct trading dates",a.distinct_days],["First / last trade", (a.first_trade||"None")+" / "+(a.last_trade||"None")],
 ["Average / median completed-lot holding days", (a.average_days??"Unavailable")+" / "+(a.median_days??"Unavailable")],
 ["Short / long duration lots (provisional)",a.short_lots+" / "+a.long_lots],["Call writes / contracts (coverage not verified)",a.call_writes+" / "+a.call_contracts],
 ["Assignments, expirations and exercises (separate events)",a.option_events],["Known realized gains",money(a.realized_gain_cents)],["Known realized losses",money(a.realized_loss_cents)],["Known net realized result",money(a.realized_net_cents)],["Lots missing gain",a.unknown_gain_lots]]);
 table(s,["Month","Executed records"],Object.entries(a.months));
 const support=a.executed? "Potential support: "+a.executed+" buy/sell records on "+a.distinct_days+" dates across "+a.active_months+" months; "+a.short_lots+" short-duration closed lots. These counts alone establish no eligibility.":"Supporting trading evidence unavailable in mapped taxable records.";
 s.append(node("p",support),node("p","Potential unfavorable factors: "+a.long_lots+" long-duration lots, "+(Object.keys(a.months).length-a.active_months)+" elapsed months without imported executions, and income-oriented covered-call or long-term investment activity (intent and coverage must be established separately)."),node("p","CPA review: confirm data completeness, trade dollar volume, market-movement purpose, hours and livelihood, account segregation, broker 1099-B, wash sales (including retirement accounts), short-sale and option holding-period adjustments, and assignment treatment. Imported FIFO matches are not final tax lots; unmatched sales and adjusted basis may be missing."));
 const link=node("a","IRS Topic 429");link.href="https://www.irs.gov/taxtopics/tc429";s.append(link);
}
function margin(a,rows){
 const s=section("Annual Margin Interest Summary","Imported brokerage postings, net of any recorded reversals. Actual cash activity does not establish deductibility. Confirm use of borrowing, year-end broker totals, and account mapping.");
 table(s,["Date","Source","USD"],a.margin.map(r=>[r.date,"Imported brokerage",money(r.amount_cents)]));
 const imported=a.margin.reduce((n,r)=>n+r.amount_cents,0);
 const extra=rows.filter(r=>r.category==="Margin interest"&&!r.duplicate_import);
 table(s,["Source","Actual","Estimate"],[["Imported postings",money(imported),"—"],["Manual register",money(extra.filter(r=>r.status==="actual").reduce((n,r)=>n+r.cents,0)),money(extra.filter(r=>r.status==="estimate").reduce((n,r)=>n+r.cents,0))]]);
}
function credit(rows){
 const s=section("Line-of-Credit Interest Allocation","Allocate by documented use of proceeds, not by collateral. Unallocated amounts remain unverified; personal interest is generally nondeductible. Investment use remains subject to CPA confirmation.");
 const all=rows.filter(r=>r.category==="Line-of-credit interest");
 const lines=all.map(r=>[r.day,r.vendor,r.status,money(r.cents),...allocation(r).map(money),r.reference||"Missing",r.notes]);
 table(s,["Date","Lender","Status","Interest","Investment use","Personal / other","Unallocated","Evidence","Trace"],lines);
 table(s,["Status","Investment use","Personal / other","Unallocated"],["actual","estimate"].map(status=>[status,...[0,1,2].map(i=>money(all.filter(r=>r.status===status).reduce((n,r)=>n+allocation(r)[i],0)))]));
}
function expenses(rows,register=false){
 const s=section(register?"Expense register":"Annual Expense Summary","Actual means documented by the user's reference; not independently verified. Estimates and potential duplicates are excluded from actual totals. Imported brokerage margin appears separately.");
 const clean=rows.filter(r=>!r.duplicate_import);
 const totals=Object.entries(clean.reduce((acc,r)=>{const v=acc[r.category]??=[0,0];v[r.status==="actual"?0:1]+=r.cents;return acc;},{}));
 table(s,["Category","Actual","Estimate"],[...totals.map(([k,v])=>[k,...v.map(money)]),["Register total",money(clean.filter(r=>r.status==="actual").reduce((n,r)=>n+r.cents,0)),money(clean.filter(r=>r.status==="estimate").reduce((n,r)=>n+r.cents,0))]]);
 const formatted=rows.map(r=>{const alloc=allocation(r);const interest=["Margin interest","Line-of-credit interest"].includes(r.category);
 const classification=interest?(r.investment_bps===null?"Unverified allocation":money(alloc[0])+" potentially deductible; "+money(alloc[1])+" personal/other — review"):"Unverified; business treatment subject to CPA (investor operating costs not assumed deductible)";
 const cells=[r.day,r.category,r.vendor,money(r.cents),r.status,r.duplicate_import?"Excluded: imported duplicate":classification,r.reference,r.notes];
 if(register){const b=node("button","Remove");b.className="no-print";b.addEventListener("click",async()=>{if(!confirm("Remove this manual expense? Imported records are unaffected."))return;try{await request("/"+r.id,{method:"DELETE",headers});await load();}catch(e){$("status").textContent=e.message;}});cells.push(b);}
 return cells;});
 table(s,["Date","Category","Vendor","Amount","Status","Review classification","Evidence reference","Notes",...(register?["Action"]:[])],formatted);
}
function ledger(l){
 const s=section("API Cost Management reconciliation","Read-only usage evidence. These estimates and reconciled provider daily totals overlap with invoices; never add them to expense register totals. Ledger coverage may be partial, includes only available records, and reported usage cost is not proof of payment.");
 table(s,["Provider","Estimated usage","Provider-reported usage","Reported count","Unsettled","Unpriced"],l.usage.map(r=>[r.provider,money(Math.round(r.estimated_usd*100)),money(Math.round(r.reported_usd*100)),r.reported_count,r.unsettled,r.unpriced]));
 table(s,["Provider","Reconciled daily bills","Days recorded"],l.reconciled.map(r=>[r.provider,money(Math.round(r.reconciled_usd*100)),r.days]));
 const link=node("a","Open API Cost Management");link.href="/options/api-costs";s.append(link);
}
function render(){
 if(!data)return;
 const report=$("report").value,a=data.assessment,rows=data.expenses;
 $("heading").textContent=$("report").selectedOptions[0].textContent+" · "+a.year;
 $("output").replaceChildren();$("entry").hidden=report!=="register";$("worksheet").hidden=!["4952","cpa"].includes(report);
 if(["assessment","cpa"].includes(report))assess(a);
 if(["margin","cpa","4952","expenses"].includes(report))margin(a,rows);
 if(["credit","cpa","4952"].includes(report))credit(rows);
 if(["register","expenses","cpa"].includes(report)){expenses(rows,report==="register");ledger(data.ledger);}
 if(report==="cpa"){const s=section("Outstanding CPA questions");s.append(node("p","Confirm investment versus personal borrowing and evidence, actual paid expenses, itemization, any disallowed investment-interest carryforward, trader versus investor operating expenses, capitalization of development costs, and reconciliation to tax documents. No Section 475(f) election or deduction is made."));}
}
async function load(){
 const sequence=++generation;$("status").textContent="Loading…";data=null;$("output").replaceChildren();
 try{const result=await request("?year="+encodeURIComponent($("year").value));if(sequence!==generation)return;data=result;render();$("status").textContent="Records loaded · "+ new Date().toLocaleString();}
 catch(e){if(sequence===generation)$("status").textContent=e.message;}
}
function calculate(){
 const inputs=["current","carry","income"].map(id=>$(id));
 if(inputs.some(i=>!i.value||!i.checkValidity()||!Number.isFinite(Number(i.value)))){$("calculation").textContent="Enter all three confirmed figures to calculate an illustrative limit.";return;}
 const [current,carry,income]=inputs.map(i=>Math.round(Number(i.value)*100));
 $("calculation").replaceChildren();table($("calculation"),["Worksheet","USD"],[["Total investment interest (current + prior carryforward)",money(current+carry)],["Illustrative current-year limit",money(Math.min(current+carry,income))],["Illustrative carryforward",money(Math.max(0,current+carry-income))]]);
}
$("year").addEventListener("change",()=>{["current","carry","income"].forEach(id=>$(id).value="");calculate();load();});
$("report").addEventListener("change",render);$("refresh").addEventListener("click",load);$("print").addEventListener("click",()=>window.print());
["current","carry","income"].forEach(id=>$(id).addEventListener("input",calculate));calculate();
$("expense").addEventListener("submit",async e=>{e.preventDefault();const payload=Object.fromEntries(new FormData(e.target));if(!payload.investment_pct)delete payload.investment_pct;try{const r=await request("",{method:"POST",headers,body:JSON.stringify(payload)});e.target.reset();await load();$("status").textContent=r.saved?"Expense saved":"Duplicate skipped";}catch(err){$("status").textContent=err.message;}});
$("import").addEventListener("submit",async e=>{e.preventDefault();const file=$("csv").files[0];if(!file||file.size>250000){$("status").textContent="Choose a CSV under 250 KB.";return;}try{const r=await request("/import",{method:"POST",headers,body:JSON.stringify({csv:await file.text()})});await load();$("status").textContent=r.saved+" saved; "+r.duplicates+" duplicates skipped.";}catch(err){$("status").textContent=err.message;}});
const initial=new URLSearchParams(location.search).get("report");if([...$("report").options].some(o=>o.value===initial))$("report").value=initial;
$("year").value=new Date().getFullYear();load();
