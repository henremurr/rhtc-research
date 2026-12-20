const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const js=fs.readFileSync("app/options/static/prediction_schedule.js","utf8");
function click(referrer,length=2,modifiers={}){
 const listeners={};let back=0,prevented=false;
 const document={referrer,getElementById:id=>({
   addEventListener:(type,fn)=>{listeners[id+":"+type]=fn;}
 })};
 vm.runInNewContext(js,{document,window:{location:{href:"https://dashboard.rhtc2025.com/options/prediction-market-scheduler"},history:{length,back:()=>back++}},URL,fetch:()=>new Promise(()=>{}),setInterval:()=>{}});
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
