import test from 'node:test';
import assert from 'node:assert/strict';
import './dom.js';
import {agentConfigArgs,SetupPanel} from '../setup.js';
test('agent configuration passes only bounded configuration and the server-owned credential reference',()=>{
 const form=new Map([['provider','anthropic'],['model','  claude-opus-5-6  '],['max_turns','4'],['timeout_seconds','20'],['token','not transmitted'],['inference_enabled','true']]);
 assert.deepEqual(agentConfigArgs(form),{provider:'anthropic',model:'claude-opus-5-6',credential_ref:'application-agent',max_turns:4,timeout_seconds:20});
});
const settle=()=>new Promise(resolve=>setImmediate(resolve));
// Without the constructor, which needs a browser: the real methods on named nodes.
function setupPanel(){
 const nodes=new Map(),seen=[],calls=[],held=[],make=()=>Object.assign(document.createElement('div'),{dataset:{}}),create=document.createElement;
 const node=id=>{if(!nodes.has(id)){const el=make();el.elements=Object.fromEntries(['display_name','provider','model','max_turns','timeout_seconds'].map(name=>[name,{value:''}]));el.reset=()=>{for(const field of Object.values(el.elements))field.value='';};nodes.set(id,el);}return nodes.get(id);};
 document.createElement=tag=>Object.assign(create(tag),{dataset:{}});
 const replies={'setup.status':()=>({config:{display_name:'Private room'}}),'agent.config.get':()=>({provider:'anthropic',model:'private-model',max_turns:4,timeout_seconds:20})};
 const api={operation:op=>{calls.push(op);return new Promise((resolve,reject)=>held.push({op,resolve:()=>resolve(replies[op]()),reject}));}};
 const panel=Object.assign(Object.create(SetupPanel.prototype),{api,el:node,host:{querySelectorAll:()=>[]},authenticated:false,pending:false,onStatus:state=>seen.push(state),spotify:{setAuthenticated(){},acceptStatus:async()=>{}},enrollment:{setAuthenticated(){}}});
 const answer=async()=>{held.shift().resolve();await settle();};
 return {panel,node,seen,calls,held,answer,name:()=>node('setup-name-form').elements.display_name,model:()=>node('agent-config-form').elements.model.value,rows:()=>node('setup-readiness').children.length};
}
test('a setup read that ends after locking shows nothing',async()=>{
 for(const answered of [0,1]){
  const f=setupPanel();f.panel.setAuthenticated(true);await settle();for(let i=0;i<answered;i++)await f.answer();
  f.panel.setAuthenticated(false);const before=f.seen.length;await f.answer();
  assert.deepEqual(f.seen.slice(before),[]);assert.equal(f.rows(),0);assert.equal(f.name().value,'');assert.equal(f.model(),'');
  assert.match(f.node('setup-feedback').textContent,/^Unlock to read setup/);assert.equal(f.held.length,0);
 }
});
test('locking while the Spotify step is read locks the Spotify panel again and stops the read',async()=>{
 const f=setupPanel();let end,late=null;f.panel.spotify={setAuthenticated:value=>{if(!value)late=null;},acceptStatus:()=>new Promise(resolve=>end=()=>{late='private flow';resolve();})};
 f.panel.setAuthenticated(true);await settle();await f.answer();f.panel.setAuthenticated(false);end();await settle();
 assert.equal(late,null);assert.equal(f.name().value,'');assert.deepEqual(f.calls,['setup.status']);assert.equal(f.seen.at(-1),null);
});
test('unlocking again during an old read starts a new one, and the old one cannot end it',async()=>{
 const f=setupPanel();f.panel.setAuthenticated(true);await settle();f.panel.setAuthenticated(false);f.panel.setAuthenticated(true);await settle();
 assert.deepEqual(f.calls,['setup.status','setup.status']);
 f.held.shift().reject(new Error('old failure'));await settle();assert.equal(f.panel.pending,true);assert.doesNotMatch(f.node('setup-feedback').textContent,/old failure/);
 await f.answer();await f.answer();assert.equal(f.panel.pending,false);assert.equal(f.model(),'private-model');
});
test('a refresh asked for during a read runs once afterwards',async()=>{
 const f=setupPanel();f.panel.setAuthenticated(true);await settle();f.panel.refresh();f.panel.refresh();assert.equal(f.calls.length,1);
 for(let i=0;i<4;i++)await f.answer();assert.deepEqual(f.calls,['setup.status','agent.config.get','setup.status','agent.config.get']);assert.equal(f.panel.pending,false);
});
test('a read keeps a form that is being edited, and an agent failure keeps the setup status',async()=>{
 const f=setupPanel();f.panel.setAuthenticated(true);await settle();f.name().value='Half typed';f.panel.edited.add('setup-name-form');await f.answer();
 assert.equal(f.name().value,'Half typed');f.held.shift().reject(new Error('Agent configuration unreadable'));await settle();
 assert.equal(f.seen.at(-1).config.display_name,'Private room');assert.match(f.node('setup-feedback').textContent,/Agent configuration unreadable/);
 f.panel.refresh();await settle();f.held.shift().reject(new Error('down'));await settle();assert.equal(f.seen.at(-1),null);
 f.node('agent-config-form').elements.model.value='half-typed-model';f.panel.edited.add('agent-config-form');f.panel.refresh();await settle();await f.answer();await f.answer();
 assert.equal(f.model(),'half-typed-model');f.panel.setAuthenticated(false);assert.equal(f.model(),'');assert.equal(f.panel.edited.size,0);
});
