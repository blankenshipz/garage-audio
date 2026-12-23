import {test} from 'node:test';
import assert from 'node:assert/strict';
import './dom.js';
import {ProofPanel} from '../proof.js';
import {MCP_CONFIG,workflowState,evidenceLabel,optionalClockDrift,canPropose,fitSummary,nextStep,qualifiedSlots} from '../workflow.js';
test('SSH MCP config contains no browser token, TTY or paid service',()=>{
  const c=MCP_CONFIG.mcpServers['garage-audio'];assert.equal(c.command,'ssh');assert.ok(c.args.includes('-T'));assert.ok(c.args.includes('garage_audio.mcp_server'));assert.ok(!JSON.stringify(c).includes('token'));
});
test('superseded results direct fresh analysis instead of implying a current proposal',()=>{
  const session={derived_results_superseded:true,recompute_required:true,state:'imported',analysis:{proposal_eligibility:{eligible:true}},files:[{format:'rew-response'}]};
  assert.match(workflowState({authenticated:true,status:{},session}).next,/Reanalyze/);assert.equal(canPropose(session),false);
  assert.match(workflowState({authenticated:true,status:{},session:{...session,state:'cancelled'}}).next,/cancelled/);
});
test('proposal eligibility fails closed for absent, blocked or stale analysis',()=>{
  assert.equal(canPropose({analysis:{}}),false);assert.equal(canPropose({analysis:{proposal_eligibility:{eligible:false}}}),false);
  const session={state:'analyzed',analysis:{proposal_eligibility:{eligible:true}}};assert.equal(canPropose(session),true);assert.equal(canPropose({...session,recompute_required:true}),false);
  assert.match(workflowState({authenticated:true,status:{},session:{analysis:{proposal_eligibility:{eligible:false}}}}).next,/known clock drift/);
});
test('optional clock drift preserves unknown rather than inventing zero and validates exact numeric bounds',()=>{
  for(const blank of ['', ' ',null,undefined])assert.deepEqual(optionalClockDrift(blank),{});
  for(const value of [-1000,0,1000,'-12.5','1e2'])assert.equal(optionalClockDrift(value).clock_drift_ppm,Number(value));
  for(const invalid of ['NaN','Infinity','0x10',true,1000.1,-1000.1,'10 ppm'])assert.throws(()=>optionalClockDrift(invalid),RangeError);
});
test('fit validation renders aggregate and both per-position RMS measures as predictions',()=>{
  const summary=fitSummary({selection_message:'Predicted fit improved',target_fit:{before:{aggregate_rms_db:3,positions:[{file_id:'f',position:'seat',grid_rms_db:3,import_rms_db:4}]},after:{aggregate_rms_db:2,positions:[{file_id:'f',position:'seat',grid_rms_db:2,import_rms_db:3}]},aggregate_improved:true,nonworsening_each_position:true}}).join('\n');
  assert.match(summary,/3\.000 → 2\.000/);assert.match(summary,/native-band RMS 4\.000 → 3\.000/);assert.match(summary,/not measured improvement/);
});
test('no useful cut is an honest unchanged outcome, not electrical-only proof of fit',()=>{
  assert.match(fitSummary({useful_cut_available:false}).join('\n'),/leave unchanged/);assert.match(fitSummary({validation_passed:true}).join('\n'),/electrical validation alone is not target-fit proof/);
});
test('login is neither agent connection nor microphone readiness',()=>{
  const s=workflowState({authenticated:true,status:{dsp:{available:false}}});assert.match(s.connection,/agent connection not reported/);assert.match(s.checks.find(c=>c[0]==='Microphone & output')[1],/Not verified/);assert.match(s.next,/Choose your room/);
});
test('stale status and absent capabilities never imply readiness',()=>{
  assert.match(workflowState({authenticated:true}).next,/without hardware/);assert.deepEqual(workflowState().operations,[]);assert.doesNotMatch(workflowState({authenticated:true}).connection,/agent connected/);
});
test('guidance counts qualified unique slots, not file count, and never fits holds',()=>{
 const session={plan:{positions:['p'],channels:['left'],sample_rate:48000,orientation:'90'},files:[]};
 const context={authenticated:true,room:{name:'Room',annotations_confirmed:true},profile:{name:'Goal',fit_positions:[{position_id:'p'}],verify_positions:['v']},session};
 assert.match(nextStep(context).reason,/plan is saved/);session.files=[{format:'rew-response',metadata:{source:'measured',calibration_applied:true,calibration_sha256:'a'.repeat(64),sample_rate:48000,orientation:'90',timing_reference:'none',position:'p',channel:'left'}}];assert.equal(qualifiedSlots(session).complete,true);assert.equal(nextStep(context).stage,'improve');session.files.push(session.files[0]);assert.equal(qualifiedSlots(session).complete,false);session.plan.positions=['v'];assert.match(nextStep(context).reason,/fitting-only/);
});
test('only server published capabilities are advertised',()=>{
  assert.deepEqual(workflowState({capabilities:{operations:{'sessions.list':{}}}}).operations,['sessions.list']);
});
test('evidence types stay explicitly distinct',()=>{
  assert.match(evidenceLabel({synthetic:true}),/SYNTHETIC/);assert.match(evidenceLabel({data_kind:'electrical'}),/ELECTRICAL/);assert.match(evidenceLabel({format:'rew-response'}),/not independent/);
  assert.match(evidenceLabel({metadata:{source:'synthetic'}}),/SYNTHETIC/);assert.match(evidenceLabel({source:'synthetic'}),/SYNTHETIC/);
});
const settle=()=>new Promise(resolve=>setImmediate(resolve));
// The real ProofPanel without its form markup. Operations named in "hold" wait for release().
function proofPanel({hold=()=>false}={}){
  const calls=[],held=[],host=Object.assign(document.createElement('div'),{querySelector:()=>null,querySelectorAll:()=>[]});
  const reply=(op,args)=>({'profiles.list':[],'commissioning_proof.list':[{id:`proof-${args.listening_profile_id}`,frozen_at:1}],
    'commissioning_proof.get':{id:args.id,spec:{baseline_session_id:`${args.id}-b`,guided_session_id:`${args.id}-g`}},'sessions.get':{id:args.id,files:[]},
    'sessions.create':{id:args.name},'commissioning_proof.freeze':{id:'frozen',spec:args.spec},'measurements.import':{id:'file'}})[op];
  const api={operation:(op,args={})=>{calls.push(op);const value=reply(op,args);return hold(op,args)?new Promise((resolve,reject)=>held.push({resolve:()=>resolve(value),reject})):Promise.resolve(value);}};
  const panel=Object.assign(Object.create(ProofPanel.prototype),{api,host,onChange(){},onUnauthorized(){},context:{},proof:null,list:[],profiles:[],qc:{},pending:false,render(){},status(){}});
  const select=id=>panel.setContext({authenticated:true,profile:{id}});
  return {panel,calls,held,select,shown:()=>[panel.proof?.id,panel.list.map(item=>item.id),panel.conditions?.baseline?.id]};
}
const SHOWN_B=['proof-B',['proof-B'],'proof-B-b'];
test('a comparison read for the previous listening profile is never shown for the new one',async()=>{
  for(const slow of ['profiles.list','commissioning_proof.list','commissioning_proof.get','sessions.get'])for(const end of ['resolve','reject']){
    let waiting=true;const f=proofPanel({hold:op=>op===slow&&waiting});
    f.select('A');await settle();waiting=false;f.select('B');assert.equal(f.panel.proof,null);assert.deepEqual(f.panel.list,[]);
    f.held[0][end](new Error('old failure'));await settle();await settle();
    assert.deepEqual(f.shown(),SHOWN_B,`${slow} ${end}`);assert.equal(f.panel.error,false);assert.equal(f.panel.pending,false);
  }
});
test('sessions, QC and reviewed rules of one listening profile are not reused for another',async()=>{
  const f=proofPanel();f.select('A');await settle();f.panel.emptySessions={baseline_session_id:'A-b',guided_session_id:'A-g'};f.panel.reviewed={};f.panel.qc={x:{}};
  f.panel.setContext({authenticated:true,profile:{id:'A'},session:{id:'other'}});await settle();assert.ok(f.panel.emptySessions);
  f.select('B');await settle();assert.equal(f.panel.emptySessions,null);assert.equal(f.panel.reviewed,null);assert.deepEqual(f.panel.qc,{});assert.deepEqual(f.shown(),SHOWN_B);
});
test('locking during a comparison read leaves no private state',async()=>{
  for(const [sent,slow] of ['profiles.list','commissioning_proof.list','commissioning_proof.get','sessions.get'].entries())for(const end of ['resolve','reject']){
    const f=proofPanel({hold:op=>op===slow});f.select('A');await settle();f.panel.setContext({authenticated:false});
    f.held[0][end](new Error('old failure'));await settle();assert.deepEqual(f.shown(),[undefined,[],undefined]);assert.deepEqual(f.panel.profiles,[]);
    assert.equal(f.calls.length,sent+1,`${slow} ${end}`);assert.equal(f.panel.message,'');assert.equal(f.panel.error,false);
  }
});
test('refreshes asked for during a comparison read run once afterwards',async()=>{
  let waiting=true;const f=proofPanel({hold:()=>waiting});f.select('A');await settle();waiting=false;f.panel.refresh();f.panel.refresh();
  f.held[0].resolve();await settle();await settle();assert.equal(f.calls.filter(op=>op==='profiles.list').length,2);assert.equal(f.panel.pending,false);
});
test('a late 401 of a locked session does not end the next one',async()=>{
  for(const relock of [false,true]){
    let waiting=true,ended=0;const f=proofPanel({hold:()=>waiting});f.panel.onUnauthorized=()=>ended++;f.select('A');await settle();waiting=false;
    if(relock){f.panel.setContext({authenticated:false});f.select('A');}
    f.held[0].reject(Object.assign(new Error('Unlock'),{status:401}));await settle();await settle();assert.equal(ended,relock?0:1);
    if(relock)assert.equal(f.panel.proof.id,'proof-A');
  }
});
// Draws one real form of the panel on the minimal DOM and submits it with the given values.
const {createElement}=document,{FormData:realFormData,Option:realOption}=globalThis;
function submitter(t,panel,draw,values){
  t.after(()=>{document.createElement=createElement;globalThis.FormData=realFormData;globalThis.Option=realOption;});
  document.createElement=tag=>Object.defineProperty(Object.assign(createElement(tag),{dataset:{},add(){},reportValidity:()=>true}),'lastElementChild',{get(){return this.children.at(-1);}});
  globalThis.Option=class{};globalThis.FormData=class{*[Symbol.iterator](){yield* Object.entries(values);}};
  const host=document.createElement('div');panel.host.append=(...nodes)=>host.append(...nodes);draw(host);const form=host.find('form')[0];
  return {review:()=>form.children.at(-1).onclick(),submit:()=>form.onsubmit({preventDefault(){}})};
}
test('a profile change or a lock during a freeze sends nothing further and keeps nothing',async t=>{
  const steps=['sessions.create','sessions.create','commissioning_proof.freeze','commissioning_proof.list'];
  for(const [step,op] of steps.entries())for(const next of ['B',null]){
    let armed=false;const f=proofPanel({hold:()=>armed});f.panel.setContext({authenticated:true,profile:{id:'A',name:'Goal',verify_positions:['v']},session:{id:'s',proposal_available:true,files:[]}});await settle();
    const form=submitter(t,f.panel,host=>f.panel.freezeForm(host),{low_hz:'30',high_hz:'200',channels:'combined'});form.review();f.calls.length=0;armed=true;form.submit();
    for(let i=0;i<step;i++){f.held[i].resolve();await settle();}
    assert.deepEqual(f.calls,steps.slice(0,step+1));armed=false;if(next)f.select(next);else f.panel.setContext({authenticated:false});
    f.held[step].resolve();await settle();await settle();assert.equal(f.panel.emptySessions,null);
    assert.deepEqual(f.shown(),next?SHOWN_B:[undefined,[],undefined],`${op} ${next}`);
    if(!next)assert.equal(f.calls.length,step+1);
  }
});
test('an import whose read-back fails cannot be imported twice',async t=>{
  let armed=false;const f=proofPanel({hold:op=>armed&&op==='sessions.get'});f.select('A');await settle();
  Object.assign(f.panel.proof,{positions:['v']});Object.assign(f.panel.proof.spec,{channels:['left'],chain:{}});
  const form=submitter(t,f.panel,()=>f.panel.importForm(),{arm:'baseline',slot:'v/left',file:{name:'a.txt',size:1,arrayBuffer:async()=>new TextEncoder().encode('20 1 0').buffer},noise:''});
  armed=true;form.submit();await settle();f.held[0].reject(new Error('unreachable'));await settle();assert.equal(f.panel.message,'unreachable');
  form.submit();await settle();assert.match(f.panel.message,/already has an import/);assert.equal(f.calls.filter(op=>op==='measurements.import').length,1);
});
