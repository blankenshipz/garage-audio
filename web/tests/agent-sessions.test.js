// Managing saved conversations, and what the Chat page shows about the changes of each turn.
import test from 'node:test';
import assert from 'node:assert/strict';
import {conversationEntries,applyEvent,sessionTitle,sessionOption,mutationBadge,exportFilename,downloadJSON,durationText,changeRow,undoOffer,CONVERSATION_KEY} from '../chat.js';
import {ApiError} from '../api.js';
import {READY,panelFixture,settle} from './chat-panel.js';
const ID='a'.repeat(32),OTHER_ID='b'.repeat(32),MANAGE=['chat-rename','chat-export','chat-clear','chat-delete'];
const change=(fields={})=>({tool:'dsp_eq_set',label:'Applied EQ filters',target:'Left',status:'ok',error:null,changed:true,duration_ms:120,revert_available:false,revert_action:null,dsp_revision:null,...fields});
const DSP=(revision=5)=>({changes_made:[change({revert_available:true,revert_action:'dsp_revert',dsp_revision:revision})],change_summary:{mutating_calls:1,failed:0,dsp_changes:1,dsp_revert_available:true,revert_action:'dsp_revert',dsp_revision:revision}});
const VOLUME={changes_made:[change({tool:'audio_volume_set',label:'Set the volume',target:'999%',status:'error',error:'level: must be <= 100',changed:false,duration_ms:1540})],change_summary:{mutating_calls:1,failed:1,dsp_changes:0,dsp_revert_available:false,revert_action:null,dsp_revision:null}};
const REVERTED={changes_made:[change({tool:'dsp_revert',label:'Reverted DSP',target:null,dsp_revision:6})],change_summary:{mutating_calls:1,failed:0,dsp_changes:1,dsp_revert_available:false,revert_action:null,dsp_revision:null}};
const turn=(changes={},text='Done.')=>[{role:'user',content:'Go'},{role:'assistant',content:text,...changes}];
const saved=(items=turn(),fields={})=>({id:ID,version:7,name:'Bass',title:'Bass',updated_at:1000,state:'completed',items,...fields});
const entry=(record,fields={})=>{const {items,...rest}=record;return {...rest,message_count:2,mutating_tool_call_count:0,last_activity:900,...fields};};
const OTHER=saved(turn({},'Other reply'),{id:OTHER_ID,title:'Other',version:2});

// A server with two conversations. replies: per operation, a function or a value; an Error is thrown.
async function open(t,{record=saved(),canMutate=true,replies={},prompt,confirm=()=>true,chat,list}={}){
  const before={prompt:globalThis.prompt,confirm:globalThis.confirm};Object.assign(globalThis,{prompt:prompt??(()=>null),confirm});t.after(()=>Object.assign(globalThis,before));
  const downloads=[],changed=[],server={record,revision:5};
  const operation=(name,args)=>{
    if(name in replies){const reply=typeof replies[name]==='function'?replies[name](args,server):replies[name];if(reply instanceof Error)throw reply;return reply;}
    if(name==='agent.session.list')return list?.(server)??[entry(server.record,{mutating_tool_call_count:3}),entry(OTHER)];
    if(name==='agent.session.get')return args.id===OTHER_ID?OTHER:server.record;
    if(name==='agent.session.rename')return server.record={...server.record,title:args.title,name:args.title,version:server.record.version+1};
    if(name==='agent.session.clear')return server.record={...server.record,items:[],runs:[],state:'idle',version:server.record.version+1};
    if(name==='dsp_status')return {revision:server.revision};
    if(name==='dsp_revert')return {reverted:true,revision:++server.revision,playback_stopped:true};
  };
  const fixture=panelFixture({operation,chat},READY,{download:(...args)=>downloads.push(args),onChanged:()=>changed.push(true)}),{panel}=fixture;
  fixture.stored.set(CONVERSATION_KEY,ID);panel.setAccess({canMutate});panel.setAuthenticated(true);await settle();await settle();
  t.after(()=>panel.setAuthenticated(false)); // stops the watch timer
  const messages=()=>panel.el('chat-messages');
  fixture.calls.length=0;
  return {...fixture,server,downloads,changed,cards:()=>messages().withClass('chat-changes').map(card=>card.text()),
    undo:()=>messages().withClass('chat-undo')[0]?.children.find(node=>node.tag==='button')??null,undoText:()=>messages().withClass('chat-undo')[0]?.children.at(-1).textContent??null,
    options:()=>panel.el('chat-session').children.map(option=>option.textContent)};
}
const names=calls=>calls.map(([name])=>name);

