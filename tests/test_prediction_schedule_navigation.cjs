const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const js=fs.readFileSync("app/options/static/prediction_schedule.js","utf8");
function click(referrer,length=2,modifiers={}){
 const listeners={};let back=0,prevented=false;
 const document={addEventListener(){},referrer,getElementById:id=>({
   addEventListener:(type,fn)=>{listeners[id+":"+type]=fn;}
 })};
 vm.runInNewContext(js,{document,window:{addEventListener(){},location:{href:"https://dashboard.rhtc2025.com/options/prediction-market-scheduler"},history:{length,back:()=>back++}},URL,AbortSignal,fetch:()=>new Promise(()=>{}),setInterval:()=>{}});
 listeners["return-previous:click"]({preventDefault:()=>prevented=true,...modifiers});
 return {back,prevented};
}
test("returns to originating RHTC screen",()=>{
 assert.deepEqual(click("https://dashboard.rhtc2025.com/options/"),{back:1,prevented:true});
 assert.deepEqual(click("https://dashboard.rhtc2025.com/options/prediction-markets"),{back:1,prevented:true});
});
test("falls back to market page for direct or external entry",()=>{
 for(const referrer of ["","https://example.com/","https://dashboard.rhtc2025.com/options/prediction-market-scheduler"]){
   assert.deepEqual(click(referrer),{back:0,prevented:false});
 }
 assert.deepEqual(click("https://dashboard.rhtc2025.com/options/",1),{back:0,prevented:false});
 assert.deepEqual(click("https://dashboard.rhtc2025.com/options/",2,{metaKey:true}),{back:0,prevented:false});
});

test("scan progress distinguishes stalled, fresh and paused checkpoints",()=>{
 const ctx=vm.createContext({field:(_,key,value)=>ctx.output.push(value),node:(_,text)=>({text,style:{}})});
 vm.runInContext(js.slice(js.indexOf("const fmt="),js.indexOf("function node"))+
   js.slice(js.indexOf("function duration"),js.indexOf("function render")),ctx);
 const stamp="2026-12-30T16:41:00Z";
 const p={running:true,checkpoint:{stamp,pages:100,retrieved:10000},status:{state:"running",updated_at:stamp}};
 function view(ms){
  ctx.output=[];
  ctx.scanProgress({append:n=>ctx.output.push(n.text)},p,Date.parse(stamp)+ms);
  return ctx.output.join(" ");
 }
 assert.match(view(45000),/0m 45s.*100 pages.*10,000 records/);
 assert.doesNotMatch(view(119999),/stalled/);
 assert.match(view(120000),/Possibly stalled/);
 p.running=false;
 assert.doesNotMatch(view(180000),/stalled/);
});
