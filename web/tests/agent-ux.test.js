import test from 'node:test';
import assert from 'node:assert/strict';
import {quickActions,guardrailText,audioReadiness,argumentsText,conversationEntries,applyEvent,DEFAULT_QUICK_ACTIONS} from '../chat.js';
import {ApiError} from '../api.js';
import {READY,panelFixture,settle} from './chat-panel.js';
const UNCONFIGURED={inference_enabled:false,state:'agent_not_configured',reason:'x',requirements:[]};
const CONTEXT={direct_apply_enabled:true,safety_guardrails:[{id:'eq_cut_only',label:'Cut-only EQ',value:0,unit:'dB',description:'EQ is cut-only.'},{id:'play_cap',label:'Playback time cap',value:240,unit:'minutes',description:'Playback stops after 4 hours.'}],
  quick_actions:[{id:'one',label:'First check',prompt:'Check one.',category:'system'},{id:'two',label:'Second check',prompt:'Check two.',category:'rooms'}],tool_count:2,tool_categories:[]};
const SAVED={id:'a',version:3,name:'n',updated_at:2,state:'completed',items:[{role:'user',content:'Check one.'},{role:'assistant',content:'All good.'}]};
const RAILS='Direct-apply · Speaker safety & 4h cap active';
async function open(t,{context=CONTEXT,status=READY,canMutate=true,chat=async()=>SAVED,operation=()=>undefined}={}){
  const fixture=panelFixture({chat,operation:(name,args)=>{if(name!=='agent.context')return operation(name,args);if(context instanceof Error)throw context;return context;}},status);
  fixture.panel.setAccess({canMutate});fixture.panel.setAuthenticated(true);await settle();
  t.after(()=>fixture.panel.setAuthenticated(false)); // stops the watch timer
  const chips=()=>fixture.panel.el('chat-quick').children;
  return {...fixture,chips,labels:()=>chips().map(chip=>chip.textContent),off:()=>chips().every(chip=>chip.disabled===true),on:()=>chips().every(chip=>chip.disabled===false),
    strip:()=>fixture.panel.el('chat-health').children.map(node=>node.textContent)};
}

// ---- quick actions ----
test('quick actions come from the server; unusable ones are dropped, and without any the defaults are used',()=>{
  assert.deepEqual(quickActions(CONTEXT),CONTEXT.quick_actions);
  assert.deepEqual(quickActions({quick_actions:[null,{label:'x'},{label:' ',prompt:'x'},{label:'x',prompt:'y'.repeat(8001)},CONTEXT.quick_actions[0]]}),[CONTEXT.quick_actions[0]]);
  for(const context of [null,undefined,{},{quick_actions:'x'},{quick_actions:[]},{quick_actions:[{}]}])assert.equal(quickActions(context),DEFAULT_QUICK_ACTIONS);
  for(const action of DEFAULT_QUICK_ACTIONS)assert.ok(action.id&&action.label&&action.prompt);
});
test('panel: chips show the actions of the server, or the defaults when it has none',async t=>{
  const {chips,labels,on}=await open(t);
  assert.deepEqual(labels(),['First check','Second check']);assert.equal(on(),true);
  assert.deepEqual(chips().map(chip=>[chip.tag,chip.type,chip.title]),[['button','button','Check one.'],['button','button','Check two.']]);
  const older=await open(t,{context:new ApiError({code:'unknown_operation',message:'Unsupported operation'})});
  assert.deepEqual(older.labels(),DEFAULT_QUICK_ACTIONS.map(action=>action.label));assert.equal(older.on(),true);
  assert.doesNotMatch(older.text('chat-feedback'),/Unsupported/);
});
test('panel: a click fills the composer, sends the prompt and shows the reply',async t=>{
  let sent,filled;const fixture=await open(t,{chat:async args=>{sent=args;return SAVED;}}),{panel,chips,log}=fixture;
  const send=panel.send.bind(panel);panel.send=()=>{filled=panel.el('chat-message').value;return send();};
  await chips()[0].onclick();
  assert.equal(filled,'Check one.');assert.equal(sent.message,'Check one.');assert.equal(sent.timeline,true);
  assert.equal(panel.el('chat-message').value,'');assert.deepEqual(log(),['You: Check one.','Agent: All good.']);
});
test('panel: a draft survives a quick action, also when the server refuses it',async t=>{
  let fail=false;const {panel,chips,text}=await open(t,{chat:async()=>{if(fail)throw new ApiError({code:'agent_busy',message:'Busy'});return SAVED;}});
  const input=panel.el('chat-message');input.value='My draft';await chips()[0].onclick();assert.equal(input.value,'My draft');
  fail=true;await chips()[0].onclick();assert.equal(input.value,'My draft');assert.equal(text('chat-feedback'),'Busy');
});
test('panel: chips are off for a viewer, while locked and without a provider, and then send nothing',async t=>{
  let sends=0;const chat=async()=>{sends++;return SAVED;};
  const viewer=await open(t,{canMutate:false,chat});assert.equal(viewer.off(),true);await viewer.chips()[0].onclick();
  assert.equal(viewer.calls.some(([name])=>name==='agent.context'),false,'a viewer may not read it');
  assert.equal(viewer.labels().length,DEFAULT_QUICK_ACTIONS.length);
  viewer.panel.setAccess({canMutate:true});await settle();assert.equal(viewer.on(),true);assert.deepEqual(viewer.labels(),['First check','Second check']);
  viewer.panel.setAuthenticated(false);assert.equal(viewer.off(),true);await viewer.chips()[0].onclick();
  const none=await open(t,{status:UNCONFIGURED,chat});assert.equal(none.off(),true);await none.chips()[0].onclick();
  none.panel.setStatus(READY);assert.equal(none.on(),true);assert.equal(sends,0);
});
test('panel: chips are off while a run or another action is in progress',async t=>{
  let finish,sends=0;const {panel,chips,on,off}=await open(t,{chat:()=>{sends++;return new Promise(resolve=>{finish=resolve;});}});
  const run=chips()[0].onclick();await settle();
  assert.equal(off(),true);await chips()[1].onclick();assert.equal(sends,1);
  finish(SAVED);await run;assert.equal(on(),true);
  panel.record={...SAVED,state:'running'};panel.render();assert.equal(off(),true,'a run started elsewhere');
  panel.record=SAVED;panel.render();assert.equal(on(),true);
  let release;const action=panel.action(()=>new Promise(resolve=>{release=resolve;}));assert.equal(off(),true);release();await action;assert.equal(on(),true);
});
test('panel: a server without agent.context is not sent the timeline argument',async t=>{
  let sent;const {panel}=await open(t,{context:new ApiError({code:'unknown_operation',message:'x'}),chat:async args=>{sent=args;return SAVED;}});
  panel.el('chat-message').value='Hi';await panel.send();assert.equal(sent.message,'Hi');assert.equal('timeline' in sent,false);
});

