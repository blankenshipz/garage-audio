import test from 'node:test';
import assert from 'node:assert/strict';
import {audioSummary,SpeakersPanel} from '../speakers.js';
import {STEREO,SUB21,STANDBY} from './fixtures.js';
globalThis.document={createElement:tag=>({tag})};
function fixture({mode='docker',api={},onUnauthorized=async()=>{}}={}){
 const nodes=new Map(),panel=Object.create(SpeakersPanel.prototype);
 panel.el=id=>{if(!nodes.has(id))nodes.set(id,{textContent:'',replaceChildren(...rows){this.rows=rows;}});return nodes.get(id);};
 Object.assign(panel,{mode,api,onUnauthorized,authenticated:true,configuration:null,state:null,pending:false});
 const facts=()=>{const rows=nodes.get('listen-facts').rows||[];return Object.fromEntries(rows.flatMap((n,i)=>i%2?[]:[[n.textContent,rows[i+1].textContent]]));};
 return {panel,facts,text:id=>nodes.get(id)?.textContent,node:id=>nodes.get(id)};
}
test('FILE/off readback never claims physical sound or silence',()=>{
 assert.match(audioSummary({device_mode:'file',state:'off',device_open:false}),/FILE worker · no physical sound claim/);
 assert.match(audioSummary({device_mode:'file',state:'off',device_open:false}),/Physical silence is not inferred/);
 assert.match(audioSummary(null),/Stop and physical silence are not verified/);
});
test('Listen renders 2.0, 2.1 and standby from the reported configuration',()=>{
 const {panel,facts,text,node}=fixture();
 panel.state=STEREO.status;panel.setConfiguration(STEREO.config);
 assert.match(text('music-player-status'),/2\.0/);assert.equal(facts()['Right speaker'],'Output 4');assert.equal(facts().Subwoofer,undefined);
 assert.match(text('listen-next'),/Press Play in Spotify/);assert.equal(node('listen-caution').hidden,false);
 panel.state=SUB21.status;panel.setConfiguration(SUB21.config);
 assert.match(text('music-player-status'),/2\.1/);assert.equal(facts().Subwoofer,'Output 5');assert.match(facts()['Stops automatically in'],/^3:04:02/);
 panel.state=STANDBY.status;panel.setConfiguration(STANDBY.config);
 assert.match(text('music-player-status'),/Discovery-only/);assert.deepEqual(facts(),{});assert.equal(node('listen-caution').hidden,true);
 for(const id of ['speakers-stop','listen-stop'])assert.equal(node(id).disabled,false);
 assert.equal(node('speakers-legacy-details').hidden,true);
 panel.state=null;panel.render();assert.match(text('speakers-status'),/not answering/);
});
test('legacy native mode keeps its controls and claims no amplifier brand',()=>{
 const {panel,text,node}=fixture({mode:'legacy-native'});
 panel.state={state:'stopped',spotify_connect:{armed:true,receiver_verified:true},music:{spotify_connect_configured:true}};panel.render();
 assert.equal(node('speakers-legacy-details').hidden,false);assert.match(text('speakers-human-status'),/Your amplifier is the main volume control/);assert.match(text('speakers-status'),/stopped/);
});
test('Stop is repeated once after an expired session renews; other commands are not',async()=>{
 const calls=[];let expired=true;
 const api={operation:async op=>{calls.push(op);if(expired)throw Object.assign(new Error('Session required'),{status:401});return STEREO.status;}};
 const f=fixture({api,onUnauthorized:async()=>{expired=false;}});
 await f.panel.perform('stop');assert.deepEqual(calls,['audio.stop','audio.stop']);assert.match(f.text('speaker-stop-feedback'),/^Stop sent/);
 const g=fixture({api:{operation:async()=>{throw Object.assign(new Error('Session required'),{status:401});}}});
 await g.panel.perform('stop');assert.match(g.text('speaker-stop-feedback'),/Stop is not confirmed; pause Spotify/);
});
test('Stop works before the mode is known, and legacy mode survives a failed speaker session',async()=>{
 const paths=[],f=fixture({mode:null,api:{request:async path=>{paths.push(path);return {};},operation:async()=>STEREO.status}});
 await f.panel.perform('stop');assert.deepEqual(paths,['/api/speakers/stop']);
 const g=fixture({mode:null,api:{operation:async()=>({deployment_mode:'legacy-native'}),request:async()=>{throw Object.assign(new Error('Speaker operation rejected'),{status:409});}}});
 await g.panel.connect();assert.equal(g.panel.mode,'legacy-native');assert.equal(g.node('speakers-legacy-details').hidden,false);
});
const PLAYING=SUB21.status,OFF=STEREO.status,settle=()=>new Promise(resolve=>setImmediate(resolve));
const expired=()=>Object.assign(new Error('Session required'),{status:401});
// Every audio.status read waits until the test answers it.
function held(extra={}){
 const reads=[],hold=()=>new Promise((resolve,reject)=>reads.push({resolve,reject}));
 return {...fixture({api:{operation:op=>op==='audio.status'?hold():Promise.resolve(OFF)},...extra}),reads,hold};
}
test('a poll sent before Stop cannot undo what Stop reported',async()=>{
 for(const answer of [read=>read.resolve(PLAYING),read=>read.reject(new Error('late failure'))]){
  const {panel,reads,text}=held(),poll=panel.refresh();await panel.perform('stop');assert.equal(panel.state,OFF);
  const shown=text('speakers-status');
  answer(reads[0]);await poll;assert.equal(panel.state,OFF);assert.equal(text('speakers-status'),shown);
  panel.tick();assert.equal(reads.length,2);
 }
 // Legacy Stop reports no state: the open poll is ignored and one new read follows it.
 const reads=[],{panel}=fixture({mode:'legacy-native',api:{request:path=>path.endsWith('/status')?new Promise(resolve=>reads.push(resolve)):Promise.resolve({})}});
 const poll=panel.refresh(),stop=panel.perform('stop');await settle();assert.equal(reads.length,1);
 reads[0]({state:'listening'});await poll;await settle();assert.equal(panel.state,null);assert.equal(reads.length,2);
 reads[1]({state:'stopped'});await stop;assert.equal(panel.state.state,'stopped');
});
test('an answer that arrives after locking changes nothing and renews no session',async()=>{
 const starts=[['audio.status',panel=>panel.refresh()],['setup.status',panel=>panel.connect()],['audio.stop',panel=>panel.perform('stop')]];
 for(const [held,start] of starts)for(const answer of [read=>read.reject(expired()),read=>read.reject(new Error('late failure')),read=>read.resolve(PLAYING)]){
  let renewed=0,read;const calls=[];
  const {panel,text}=fixture({onUnauthorized:async()=>{renewed++;},api:{operation:op=>{calls.push(op);return new Promise((resolve,reject)=>{read={resolve,reject};});}}});
  const running=start(panel);panel.setAuthenticated(false);answer(read);await running;
  assert.equal(renewed,0);assert.deepEqual(calls,[held]);assert.equal(panel.state,null);assert.equal(panel.mode,null);
  assert.equal(text('speakers-status'),'Locked');assert.equal(text('speaker-stop-feedback'),'Unlock to use Stop.');
 }
 // Another request's renewal locks the page briefly: Stop is still repeated once, without a renewal of its own.
 let renewed=0,refuse;const paths=[],api={operation:()=>new Promise((resolve,reject)=>{paths.push('stop');if(paths.length===1)refuse=reject;else resolve(OFF);})};
 const {panel,text}=fixture({api,onUnauthorized:async()=>{renewed++;}});panel.connect=async()=>{};
 const stop=panel.perform('stop');panel.setAuthenticated(false);refuse(expired());await stop;assert.equal(paths.length,1);
 panel.setAuthenticated(true);await settle();assert.equal(paths.length,2);assert.equal(renewed,0);assert.match(text('speaker-stop-feedback'),/^Stop sent/);
});
test('a read that hangs stops being shown as current and is not joined by a second one',async()=>{
 for(const mode of ['docker','legacy-native']){
  const {panel,reads,hold,text}=held({mode});panel.api.request=hold;panel.state=PLAYING;panel.render();
  const poll=panel.refresh(),start=panel.pollStarted;
  panel.tick(start+9999);assert.equal(panel.state,PLAYING);assert.doesNotMatch(text('speakers-status'),/not answering/);
  panel.tick(start+10000);assert.equal(panel.state,null);assert.match(text('speakers-status'),/not answering/);
  panel.tick(start+60000);assert.match(text('speakers-status'),/not answering/);assert.equal(reads.length,1);
  reads[0].resolve(PLAYING);await poll;assert.equal(panel.state,PLAYING);assert.doesNotMatch(text('speakers-status'),/not answering/);
  panel.tick();assert.equal(reads.length,2);
 }
 // Stop beside a hanging read: its result shows, ages like any other, and opens no second read.
 const {panel,reads}=held();panel.refresh();await panel.perform('stop');const stopped=panel.pollStarted;
 panel.tick(stopped+9999);assert.equal(panel.state,OFF);panel.tick(stopped+10000);assert.equal(panel.state,null);assert.equal(reads.length,1);
});
test('Stop does not reopen the manual controls while a setup request is running',async()=>{
 let release;const paths=[],api={request:path=>{paths.push(path);return path==='/api/speakers/setup'?new Promise(resolve=>{release=resolve;}):Promise.resolve({state:'stopped'});}};
 const {panel,node}=fixture({mode:'legacy-native',api});panel.csrf='synthetic';
 const setup=panel.perform('setup');await settle();await panel.perform('stop');
 assert.ok(paths.includes('/api/speakers/stop'));assert.equal(node('speakers-stop').disabled,false);
 assert.equal(node('speakers-setup').disabled,true);await panel.perform('setup');assert.equal(paths.filter(path=>path.endsWith('/setup')).length,1);
 release({});await setup;assert.equal(node('speakers-setup').disabled,false);
});
