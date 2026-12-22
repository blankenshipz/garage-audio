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