// ---- health and safety strip ----
test('guardrail text follows the server and claims no direct-apply without it',()=>{
  assert.deepEqual(guardrailText(CONTEXT),{text:RAILS,detail:'EQ is cut-only.\nPlayback stops after 4 hours.'});
  assert.equal(guardrailText({...CONTEXT,direct_apply_enabled:false}).text,'Speaker safety & 4h cap active');
  assert.equal(guardrailText({...CONTEXT,safety_guardrails:[{id:'play_cap',label:'Cap',value:'x'}]}).text,'Direct-apply · Speaker safety active');
  for(const context of [null,{},{safety_guardrails:'x'},{direct_apply_enabled:true,safety_guardrails:[{}]}])assert.deepEqual(guardrailText(context),{text:'Speaker-safety limits always apply',detail:''});
});
test('audio readiness says what was read, never that sound can be heard',()=>{
  const cases=[[null,'not checked'],[{},'not checked'],[{available:false},'service unavailable'],[{available:true},'service answering'],[{available:true,readback:{device_mode:'file'}},'virtual output only'],[{available:true,readback:{device_mode:'standby'}},'standby, no output device']];
  for(const [audio,text] of cases)assert.equal(audioReadiness(audio).text,'Audio: '+text);
});
test('panel: the strip shows agent, audio and guardrails, and locks with the page',async t=>{
  let finish;const {panel,strip,chips}=await open(t,{chat:()=>new Promise(resolve=>{finish=resolve;})});
  assert.deepEqual(strip(),['Agent: ready','Audio: not checked',RAILS]);
  panel.setAudio({available:true});assert.equal(strip()[1],'Audio: service answering');
  assert.match(panel.el('chat-health').children[2].title,/cut-only[^]*4 hours/);
  const run=chips()[0].onclick();await settle();assert.equal(strip()[0],'Agent: working');finish(SAVED);await run;
  panel.setStatus(UNCONFIGURED);assert.equal(strip()[0],'Agent: not available');
  panel.setAuthenticated(false);assert.deepEqual(strip(),['Agent: locked','Audio: not checked','Speaker-safety limits always apply']);
});
test('panel: the strip falls back when the server has no context',async t=>{
  const {strip}=await open(t,{context:new Error('offline')});assert.deepEqual(strip(),['Agent: ready','Audio: not checked','Speaker-safety limits always apply']);
});

// ---- timeline ----
const RECORD={...SAVED,items:[{role:'user',content:'Go'},{role:'assistant',content:'',tool_calls:[{id:'t1',name:'room_list',arguments:{}},{id:'t2',name:'audio_volume_set',arguments:{level:200,token:'[redacted]'}}]},
  {role:'tool',tool_call_id:'t1',name:'room_list',ok:true,content:'{"ok":true,"result":["Garage"]}'},{role:'tool',tool_call_id:'t2',name:'audio_volume_set',ok:false,content:'{"ok":false,"error":{"message":"Too loud"}}'},{role:'assistant',content:'Done.'}],
  runs:[{tool_calls:[{id:'t1',duration_ms:42},{id:'t2',duration_ms:1500}]}]};