test('a session is described by title, messages, last activity and change calls',()=>{
  const at=new Date(900*1000).toLocaleString();
  assert.equal(sessionOption(entry(saved(),{mutating_tool_call_count:3})),`Bass · 2 messages · last active ${at} · 3 change calls`);
  assert.equal(sessionOption(entry(saved(),{message_count:1,mutating_tool_call_count:0})),`Bass · 1 message · last active ${at}`);
  assert.equal(mutationBadge({mutating_tool_call_count:1}),'1 change call');
  // An older server sends no counts and no title.
  assert.equal(sessionOption({name:'Old',updated_at:900}),`Old · last active ${at}`);assert.equal(sessionTitle({}),'Conversation');
});
test('panel: the switcher lists every session and marks the open one',async t=>{
  const {panel,options}=await open(t),meta=panel.el('chat-session-meta');
  assert.equal(options().length,3);assert.match(options()[1],/^Bass · 2 messages · last active .* · 3 change calls$/);assert.match(options()[2],/^Other · 2 messages/);assert.doesNotMatch(options()[2],/change/);
  assert.equal(panel.el('chat-session').value,ID);assert.match(meta.text(),/^2 messages · last active/);
  assert.deepEqual(meta.withClass('chat-mutations').map(node=>node.textContent),['3 change calls']);
});
test('panel: switching reads the chosen session and remembers it',async t=>{
  const {panel,calls,stored,log}=await open(t),select=panel.el('chat-session');
  select.value=OTHER_ID;await select.onchange();
  assert.deepEqual(calls,[['agent.session.get',{id:OTHER_ID}]]);assert.equal(stored.get(CONVERSATION_KEY),OTHER_ID);assert.ok(log().includes('Agent: Other reply'));
  assert.equal(panel.el('chat-session-meta').withClass('chat-mutations').length,0);
});
test('panel: a new session is created and appears in the list',async t=>{
  const fresh=saved([],{id:'c'.repeat(32),title:'Conversation',version:1}),{panel,calls,stored}=await open(t,{replies:{'agent.session.create':fresh}});
  await panel.el('chat-new').onclick();
  assert.deepEqual(names(calls),['agent.session.create','agent.session.list']);assert.equal(stored.get(CONVERSATION_KEY),fresh.id);assert.equal(panel.el('chat-session').value,fresh.id);
});
test('panel: rename sends the trimmed title with the loaded version',async t=>{
  let shown;const {panel,calls,options,text}=await open(t,{prompt:(_,value)=>{shown=value;return '  Deep bass ';}});
  await panel.el('chat-rename').onclick();
  assert.equal(shown,'Bass');assert.deepEqual(calls,[['agent.session.rename',{id:ID,expected_version:7,title:'Deep bass'}],['agent.session.list',undefined]]);
  assert.match(options()[1],/^Deep bass/);assert.equal(text('chat-feedback'),'Conversation renamed.');
  await panel.rename();assert.equal(calls.length,2,'the same title again sends nothing');
  globalThis.prompt=()=>'Again';await panel.rename();assert.equal(calls[2][1].expected_version,8,'the next change uses the new version');
});
test('panel: a declined, empty, too long or refused title changes nothing',async t=>{
  const {panel,calls,options,text}=await open(t,{replies:{'agent.session.rename':new ApiError({code:'version_conflict',message:'Agent session changed; reload before editing'})}});
  for(const [answer,feedback] of [[null,/retrieved/],['   ',/1 to 120/],['x'.repeat(121),/1 to 120/]]){globalThis.prompt=()=>answer;await panel.rename();assert.match(text('chat-feedback'),feedback);}
  assert.deepEqual(calls,[]);
  globalThis.prompt=()=>'New';await panel.rename();assert.equal(text('chat-feedback'),'Agent session changed; reload before editing');assert.match(options()[1],/^Bass/);
});
test('panel: a failed list read after a rename does not hide the success',async t=>{
  let fail=false;const {panel,text,options}=await open(t,{prompt:()=>'Deep',list:()=>{if(fail)throw new ApiError({message:'Down'});}});
  fail=true;await panel.rename();assert.equal(text('chat-feedback'),'Conversation renamed.');assert.match(options()[1],/^Deep/);
});
test('panel: clear asks first, sends the version and empties the log',async t=>{
  let asked='';const {panel,calls,log,text}=await open(t,{record:saved(turn(VOLUME)),confirm:question=>{asked=question;return false;}});
  await panel.el('chat-clear').onclick();assert.match(asked,/“Bass”.*cannot be restored/);assert.deepEqual(calls,[]);
  globalThis.confirm=()=>true;await panel.el('chat-clear').onclick();
  assert.deepEqual(calls,[['agent.session.clear',{id:ID,expected_version:7}],['agent.session.list',undefined]]);
  assert.match(log().join(),/^No messages yet/);assert.equal(panel.record.version,8);assert.equal(text('chat-feedback'),'History cleared.');
});
test('panel: delete sends the version and forgets the session',async t=>{
  const {panel,calls,stored}=await open(t,{replies:{'agent.session.delete':{deleted:true,id:ID}}});
  await panel.el('chat-delete').onclick();
  assert.deepEqual(calls,[['agent.session.delete',{id:ID,expected_version:7}],['agent.session.list',undefined]]);assert.equal(stored.has(CONVERSATION_KEY),false);assert.equal(panel.record,null);
});
test('panel: export downloads the transcript and tool log exactly as the server sent them',async t=>{
  const file={format:'garage-audio-agent-session',format_version:1,messages:[{role:'user',content:'Go'}],tool_calls:[{tool:'room_create',arguments:{api_key:'[redacted]'}}]};
  const {panel,calls,downloads,text}=await open(t,{replies:{'agent.session.export':file}});
  await panel.el('chat-export').onclick();
  assert.deepEqual(calls,[['agent.session.export',{id:ID}]]);assert.equal(downloads.length,1);assert.equal(downloads[0][0],exportFilename({id:ID}));assert.equal(downloads[0][1],file);assert.match(text('chat-feedback'),/exported/);
  assert.equal(exportFilename({id:ID},new Date('2026-01-02T03:04:05Z')),'garage-conversation-aaaaaaaa-2026-01-02.json');
});
test('panel: a refused export downloads nothing',async t=>{
  const {panel,downloads,text}=await open(t,{replies:{'agent.session.export':new ApiError({code:'export_unavailable',message:'Not checked',requirements:['Read it here']})}});
  await panel.exportSession();assert.deepEqual(downloads,[]);assert.equal(text('chat-feedback'),'Not checked Read it here');
});
test('downloadJSON saves readable JSON through a temporary link',async t=>{
  const create=URL.createObjectURL,revoke=URL.revokeObjectURL,make=document.createElement;let blob,link,clicked=0;t.mock.timers.enable({apis:['setTimeout']});const revoked=[];
  URL.createObjectURL=value=>{blob=value;return 'blob:x';};URL.revokeObjectURL=url=>revoked.push(url);document.body={append(){}};document.createElement=()=>link={click(){clicked++;},remove(){}};
  t.after(()=>{URL.createObjectURL=create;URL.revokeObjectURL=revoke;document.createElement=make;delete document.body;});
  downloadJSON('x.json',{a:1});t.mock.timers.tick(10000);
  assert.deepEqual([link.href,link.download,clicked,blob.type,revoked],['blob:x','x.json',1,'application/json',['blob:x']]);assert.equal(await blob.text(),'{\n  "a": 1\n}\n');
});
test('panel: a viewer sees sessions and changes, but no control that manages or undoes them',async t=>{
  const {panel,calls,options,cards,undo}=await open(t,{record:saved(turn(DSP())),canMutate:false,prompt:()=>'New'});
  assert.equal(options().length,3);assert.equal(cards().length,1);assert.equal(undo(),null);
  for(const id of MANAGE){assert.equal(panel.el(id).disabled,true,id);assert.equal(panel.el(id).attributes['data-operator'],'',id);}
  for(const act of ['rename','clearHistory','exportSession','remove','revertDsp','readRevision'])await panel[act]();
  assert.deepEqual(calls,[]);
  panel.setAccess({canMutate:true});await settle();for(const id of MANAGE)assert.equal(panel.el(id).disabled,false,id);assert.equal(undo().disabled,false);
  panel.setAccess({canMutate:false});assert.equal(undo(),null);
});
test('panel: a session cannot be managed, nor its DSP change undone, while the agent works',async t=>{
  const {panel,calls,undo}=await open(t,{record:saved(turn(DSP()),{state:'running'})});
  for(const id of MANAGE)assert.equal(panel.el(id).disabled,true,id);assert.equal(undo().disabled,true);
  for(const act of ['rename','clearHistory','exportSession','remove','revertDsp'])await panel[act]();
  assert.deepEqual(calls,[]);
});

