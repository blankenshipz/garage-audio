import test from 'node:test';
import assert from 'node:assert/strict';
import {conversationArgs,conversationItems,conversationEntries,applyEvent,agentStatusText,budgetText,toolLabel,ChatPanel,CONVERSATION_KEY} from '../chat.js';
import {GarageAPI,ApiError,EventParser} from '../api.js';
const READY={inference_enabled:true,state:'ready',provider:'anthropic',model:'claude-opus-5-6'};
const UNCONFIGURED={inference_enabled:false,state:'agent_not_configured',reason:'x',requirements:['Set ANTHROPIC_API_KEY']};

// Just enough DOM for the panel: the elements it looks up by id, and append/replaceChildren.
class Node{
  constructor(tag){Object.assign(this,{tag,children:[],textContent:'',value:'',className:'',hidden:false,disabled:false,attributes:{},siblings:[]});}
  setAttribute(name,value){this.attributes[name]=value;}
  append(...nodes){this.children.push(...nodes);}
  add(node){this.children.push(node);}
  before(node){this.siblings.push(node);}
  replaceChildren(...nodes){this.children=nodes;}
  find(id){for(const node of [...this.siblings,...this.children]){const hit=node.id===id?node:node.find(id);if(hit)return hit;}return null;}
}
globalThis.Option=class extends Node{constructor(text,value){super('option');this.textContent=text;this.value=value;}};
globalThis.document={createElement:tag=>new Node(tag)};
function panelFixture(api,status=READY){
  const host=new Node('section');
  Object.defineProperty(host,'innerHTML',{set(html){for(const [,tag,id] of html.matchAll(/<(\w+)[^>]*? id="([^"]+)"/g)){const node=new Node(tag);node.id=id;host.children.push(node);}}});
  host.querySelector=selector=>host.find(selector.slice(1));
  const calls=[],stored=new Map(),panel=new ChatPanel({operation:async(name,args)=>{calls.push([name,args]);return api.operation?.(name,args)??({'agent.status':status,'agent.session.list':[],'agent.session.create':{id:'a',version:1,name:'n',updated_at:1,state:'idle',items:[]}})[name];},chat:api.chat},
    {host,storage:{getItem:key=>stored.get(key)??null,setItem:(key,value)=>stored.set(key,value),removeItem:key=>stored.delete(key)}});
  const log=()=>{const messages=panel.el('chat-messages');return messages.children.flatMap(n=>n.id==='chat-live'?n.children:[n]).map(n=>n.tag==='article'?`${n.children[0].textContent}: ${n.children[1].textContent}`:n.textContent);};
  return {panel,calls,stored,log,text:id=>panel.el(id).textContent};
}
const settle=()=>new Promise(resolve=>setTimeout(resolve,0));

test('saved message uses current server version, not invented authority',()=>{
  assert.deepEqual(conversationArgs({id:'abc',version:7},'  My room  '),{id:'abc',expected_version:7,message:'My room'});
});
test('conversation renders only actual server messages, not status as an assistant reply',()=>{
  assert.deepEqual(conversationItems({items:[{role:'user',content:'Hello'},{role:'system',content:'Disabled'},{role:'assistant',content:'Retained actual response'},{role:'assistant',content:{}}]}),[{role:'user',content:'Hello'},{role:'assistant',content:'Retained actual response'}]);
  assert.deepEqual(conversationItems(null),[]);
  assert.equal(CONVERSATION_KEY,'garage-chat-session');
});
test('agent status names the provider, or says what to configure',()=>{
  assert.equal(agentStatusText(READY),'Agent ready (anthropic / claude-opus-5-6)');
  assert.match(agentStatusText(UNCONFIGURED),/^Configure an AI provider key to enable agent replies\. Set ANTHROPIC_API_KEY/);
  assert.match(agentStatusText({inference_enabled:false,state:'agent_base_url_invalid',reason:'Bad URL'}),/^Bad URL/);
});
test('multi-turn history shows messages and tool badges in order',()=>{
  const items=[{role:'user',content:'Volume 30'},{role:'assistant',content:'',tool_calls:[{id:'t1',name:'audio_volume_set',arguments:{level:30}}]},
    {role:'tool',tool_call_id:'t1',name:'audio_volume_set',ok:true,content:'{"ok":true}'},{role:'assistant',content:'Done.'},{role:'user',content:'Now 200'},
    {role:'tool',tool_call_id:'t2',name:'audio_volume_set',ok:false,content:'{"ok":false,"error":{"message":"level: must be <= 100"}}'},{role:'assistant',content:'I can',partial:true}];
  const entries=conversationEntries({items});
  assert.deepEqual(entries.map(e=>e.kind==='tool'?toolLabel(e):`${e.kind}: ${e.text}`),['user: Volume 30','Done: audio_volume_set','assistant: Done.','user: Now 200','Failed: audio_volume_set · level: must be <= 100','assistant: I can']);
  assert.equal(entries.at(-1).partial,true);assert.deepEqual(conversationEntries(null),[]);
});
test('stream events build text and tool activity',()=>{
  const entries=[];for(const event of [{type:'delta',text:'Let '},{type:'delta',text:'me.'},{type:'tool_call',id:'1',name:'dsp_status',summary:''}])applyEvent(entries,event);
  assert.equal(toolLabel(entries[1]),'Running dsp_status…');
  for(const event of [{type:'tool_result',id:'1',name:'dsp_status',ok:true,error:null},{type:'delta',text:'Flat.'},{type:'done',session:{}}])applyEvent(entries,event);
  assert.deepEqual(entries.map(e=>e.text??toolLabel(e)),['Let me.','Done: dsp_status','Flat.']);
});
test('event parser accepts any chunking and skips keep-alive comments',()=>{
  const text=': ping\n\nevent: delta\ndata: {"text":"a\\n\\nb"}\n\nevent: done\ndata: {"session":{"id":"x"}}\n\n';
  for(const size of [1,7,1000]){const events=[],parser=new EventParser(e=>events.push(e));for(let i=0;i<text.length;i+=size)parser.push(text.slice(i,i+size));
    assert.deepEqual(events,[{text:'a\n\nb',type:'delta'},{session:{id:'x'},type:'done'}]);}
});
function streaming(text,{type='text/event-stream; charset=utf-8',status=200}={}){return new Response(text,{status,headers:{'Content-Type':type}});}
test('api.chat streams, reports failures with the saved conversation, and falls back to JSON',async()=>{
  const paths=[],api=reply=>new GarageAPI(async path=>{paths.push(path);return reply(path);}),events=[];
  assert.deepEqual(await api(()=>streaming('event: delta\ndata: {"text":"é"}\n\nevent: done\ndata: {"session":{"id":"s"}}\n\n')).chat({},e=>events.push(e.type)),{id:'s'});
  assert.deepEqual(events,['delta','done']);
  await assert.rejects(api(()=>streaming('event: error\ndata: {"error":{"code":"agent_auth_failed","message":"m"},"session":{"id":"s"}}\n\n')).chat({}),e=>e instanceof ApiError&&e.code==='agent_auth_failed'&&e.session.id==='s');
  await assert.rejects(api(()=>streaming('event: delta\ndata: {"text":"x"}\n\n')).chat({}),{code:'stream_interrupted'});
  await assert.rejects(api(()=>streaming('{"ok":false,"error":{"code":"version_conflict"}}',{type:'application/json'})).chat({}),{code:'version_conflict'});
  paths.length=0;assert.deepEqual(await api(path=>path==='/api/chat/stream'?streaming('{}',{type:'application/json',status:404}):streaming('{"ok":true,"result":{"id":"j"}}',{type:'application/json'})).chat({}),{id:'j'});
  assert.deepEqual(paths,['/api/chat/stream','/api/operations']);
});
test('panel: banner and composer follow the live agent status',async()=>{
  const {panel,text}=panelFixture({},UNCONFIGURED);panel.setAuthenticated(true);await settle();
  assert.match(text('chat-policy-text'),/^Configure an AI provider key to enable agent replies/);assert.equal(panel.el('chat-save').disabled,true);
  panel.setStatus(READY);
  assert.match(text('chat-policy-text'),/^Agent ready \(anthropic \/ claude-opus-5-6\)/);assert.equal(panel.el('chat-save').disabled,false);
  assert.doesNotMatch(text('chat-policy-text'),/cannot start sound|approve/);
});
test('panel: streams a reply with tool badges, cancels, and then shows the saved turns',async()=>{
  let emit,finish;const {panel,calls,log,text}=panelFixture({chat:(args,onEvent)=>{emit=onEvent;return new Promise(resolve=>{finish=resolve;});}});
  panel.setAuthenticated(true);await settle();panel.el('chat-message').value='Volume 30';const sent=panel.send();await settle();
  assert.deepEqual(log(),['You: Volume 30']);assert.equal(panel.el('chat-cancel').hidden,true);
  emit({type:'run_start'});emit({type:'delta',text:'On '});emit({type:'delta',text:'it.'});emit({type:'tool_call',id:'1',name:'audio_volume_set',summary:'level=30'});
  assert.deepEqual(log(),['You: Volume 30','Agent: On it.','Running audio_volume_set…']);
  emit({type:'tool_result',id:'1',name:'audio_volume_set',ok:true,error:null});assert.equal(log().at(-1),'Done: audio_volume_set');
  assert.equal(panel.el('chat-cancel').hidden,false);await panel.cancel();assert.deepEqual(calls.at(-1),['agent.cancel',{id:'a',expected_version:1}]);
  finish({id:'a',version:3,name:'n',updated_at:2,state:'cancelled',items:[{role:'user',content:'Volume 30'},{role:'tool',name:'audio_volume_set',ok:true,content:'{}'},{role:'assistant',content:'On it.',partial:true}]});await sent;
  assert.deepEqual(log(),['You: Volume 30','Done: audio_volume_set','Agent · stopped early: On it.']);assert.equal(text('chat-run-state'),'Last run cancelled');assert.equal(panel.el('chat-cancel').hidden,true);
});
test('panel: a refused message returns to the input; an interrupted stream is read back, not resent',async()=>{
  let version=1,sends=0,error=new ApiError({code:'agent_busy',message:'Busy'});
  const {panel,log}=panelFixture({operation:name=>name==='agent.session.get'?{id:'a',version,name:'n',updated_at:1,state:'completed',items:version>1?[{role:'user',content:'Hi'},{role:'assistant',content:'Hello.'}]:[]}:undefined,chat:async()=>{sends++;throw error;}});
  panel.setAuthenticated(true);await settle();panel.el('chat-message').value='Hi';await panel.send();
  assert.equal(panel.el('chat-message').value,'Hi');assert.equal(panel.el('chat-feedback').textContent,'Busy');
  version=3;error=new ApiError({code:'stream_interrupted',message:'Ended'});await panel.send();
  assert.equal(panel.el('chat-message').value,'');assert.deepEqual(log(),['You: Hi','Agent: Hello.']);assert.equal(sends,2);
});
const limit=(limit,remaining,resets_at=null)=>({limit,remaining,resets_at});
const HOSTED={runs_per_hour:limit(30,29),runs_per_day:limit(200,180),tokens_per_day:limit(2000000,1500000)};
const LOCAL={...HOSTED,tokens_per_day:limit(null,null)};
test('budget text: hosted provider, local model and exhausted limits',()=>{
  assert.equal(budgetText(HOSTED),`29 runs left this hour and 180 today, with ${(1500000).toLocaleString()} tokens left today.`);
  assert.equal(budgetText(LOCAL),'29 runs left this hour and 180 today.');
  assert.match(budgetText({...LOCAL,runs_per_hour:limit(30,1)}),/^1 run left this hour/);
  const paused=at=>`The agent is paused until ${new Date(at*1000).toLocaleString()} because a usage limit is reached; the other controls still work.`;
  assert.equal(budgetText({...LOCAL,runs_per_hour:limit(30,0,1800000000)}),paused(1800000000));
  assert.equal(budgetText({...HOSTED,tokens_per_day:limit(2000000,0,1800050000)}),paused(1800050000));
  assert.equal(budgetText({runs_per_hour:limit(30,0,1800000000),runs_per_day:limit(200,0,1800070000),tokens_per_day:limit(2000000,5)}),paused(1800070000),'the latest reset counts');
});
test('an absent or malformed budget gives no text, never "0 left"',()=>{
  for(const budget of [undefined,null,{},[],'x',7,{runs_per_hour:HOSTED.runs_per_hour},{...HOSTED,tokens_per_day:undefined},{...HOSTED,runs_per_day:null},
    {...HOSTED,runs_per_hour:{limit:30}},{...HOSTED,runs_per_hour:limit(30,'0')},{...HOSTED,runs_per_hour:limit(null,null)},{...HOSTED,runs_per_hour:limit(30,0)}])assert.equal(budgetText(budget),'',JSON.stringify(budget));
});
test('panel: the budget line follows the status, is reread after a run, and hides without a budget',async()=>{
  let budget=HOSTED;const saved={id:'a',version:3,name:'n',updated_at:2,state:'completed',items:[]};
  const {panel,text}=panelFixture({operation:name=>name==='agent.status'?{...READY,budget}:undefined,chat:async()=>saved});
  assert.equal(panel.el('chat-budget').hidden,true);panel.setAuthenticated(true);await settle();
  assert.equal(text('chat-budget'),budgetText(HOSTED));assert.equal(panel.el('chat-budget').hidden,false);
  budget={...HOSTED,runs_per_hour:limit(30,0,1800000000)};panel.el('chat-message').value='Hi';await panel.send();
  assert.match(text('chat-budget'),/^The agent is paused until /);
  for(const status of [READY,{...READY,budget:{}},{...UNCONFIGURED,budget:HOSTED}]){panel.setStatus(status);assert.equal(text('chat-budget'),'');assert.equal(panel.el('chat-budget').hidden,true);}
  panel.setStatus({...READY,budget:HOSTED});assert.equal(panel.el('chat-budget').hidden,false);
  panel.setAuthenticated(false);assert.equal(text('chat-budget'),'');assert.equal(panel.el('chat-budget').hidden,true);
});
const OLD={id:'a',version:7,name:'Old',updated_at:1,state:'completed',items:[{role:'user',content:'Hi'}]},OTHER={...OLD,id:'b',name:'Other'};
async function deleteFixture(t,{confirm=()=>true,remove=()=>({deleted:true,id:'a'}),record=OLD,chat}={}){
  const before=globalThis.confirm;globalThis.confirm=confirm;t.after(()=>{globalThis.confirm=before;});
  let sessions=[record,OTHER];
  const fixture=panelFixture({chat,operation:(name,args)=>{
    if(name==='agent.session.delete'){const result=remove();sessions=[OTHER];return result;}
    return name==='agent.session.list'?sessions:name==='agent.session.get'?(args.id==='a'?record:OTHER):undefined;}});
  fixture.stored.set(CONVERSATION_KEY,'a');fixture.panel.setAccess({canMutate:true});fixture.panel.setAuthenticated(true);await settle();
  t.after(()=>fixture.panel.setAuthenticated(false)); // stops the watch timer
  return {...fixture,button:fixture.panel.el('chat-delete'),options:()=>fixture.panel.el('chat-session').children.map(option=>option.value)};
}
test('panel: delete sends the loaded version, then forgets the conversation and rereads the list',async t=>{
  const {panel,calls,stored,log,text,button,options}=await deleteFixture(t);
  assert.deepEqual(log(),['You: Hi']);assert.equal(button.disabled,false);assert.equal(button.attributes['data-operator'],'');
  calls.length=0;button.onclick();await settle();
  assert.deepEqual(calls,[['agent.session.delete',{id:'a',expected_version:7}],['agent.session.list',undefined]]);
  assert.equal(stored.has(CONVERSATION_KEY),false);assert.equal(panel.record,null);assert.doesNotMatch(log().join(),/Hi/);
  assert.deepEqual(options(),['','b']);assert.equal(text('chat-feedback'),'Conversation deleted.');assert.equal(button.disabled,true);
});
test('panel: a refused or declined delete keeps the conversation and its stored ID',async t=>{
  const {panel,calls,stored,log,text,button,options}=await deleteFixture(t,{remove:()=>{throw new ApiError({code:'unknown_operation',message:'Unsupported operation'});}});
  const kept=()=>{assert.equal(stored.get(CONVERSATION_KEY),'a');assert.equal(panel.record.id,'a');assert.deepEqual(log(),['You: Hi']);assert.deepEqual(options(),['','a','b']);assert.equal(button.disabled,false);};
  await panel.remove();assert.equal(text('chat-feedback'),'Unsupported operation');kept();
  calls.length=0;globalThis.confirm=()=>false;await panel.remove();assert.deepEqual(calls,[]);kept();
});
test('panel: delete is off without a conversation, while a run is live, and for a view-only session',async t=>{
  let finish;const {panel,calls,button}=await deleteFixture(t,{chat:()=>new Promise(resolve=>{finish=resolve;})});
  const refused=async()=>{assert.equal(button.disabled,true);calls.length=0;await panel.remove();assert.deepEqual(calls,[]);};
  panel.setAccess({canMutate:false});await refused();panel.setAccess({canMutate:true});assert.equal(button.disabled,false);
  panel.el('chat-message').value='Go';const sent=panel.send();await refused();
  finish({...OLD,version:9});await sent;assert.equal(button.disabled,false);
  panel.record={...OLD,state:'running'};panel.render();await refused(); // a run started elsewhere
  panel.record=null;panel.render();await refused();
});