const rows=panel=>panel.el('chat-messages').withClass('chat-tool');
const part=(row,name)=>row.withClass(name)[0]?.textContent;
const pre=row=>row.all().filter(node=>node.tag==='pre').map(node=>node.textContent);
test('arguments text is readable, bounded and empty without arguments',()=>{
  assert.equal(argumentsText({level:30}),'{\n  "level": 30\n}');assert.equal(argumentsText({a:'x'.repeat(5000)}).length,2000);
  for(const value of [{},null,undefined,'x'])assert.equal(argumentsText(value),'');
});
test('saved entries carry arguments, output and duration; an older record has none',()=>{
  const [,first,second]=conversationEntries(RECORD);
  assert.deepEqual([first.duration,first.output,first.detail],[42,'["Garage"]','']);
  assert.deepEqual([second.duration,second.output,second.detail,second.arguments.level],[1500,'','Too loud',200]);
  const [old]=conversationEntries({items:[{role:'tool',name:'room_list',ok:true,content:'not JSON'}]});
  assert.deepEqual([old.duration,old.arguments,old.output],[undefined,undefined,'not JSON']);
});
test('live entries work with and without the timeline fields',()=>{
  const events=[{type:'tool_call',id:'1',name:'room_list',summary:'a=1',arguments:{a:1}},{type:'tool_result',id:'1',ok:true,duration_ms:7,result_summary:'one room'}];
  assert.deepEqual(events.reduce(applyEvent,[]),[{kind:'tool',id:'1',name:'room_list',summary:'a=1',arguments:{a:1},state:'done',detail:'',duration:7,output:'one room'}]);
  const [old]=[{type:'tool_call',id:'1',name:'room_list',summary:'a=1'},{type:'tool_result',id:'1',ok:true}].reduce(applyEvent,[]);
  assert.deepEqual([old.state,old.output,old.arguments,old.summary],['done','',undefined,'a=1']);
});
test('panel: a saved turn shows one timeline between its messages, with status, name, duration and details',async t=>{
  const {panel,log}=await open(t);panel.record=RECORD;panel.render();
  assert.deepEqual(log(),['You: Go','Done: room_list','Failed: audio_volume_set · Too loud','Agent: Done.']);
  assert.equal(panel.el('chat-messages').withClass('chat-timeline').length,1);
  const [first,second]=rows(panel);
  assert.deepEqual(['status','duration'].map(name=>part(first,'chat-tool-'+name)),['OK','42 ms']);
  assert.equal(part(second,'chat-tool-status'),'Error');assert.ok(part(second,'chat-tool-duration'));
  assert.deepEqual(pre(first),['["Garage"]']);assert.match(pre(second)[0],/"level": 200[^]*\[redacted\]/);assert.equal(pre(second)[1],'Too loud');
});
test('panel: details start closed and stay open across redraws, live and saved',async t=>{
  let emit,finish;const {panel}=await open(t,{chat:(_,onEvent)=>{emit=onEvent;return new Promise(resolve=>{finish=resolve;});}});
  panel.el('chat-message').value='Go';const run=panel.send();await settle();
  emit({type:'run_start'});emit({type:'tool_call',id:'t2',name:'audio_volume_set',summary:'level=200',arguments:{level:200}});
  const details=()=>rows(panel).at(-1).withClass('chat-tool-details')[0];
  assert.equal(part(rows(panel)[0],'chat-tool-status'),'Running');assert.equal(part(rows(panel)[0],'chat-tool-duration'),undefined);
  assert.equal(details().tag,'details');assert.equal(details().children[0].tag,'summary');assert.equal(details().open,false);
  const node=details();node.open=true;node.ontoggle();
  emit({type:'tool_result',id:'t2',name:'audio_volume_set',ok:false,error:{message:'Too loud'},duration_ms:1500});
  assert.notEqual(details(),node);assert.equal(details().open,true);assert.equal(part(rows(panel)[0],'chat-tool-status'),'Error');
  finish(RECORD);await run;assert.equal(details().open,true);
  const saved=details();saved.open=false;saved.ontoggle();panel.render();assert.equal(details().open,false);
});
test('panel: tool text is inserted as text, never as markup',async t=>{
  const {panel}=await open(t),evil='<img src=x onerror=alert(1)>';
  panel.record={...SAVED,items:[{role:'tool',tool_call_id:'t1',name:evil,ok:false,content:JSON.stringify({ok:false,error:{message:evil}})}]};panel.render();
  assert.equal(pre(rows(panel)[0])[0],evil);assert.ok(rows(panel)[0].all().every(node=>node.innerHTML===undefined));
});
