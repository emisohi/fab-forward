'use strict';
const fs=require('fs'), vm=require('vm'), assert=require('assert');
const html=fs.readFileSync(process.argv[2]||'dist/index.html','utf8');
const embedded=id=>JSON.parse(html.match(new RegExp('<script id="'+id+'" type="application/json">([\\s\\S]*?)<\\/script>'))[1]);
const initial=embedded('fab-data');
const fixture=JSON.parse(fs.readFileSync(require('path').join(__dirname,'fixtures/initial-data.json'),'utf8'));
const initialDemand=embedded('demand-data');
const scripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m=>m[1]);
assert.equal(scripts.length,3);
function runPage(overrides){
 const state=overrides||structuredClone(initial);
 const demand={...initialDemand,observations:state.sources.production.observations,retrieved:state.sources.production.last_success_at||state.sources.production.snapshot_retrieved_on};
 const nodes={},views=[],timers=[];
 let exportedBlob;
 function node(id){
  const n=nodes[id]??(nodes[id]={});n.style??={};n.dataset??={};n.classList??={add(){},remove(){},toggle(){}};
  n.addEventListener=(type,fn)=>{(n.events??={})[type]=fn};n.setAttribute=()=>{};n.showModal=()=>n.open=true;n.close=()=>n.open=false;
  n.remove=()=>{};n.click=()=>n.events?.click?.();n.scrollIntoView=()=>{};
  n.parentElement??={querySelector:()=>node(id+'-range-ends')};return n;
 }
 for(const m of html.matchAll(/<input\b([^>]*)>/g)){
  const attrs=Object.fromEntries([...m[1].matchAll(/([\w-]+)="([^"]*)"/g)].map(x=>[x[1],x[2]]));
  if(attrs.id)Object.assign(node(attrs.id),attrs);
 }
 node('fab-data').textContent=JSON.stringify(state);node('demand-data').textContent=JSON.stringify(demand);
 for(const v of ['backtest','outlook']){const e=node('view-'+v);e.dataset.demandView=v;views.push(e);}
 const document={getElementById:node,querySelectorAll:q=>q==='[data-demand-view]'?views:[],createElement:()=>node('download-anchor'),body:{appendChild(){}}};
 class TestDate extends Date{static now(){return Date.parse('2026-12-10T23:00:00Z');}}
 const context=vm.createContext({document,window:{},Date:TestDate,Blob,URL:{createObjectURL(blob){exportedBlob=blob;return 'blob:test'},revokeObjectURL(){}},setInterval:fn=>{timers.push(fn);return 1},setTimeout:fn=>{fn();return 1},matchMedia:()=>({matches:true})});
 scripts.forEach(script=>vm.runInContext(script,context));
 return {state,nodes,views,context,blob:()=>exportedBlob};
}
async function main(){
 const page=runPage(),d=page.context.window.fabDemand,f=page.context.window.fabForward;
 assert.equal(f.params().rate,initial.sources.treasury.observations.at(-1)[1]);
 assert.equal(f.params().power,initial.sources.electricity.observations.at(-1)[1]);
 assert.equal(d.history.length,initial.sources.production.observations.length);
 assert(d.result.rows.length>=142);
 assert(d.result.rows.every(r=>r.lastTrainingOutcome<=r.origin&&r.trainingCount===120));
 for(const t of [168,200,250]){
  const altered=d.history.map((r,i)=>i>t?[r[0],r[1]*7]:[...r]);
  assert.equal(d.estimateAt(altered,t).growth,d.estimateAt(d.history,t).growth);
 }
 const p=f.params(),npv=f.model(p).npv;
 assert(f.model({...p,rate:p.rate+1}).npv<npv);
 assert(f.model({...p,power:p.power+1}).npv<npv);
 assert(f.model({...p,capex:p.capex+1}).npv<npv);
 const be=f.breakEven(p);if(be===null)assert(f.model({...p,util:100}).npv<0);else assert(Math.abs(f.model({...p,util:be}).npv)<1e-7);
 for(const v of page.views){v.events.click();assert(!/NaN|Infinity|undefined/.test(page.nodes.demandChart.innerHTML));}
 page.nodes.exportDemand.events.click();const csv=await page.blob().text();assert(csv.includes('\r\n'));assert(csv.includes('Raw monthly source observations'));
 const healthy=structuredClone(fixture);healthy.schedule_configured=true;healthy.last_attempt_at='2026-12-10T22:17:00Z';healthy.pipeline_status='ok';
 for(const r of Object.values(healthy.sources)){r.status='ok';r.last_attempt_at=healthy.last_attempt_at;r.last_success_at=healthy.last_attempt_at;}
 const good=runPage(healthy);assert.equal(good.nodes.refreshHeadline.textContent,'Daily data checks');
 const failed=structuredClone(healthy);failed.pipeline_status='degraded';failed.sources.treasury.status='error';failed.sources.treasury.last_success_at='2026-12-09T22:17:00Z';
 const warning=runPage(failed);assert.equal(warning.nodes.refreshHeadline.textContent,'Refresh warning');assert(warning.nodes.refreshBanner.textContent.includes('10-year Treasury'));
 const stalled=structuredClone(healthy);stalled.last_attempt_at='2026-12-08T22:17:00Z';
 assert(runPage(stalled).nodes.refreshBanner.textContent.includes('36 hours'));
 const changed=structuredClone(healthy);changed.sources.treasury.observations.push(['2026-12-09',5.5]);changed.sources.electricity.observations.push(['2026-10-01',8.25]);
 const last=changed.sources.production.observations.at(-1),next=new Date(last[0]+'T00:00:00Z');next.setUTCMonth(next.getUTCMonth()+1);changed.sources.production.observations.push([next.toISOString().slice(0,10),last[1]*1.03]);
 const updated=runPage(changed);
 assert.equal(updated.context.window.fabForward.params().rate,5.5);
 assert.equal(updated.context.window.fabForward.params().power,8.25);
 assert.equal(updated.context.window.fabDemand.result.rows.length,good.context.window.fabDemand.result.rows.length+1);
 assert.notEqual(updated.context.window.fabDemand.latest.growth,good.context.window.fabDemand.latest.growth);
 assert.notEqual(updated.context.window.fabForward.model(updated.context.window.fabForward.params()).npv,npv);
 updated.views[1].events.click();assert(updated.nodes.demandChart.innerHTML.includes('Nov 2026')||!updated.nodes.demandChart.innerHTML.includes('OCT 2026 = 100'));
 console.log('PASS: cache-to-page wiring, source dates, rate/power defaults, financial sensitivities, forecast updates, training cutoffs, charts, CSV, source failures, and missed-job warning.');
}
main().catch(e=>{console.error(e);process.exitCode=1;});