test('a change is shown with label, target, status and duration',()=>{
  assert.deepEqual(changeRow(change()),{state:'ok',label:'Applied EQ filters',target:'Left',status:'OK',duration:'120 ms'});
  assert.deepEqual(changeRow(VOLUME.changes_made[0]),{state:'error',label:'Set the volume',target:'999%',status:'Failed: level: must be <= 100',duration:'1.5 s'});
  assert.equal(changeRow(change({changed:false})).status,'Nothing changed');
  assert.deepEqual(changeRow({tool:'x'}),{state:'error',label:'x',target:'',status:'Failed',duration:''});
  assert.deepEqual([0,999,1000,null,undefined,-1].map(durationText),['0 ms','999 ms','1.0 s','','','']);
});
test('changes close their turn, also when a run failed before it answered',()=>{
  const failed=[{role:'user',content:'Go'},{role:'assistant',content:'',tool_calls:[],...DSP()},{role:'tool',name:'dsp_eq_set',ok:true,content:'{}'},...turn()];
  assert.deepEqual(conversationEntries({items:failed}).map(e=>e.kind),['user','tool','changes','user','assistant']);
  assert.deepEqual(conversationEntries({items:turn({changes_made:[]})}).map(e=>e.kind),['user','assistant']);
  assert.deepEqual(conversationEntries({items:turn({changes_made:'x'})}).map(e=>e.kind),['user','assistant']);
});
test('done and error events both carry the changes of the turn',()=>{
  for(const type of ['done','error']){
    const entries=applyEvent([{kind:'assistant',text:'Hi'}],{type,...DSP()});assert.deepEqual(entries.map(e=>e.kind),['assistant','changes']);assert.equal(entries[1].changes[0].label,'Applied EQ filters');
    assert.equal(applyEvent([],{type,changes_made:[]}).length,0);
  }
});
test('only the last turn that touched the DSP offers to undo it',()=>{
  const offer=(...turns)=>undoOffer(conversationEntries({items:turns.flatMap(changes=>turn(changes))}));
  assert.equal(offer({}),null);assert.equal(offer(VOLUME),null);
  assert.equal(offer(DSP(5)).revision,5);assert.equal(offer(DSP(5),DSP(6)).revision,6);
  assert.equal(offer(DSP(5),VOLUME,{}).revision,5,'a later turn without a DSP change keeps the offer');
  assert.equal(offer(DSP(5),REVERTED),null,'the agent has undone it already');
  assert.equal(offer({changes_made:DSP(8).changes_made}).revision,8,'the entry alone is enough');
});
test('panel: saved replies show their changes as cards, with one undo button',async t=>{
  const {cards,undo,panel}=await open(t,{record:saved([...turn(DSP(4)),...turn(VOLUME),...turn(DSP(5))])});
  assert.equal(cards().length,3);assert.match(cards()[0],/^Changes made · 1 \| Applied EQ filters \| Left \| OK \| 120 ms$/);
  assert.match(cards()[1],/^Changes made · 1 \(1 failed\) \| Set the volume \| 999% \| Failed: level: must be <= 100 \| 1\.5 s$/);
  assert.match(cards()[2],/Undo DSP change/);assert.equal(undo().disabled,false);assert.equal(panel.el('chat-messages').withClass('chat-undo').length,1);
  assert.deepEqual(panel.el('chat-messages').withClass('chat-change').map(node=>node.className),['chat-change ok','chat-change error','chat-change ok']);
});
test('panel: done and error events show the changes live, then the saved ones; the list is reread',async t=>{
  for(const type of ['done','error']){
    let emit,finish;const after=saved([...turn(),...turn(DSP())],{version:9}),{panel,calls,cards,undo,server}=await open(t,{chat:(_,onEvent)=>{emit=onEvent;return new Promise((resolve,reject)=>{finish=type==='done'?()=>resolve(after):()=>reject(Object.assign(new ApiError({message:'Failed'}),{session:after}));});}});
    panel.el('chat-message').value='Go';const sent=panel.send();await settle();
    emit({type:'run_start'});emit({type:'delta',text:'Ok.'});emit({type,session:after,...DSP()});
    assert.match(cards()[0],/Applied EQ filters \| Left \| OK/);assert.equal(undo(),null,'no undo before the run has ended');
    server.record=after;finish();await sent;assert.equal(cards().length,1);assert.equal(undo().disabled,false);assert.ok(names(calls).includes('agent.session.list'));
  }
});
test('panel: undo checks the revision, reverts once and reports it',async t=>{
  let release;const {panel,calls,undo,undoText,text,changed}=await open(t,{record:saved(turn(DSP(5))),replies:{dsp_revert:()=>new Promise(resolve=>{release=()=>resolve({reverted:true,revision:6});})}});
  const button=undo(),first=button.onclick();button.onclick();await settle();
  assert.equal(undo().disabled,true);assert.equal(undo().textContent,'Undoing…');assert.deepEqual(calls,[['dsp_status',undefined],['dsp_revert',{}]]);
  release();await first;
  assert.equal(undo(),null);assert.match(undoText(),/^DSP change undone\. Playback is stopped/);assert.equal(text('chat-feedback'),undoText());assert.equal(changed.length,1);
  await panel.revertDsp();button.onclick();await settle();assert.equal(calls.length,2,'it cannot be sent again');
});
test('panel: a failed undo says so and can be tried again',async t=>{
  let fail=true;const {undo,undoText,text,calls,changed}=await open(t,{record:saved(turn(DSP(5))),replies:{dsp_revert:()=>fail?new ApiError({code:'nothing_to_revert',message:'No earlier configuration',requirements:['Read dsp_status']}):{revision:6}}});
  await undo().onclick();assert.equal(undoText(),'Not confirmed: No earlier configuration Read dsp_status');assert.equal(text('chat-feedback'),'No earlier configuration Read dsp_status');assert.equal(undo().disabled,false);assert.equal(changed.length,0);
  fail=false;await undo().onclick();assert.equal(undo(),null);assert.equal(names(calls).filter(name=>name==='dsp_revert').length,2);
});
test('panel: an outdated undo is not offered, and is refused when it became outdated since',async t=>{
  const fixture=await open(t,{record:saved(turn(DSP(5)))});
  fixture.server.revision=9;await fixture.undo().onclick();
  assert.deepEqual(names(fixture.calls),['dsp_status']);assert.match(fixture.text('chat-feedback'),/^Nothing was undone/);assert.equal(fixture.undo(),null);assert.match(fixture.undoText(),/cannot be undone from here/);
  const reopened=await open(t,{record:saved(turn(DSP(4)))});assert.equal(reopened.undo(),null);assert.match(reopened.undoText(),/cannot be undone from here/);
});
test('panel: without a readable DSP state nothing is reverted',async t=>{
  const {undo,undoText,calls}=await open(t,{record:saved(turn(DSP(5))),replies:{dsp_status:new ApiError({message:'Worker down'})}});
  await undo().onclick();assert.deepEqual(names(calls),['dsp_status']);assert.equal(undoText(),'Not confirmed: Worker down');
});
test('panel: locking the page removes the changes and the undo state',async t=>{
  const {panel,cards}=await open(t,{record:saved(turn(DSP(5)))});await panel.revertDsp();panel.setAuthenticated(false);
  assert.deepEqual(cards(),[]);assert.equal(panel.undo,null);assert.equal(panel.dspRevision,null);assert.equal(panel.el('chat-session-meta').hidden,true);
});
