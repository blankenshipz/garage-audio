import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ApiError} from '../api.js';

// Minimal DOM: just what the panel uses.
class El {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.textContent='';this.hidden=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(name,value){this.attributes[name]=value;}
  all(){return [this,...this.children.flatMap(child=>child.all())];}
  shown(){return this.hidden?[]:[this,...this.children.flatMap(child=>child.shown())];}
  text(){return this.shown().map(el=>el.textContent).filter(Boolean).join('\n');}
}
globalThis.document={createElement:tag=>new El(tag)};
const {NowPlayingPanel,nowPlaying,setupHint,signalRow,REFRESH_MS}=await import('../now-playing.js');
const read=name=>readFileSync(new URL('../'+name,import.meta.url),'utf8');

const MEDIA={title:'Song',name:'Other name',artists:['One','Two'],artist:'Ignored',album:'Record'};
const PLAYER={player_id:'garage',available:true,state:'playing',volume_level:20,volume_muted:false,active_source:'sp',sources:[{id:'sp',name:'Spotify'}],current_media:MEDIA};
const WORKER={state:'playing',reason:'fresh_trusted_receiver_delta',deadline_remaining:3725.5};
const reply=({player={},worker={},error=null,workerError=null}={})=>{
  const audio=worker&&{...WORKER,...worker};
  return {music_assistant:{configured:error?.code!=='ma_not_configured',player:player&&!error?{...PLAYER,...player}:null,error},
    worker:audio,worker_error:workerError,play_cap:{limit_seconds:14400,extendable:false,remaining_seconds:audio?.deadline_remaining??null}};
};
const NOT_CONFIGURED={code:'ma_not_configured',message:'Not configured',requirements:['Set GARAGE_MA_PLAYER_ID']};
const settle=()=>new Promise(resolve=>setImmediate(resolve));
async function panel(answer,{canMutate=true}={}){
  const calls=[],seen={unauthorized:0},host=new El('section'),server={answer};
  const api={operation:async(...args)=>{calls.push(args);return server.answer();}};
  const view=new NowPlayingPanel(api,{host,onUnauthorized:async()=>{seen.unauthorized++;}});
  view.setAccess({authenticated:true,canMutate});await view.refresh();
  return {view,host,calls,seen,server};
}

test('playing: track, byline, volume, source and time left',()=>{
  assert.deepEqual(nowPlaying(reply()),{configured:true,available:true,title:'Song',byline:'One, Two · Record',state:'Playing',volume:20,muted:false,source:'Spotify',capRemaining:3725.5,problem:null});
  const plain=nowPlaying(reply({player:{current_media:{name:'Station',artist:'Host'},active_source:'x'}}));
  assert.deepEqual([plain.title,plain.byline,plain.source],['Station','Host','x']);
});
test('paused and idle',()=>{
  assert.equal(nowPlaying(reply({player:{state:'paused'},worker:{state:'paused'}})).state,'Paused');
  const idle=nowPlaying(reply({player:{state:'idle',current_media:null},worker:{state:'off',deadline_remaining:0}}));
  assert.deepEqual([idle.state,idle.title,idle.byline,idle.capRemaining],['Nothing is playing',null,'',null]);
});
test('Music Assistant playing while the worker is off is called silent, with the reason',()=>{
  const state=reason=>nowPlaying(reply({worker:{state:'off',reason}})).state;
  assert.match(state('receiver_paused'),/^Playing in Music Assistant, but the speakers are silent\. Paused\? Press Play/);
  assert.equal(state('some_new_reason'),'Playing in Music Assistant, but the speakers are silent. some new reason');
  assert.equal(state(undefined),'Playing in Music Assistant, but the speakers are silent');
});
test('sound is claimed only when the worker reports playing',()=>{
  for(const player of ['playing','paused','idle',undefined])for(const worker of ['off','paused','measuring',undefined,null]){
    const {state}=nowPlaying(reply({player:{state:player},worker:worker===null?null:{state:worker}}));
    assert.doesNotMatch(state,/^Playing(?! in Music Assistant(, but|; the speaker state is not confirmed))/,`${player}/${worker}: ${state}`);
  }
  assert.equal(nowPlaying(reply({player:{state:'paused'}})).state,'Playing on the speakers; Music Assistant reports paused');
  for(const empty of [null,undefined,{}])assert.equal(nowPlaying(empty).state,'Playback state not reported');
});
test('a worker error leaves the speaker state unconfirmed',()=>{
  const view=nowPlaying(reply({worker:null,workerError:{code:'audio_unavailable',message:'The audio worker is unavailable'}}));
  assert.equal(view.state,'Playing in Music Assistant; the speaker state is not confirmed');assert.equal(view.problem.text,'The audio worker is unavailable');
});
test('setup hints: unconfigured, missing player and any other error',()=>{
  for(const code of ['ma_not_configured','ma_credential_required'])
    assert.deepEqual(setupHint({...NOT_CONFIGURED,code}),{text:'Connect Music Assistant in Setup',detail:NOT_CONFIGURED.requirements,link:{href:'#setup',label:'Open Setup'}});
  const missing=setupHint({code:'ma_player_not_found',message:'x',requirements:[]});assert.match(missing.text,/GARAGE_MA_PLAYER_ID/);assert.equal(missing.link,null);
  assert.equal(setupHint({code:'ma_unreachable',message:'No answer'}).text,'No answer');assert.equal(setupHint(null),null);
  const view=nowPlaying(reply({error:NOT_CONFIGURED,worker:{state:'off'}}));assert.equal(view.configured,false);assert.equal(view.available,false);assert.equal(view.state,'The speakers are not playing');
});
test('signalRow needs a reported signal object',()=>{
  for(const worker of [null,{},{signal:null},{signal:'x'},{signal:[]}])assert.equal(signalRow(worker),null);
  assert.deepEqual(signalRow({signal:{clipped_samples:0,peak_dbfs:[-12.34,-6.5]}}),['Output level','peak −6.5 dBFS']);
  assert.deepEqual(signalRow({signal:{clipped_samples:2,peak_dbfs:[]}}),['Output level','peak not reported · 2 clipped samples']);
});
test('the card shows the state in a live region and the facts below it',async()=>{
  const {view,host,calls}=await panel(()=>reply({worker:{signal:{clipped_samples:0,peak_dbfs:[-9]}}}));
  assert.deepEqual(calls,[['playback_status']]);assert.deepEqual([view.status.attributes.role,view.status.attributes['aria-live']],['status','polite']);
  assert.equal(host.text(),'Now playing\nSong\nOne, Two · Record\nPlaying\nSource volume (Music Assistant)\n20%\nPlaying from\nSpotify\nStops automatically in\n1:02:05\nOutput level\npeak −9.0 dBFS');
});
test('the unconfigured card links to Setup and keeps the link between reads',async()=>{
  const {view,host}=await panel(()=>reply({error:NOT_CONFIGURED,worker:{state:'off'}})),link=()=>host.shown().find(el=>el.tag==='a');
  assert.match(host.text(),/Connect Music Assistant in Setup\nSet GARAGE_MA_PLAYER_ID/);assert.equal(link().href,'#setup');
  const first=link();await view.refresh();assert.equal(link(),first);
});
test('a hostile title is shown as text; no image is created',async()=>{
  const title='<img src=x onerror=alert(1)>',{view,host}=await panel(()=>reply({player:{current_media:{title,image_url:'http://192.168.1.10/x.png'}}}));
  assert.equal(view.title.textContent,title);assert.ok(!host.all().some(el=>el.tag==='img'));
  assert.doesNotMatch(read('now-playing.js'),/innerHTML|insertAdjacentHTML|localStorage|sessionStorage|image_url/);
});
test('a failed read replaces the old state',async()=>{
  const {view,host,server,seen}=await panel(()=>reply());server.answer=()=>{throw new ApiError({message:'No connection'});};await view.refresh();
  assert.equal(host.text(),'Now playing\nPlayback state not reported\nNo connection');assert.equal(seen.unauthorized,0);
});
test('a stale reply is ignored',async()=>{
  const {view,server}=await panel(()=>reply()),waiting=[];server.answer=()=>new Promise(resolve=>waiting.push(resolve));
  const old=view.refresh(),recent=view.refresh();
  waiting[1](reply({player:{current_media:{title:'New'}}}));await recent;waiting[0](reply({player:{current_media:{title:'Old'}}}));await old;
  assert.equal(view.title.textContent,'New');
});
test('lock clears everything and drops a reply still on its way',async()=>{
  const {view,host,server}=await panel(()=>reply({error:NOT_CONFIGURED}));server.answer=()=>reply();await view.refresh();
  let answer;server.answer=()=>new Promise(resolve=>{answer=resolve;});
  const late=view.refresh();view.lock();const empty=()=>{assert.equal(host.text(),'');assert.deepEqual(host.all().map(el=>el.textContent).filter(Boolean),['Now playing']);assert.equal(view.result,null);};
  empty();answer(reply());await late;empty();
});
test('an expired session is reported once, and the card is cleared',async()=>{
  const {view,host,server,seen}=await panel(()=>reply());server.answer=()=>{throw new ApiError({code:'unauthorized',message:'x'},401);};
  await Promise.all([view.refresh(),view.refresh()]);assert.equal(seen.unauthorized,1);assert.equal(host.text(),'');
});
test('polling reads at most once per 5 s, only while shown, and never twice at once',async()=>{
  const {view,calls,server}=await panel(()=>reply()),start=view.last;calls.length=0;
  view.poll(true,start+REFRESH_MS-1);view.poll(false,start+REFRESH_MS);assert.equal(calls.length,0);
  let answer;server.answer=()=>new Promise(resolve=>{answer=resolve;});
  view.poll(true,start+REFRESH_MS);view.poll(true,start+3*REFRESH_MS);assert.equal(calls.length,1);
  answer(reply());await settle();view.lock();view.setAccess({authenticated:true,canMutate:true});
  view.poll(true,start+REFRESH_MS+1);assert.equal(calls.length,1);  // a new session does not reset the limit
});
test('a viewer sees no card and sends nothing',async()=>{
  const {view,host,calls}=await panel(()=>reply(),{canMutate:false});view.poll(true,1e12);
  assert.equal(host.text(),'');assert.deepEqual(calls,[]);
});
test('page wiring: an operator section inside Listen, a viewer note and a gated refresh',()=>{
  const html=read('index.html'),app=read('app.js'),listen=html.slice(html.indexOf('<section id="listen"'),html.indexOf('<section id="login-panel"'));
  assert.match(listen,/<section id="now-playing"[^>]* data-operator/);assert.match(html,/id="player-card"[^>]* data-legacy/);
  assert.match(app,/function lock\(\)\{nowPlayingPanel\?\.lock\(\);/);assert.match(app,/journey\?\.current==='listen'&&document\.visibilityState==='visible'/);
  assert.match(app,/viewerNote\('The current track is shown after unlocking\. '\+VIEWER_NOTE\)/);
});
