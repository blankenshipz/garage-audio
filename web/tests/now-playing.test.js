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
const listeners=[];  // [type, listener] on the document
const fire=(type,event)=>listeners.filter(([name])=>name===type).forEach(([,listener])=>listener(event));
globalThis.document={createElement:tag=>new El(tag),addEventListener:(type,listener)=>listeners.push([type,listener])};
const {NowPlayingPanel,nowPlaying,setupHint,signalRow,volumeRequest,upNext,transportText,REFRESH_MS,VOLUME_DELAY_MS}=await import('../now-playing.js');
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
  const api={operation:async(...args)=>{calls.push(args);const [name,values]=args;return name==='playback_status'?server.answer():server[name]?server[name](values):name==='playback_queue_get'?{queue:{},items:[]}:{submitted:true};}};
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
  assert.deepEqual(calls,[['playback_status'],['playback_queue_get',{limit:5}]]);assert.deepEqual([view.status.attributes.role,view.status.attributes['aria-live']],['status','polite']);
  assert.match(host.text(),/^Now playing\nSong\nOne, Two · Record\nPlaying\nPrevious\nPlay\nPause\nNext\n/);assert.match(host.text(),/Source volume \(Music Assistant\)\n−\n\+\n20\nMute\n/);
  assert.match(host.text(),/\nSource\nSpotify\nStops automatically in\n1:02:05\nOutput level\npeak −9\.0 dBFS$/);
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
  assert.match(host.text(),/^Now playing\nPlayback state not reported\nNo connection\n/);assert.doesNotMatch(host.text(),/Song|20/);assert.equal(view.play.disabled,true);assert.equal(seen.unauthorized,0);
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
  answer(reply());await settle();
});
test('unlocking reads at once, but a session that keeps expiring does not loop',async()=>{
  const {view,calls,server}=await panel(()=>reply()),unlock=()=>view.setAccess({authenticated:true,canMutate:true}),reads=()=>calls.filter(([name])=>name==='playback_status').length;
  calls.length=0;view.lock();unlock();await view.poll(true);assert.equal(reads(),1);
  server.answer=()=>{throw new ApiError({code:'unauthorized',message:'x'},401);};await view.refresh();assert.equal(reads(),2);
  unlock();await view.poll(true);assert.equal(reads(),2);
  server.answer=()=>reply();await view.poll(true,view.last+REFRESH_MS);assert.equal(reads(),3);
  view.lock();unlock();await view.poll(true);assert.equal(reads(),4);
});
test('the source row does not claim sound while the speakers are silent',async()=>{
  const {host}=await panel(()=>reply({worker:{state:'off',reason:'receiver_paused'}}));
  assert.match(host.text(),/speakers are silent/);assert.match(host.text(),/\nSource\nSpotify/);assert.doesNotMatch(host.text(),/Playing from/);
});
test('a viewer sees no card and sends nothing',async()=>{
  const {view,host,calls}=await panel(()=>reply(),{canMutate:false});view.poll(true,1e12);
  for(const press of [view.previous,view.play,view.pause,view.next,view.mute,view.lower,view.raise])press.onclick();
  view.range.value='10';view.range.oninput();view.range.onchange();await settle();
  assert.equal(host.text(),'');assert.deepEqual(calls,[]);assert.equal(view.timer,null);
  assert.ok(!host.all().some(el=>['button','input'].includes(el.tag)),'no control is in the page');
});
test('page wiring: an operator section inside Listen, a viewer note and a gated refresh',()=>{
  const html=read('index.html'),app=read('app.js'),listen=html.slice(html.indexOf('<section id="listen"'),html.indexOf('<section id="login-panel"'));
  assert.match(listen,/<section id="now-playing"[^>]* data-operator/);assert.match(html,/id="player-card"[^>]* data-legacy/);
  assert.match(app,/function lock\(\)\{nowPlayingPanel\?\.lock\(\);/);assert.match(app,/journey\?\.current==='listen'&&document\.visibilityState==='visible'/);
  assert.match(app,/viewerNote\('The current track and its controls are shown after unlocking\. '\+VIEWER_NOTE\)/);
});

// ---- Controls ----
const READS=['playback_status','playback_queue_get'],sent=calls=>calls.filter(([name])=>!READS.includes(name));
// A panel whose fake server keeps a volume, as Music Assistant does.
async function mixer(t,start=40,{read=level=>level}={}){
  t.mock.timers.enable({apis:['setTimeout']});
  const player={volume_level:start,volume_muted:false},made=await panel(()=>reply({player}));
  const readback=()=>({level:player.volume_level,muted:player.volume_muted,range:[0,100]});
  made.server.audio_volume_set=({level})=>{player.volume_level=read(level);return {requested:level,readback:readback()};};
  made.server.audio_mute_set=({muted})=>{player.volume_muted=muted;return {requested:muted,readback:readback()};};
  const wait=async()=>{t.mock.timers.tick(VOLUME_DELAY_MS);await settle();},slide=level=>{made.view.range.value=String(level);made.view.range.oninput();};
  made.calls.length=0;return {...made,player,wait,slide};
}
test('each transport button sends exactly one operation without arguments, then rereads',async()=>{
  for(const [key,operation] of [['previous','playback_previous'],['play','playback_play'],['pause','playback_pause'],['next','playback_next']]){
    const {view,calls,server}=await panel(()=>reply());calls.length=0;
    server[operation]=()=>({submitted:true,play_cap:{remaining_seconds:3600}});
    view[key].onclick();await settle();
    assert.deepEqual(calls,[[operation],['playback_status'],['playback_queue_get',{limit:5}]]);
    assert.match(view.feedback.textContent,/ sent\. Time left before output stops by itself: 1:00:00\.$/);
  }
});
test('a rapid double click sends one call, and transport is disabled while it runs',async()=>{
  const {view,calls,server}=await panel(()=>reply());calls.length=0;let answer;server.playback_next=()=>new Promise(resolve=>{answer=resolve;});
  view.next.onclick();view.next.onclick();view.play.onclick();assert.deepEqual(calls,[['playback_next']]);
  for(const el of [view.previous,view.play,view.pause,view.next,view.mute])assert.equal(el.disabled,true);
  view.poll(true,1e12);assert.equal(calls.length,1);
  answer({submitted:true});await settle();assert.equal(view.next.disabled,false);assert.equal(sent(calls).length,1);
});
test('controls are disabled before the first read and while there is a problem',async()=>{
  const {view,calls}=await panel(()=>reply({error:NOT_CONFIGURED}));calls.length=0;
  for(const el of [view.previous,view.play,view.pause,view.next,view.mute,view.range,view.lower,view.raise])assert.equal(el.disabled,true);
  view.play.onclick();view.raise.onclick();await settle();assert.deepEqual(calls,[]);
  view.lock();view.setAccess({authenticated:true,canMutate:true});assert.equal(view.play.disabled,true);
});
test('a transport reply never claims sound, and 0 is not a time left',()=>{
  assert.equal(transportText('Play',{play_cap:{remaining_seconds:0}}),'Play sent.');assert.equal(transportText('Play',null),'Play sent.');
  assert.doesNotMatch(transportText('Play',{play_cap:{remaining_seconds:60}}),/playing/i);
});
test('Pause without Music Assistant shows what the speaker output reported',async()=>{
  const {view,server}=await panel(()=>reply());
  server.playback_pause=()=>{server.answer=()=>reply({error:{code:'ma_unreachable',message:'No answer'},worker:{state:'off'}});
    return {submitted:true,command:'pause',fallback:'device_worker',worker:{state:'off'},music_assistant_error:{code:'ma_unreachable',message:'Music Assistant is unreachable',requirements:['Start it','Second']}};};
  view.pause.onclick();await settle();
  assert.equal(view.feedback.textContent,'Music Assistant did not take Pause, so it went directly to the speaker output. Speaker output: off. Music Assistant is unreachable Start it');
  assert.equal(view.play.disabled,true);
});
test('a refusal shows the message and the first requirement, and survives polling',async()=>{
  const {view,server}=await panel(()=>reply());server.playback_play=()=>{throw new ApiError({code:'x',message:'<b>Refused</b>.',requirements:['Do this','Not this']},400);};
  view.play.onclick();await settle();const text='<b>Refused</b>. Do this';assert.equal(view.feedback.textContent,text);assert.equal(view.play.disabled,false);
  await view.poll(true,1e12);assert.equal(view.feedback.textContent,text);
  server.playback_play=()=>({submitted:true});view.play.onclick();await settle();assert.equal(view.feedback.textContent,'Play sent.');
  await view.poll(true,2e12);assert.equal(view.feedback.textContent,'');
});
test('an expired session during a command is reported once and the command is not repeated',async()=>{
  const {view,host,calls,server,seen}=await panel(()=>reply());calls.length=0;server.playback_play=()=>{throw new ApiError({code:'unauthorized',message:'x'},401);};
  view.play.onclick();await settle();assert.deepEqual(calls,[['playback_play']]);assert.equal(seen.unauthorized,1);assert.equal(host.text(),'');
});
test('a read that began before a command cannot bring the old state back',async()=>{
  const {view,server}=await panel(()=>reply()),waiting=[];server.answer=()=>new Promise(resolve=>waiting.push(resolve));
  const old=view.refresh();view.pause.onclick();await settle();
  waiting[1](reply({player:{state:'paused'},worker:{state:'paused'}}));await settle();waiting[0](reply());await old;assert.equal(view.status.textContent,'Paused');
});
test('volumeRequest limits only raises',()=>{
  assert.deepEqual(volumeRequest(40,90),{level:45,limited:true});assert.deepEqual(volumeRequest(40,10),{level:10,limited:false});
  assert.deepEqual(volumeRequest(40,45),{level:45,limited:false});assert.deepEqual(volumeRequest(40,40),{level:40,limited:false});assert.deepEqual(volumeRequest(98,100),{level:100,limited:false});
});
test('the slider is debounced; a raise is limited and says so',async t=>{
  const {view,calls,wait,slide}=await mixer(t);for(const level of [50,70,90])slide(level);view.range.onchange();
  assert.deepEqual(calls,[]);assert.equal(view.level.textContent,'40');await wait();
  assert.deepEqual(sent(calls),[['audio_volume_set',{level:45}]]);assert.equal(view.level.textContent,'45');assert.equal(view.range.value,'45');
  assert.equal(view.feedback.textContent,'Raised to 45. Press again to go higher.');
  slide(10);view.range.onchange();await wait();assert.deepEqual(sent(calls)[1],['audio_volume_set',{level:10}]);assert.equal(view.feedback.textContent,'The source volume is 10.');
});
test('one long drag raises by at most 5 in total; the next one may go on',async t=>{
  const {view,calls,wait,slide}=await mixer(t);
  slide(60);await wait();slide(80);await wait();slide(90);view.range.onchange();await wait();assert.deepEqual(sent(calls),[['audio_volume_set',{level:45}]]);
  slide(90);view.range.onchange();await wait();assert.deepEqual(sent(calls)[1],['audio_volume_set',{level:50}]);
});
test('pointerup, pointercancel and blur end a drag that fires no change',async t=>{
  const {view,calls,player,wait,slide}=await mixer(t);
  const ends={pointerup:()=>fire('pointerup',{pointerId:7}),pointercancel:()=>fire('pointercancel',{pointerId:7}),blur:()=>view.range.onblur()};
  for(const [name,end] of Object.entries(ends)){
    player.volume_level=40;await view.refresh();calls.length=0;
    view.range.onpointerdown({pointerId:7});slide(60);await wait();assert.equal(view.level.textContent,'45',name);
    fire('pointerup',{pointerId:8});await wait();assert.equal(view.dragging,true,'another finger does not end it');
    end();await wait();assert.deepEqual([view.dragging,view.base,view.range.value],[false,null,'45'],name);
    player.volume_level=60;await view.refresh();view.raise.onclick();await wait();
    assert.deepEqual(sent(calls),[['audio_volume_set',{level:45}],['audio_volume_set',{level:62}]],name);
  }
});
test('an input right after the release still belongs to the same drag',async t=>{
  const {view,calls,wait,slide}=await mixer(t);view.range.onpointerdown({pointerId:1});slide(60);await wait();
  fire('pointerup',{pointerId:1});slide(90);await wait();await wait();
  assert.deepEqual(sent(calls),[['audio_volume_set',{level:45}]]);assert.equal(view.base,null);
});
test('plus forgets the start of a drag that never ended',async t=>{
  const {view,calls,player,wait,slide}=await mixer(t);slide(60);await wait();player.volume_level=60;await view.refresh();
  view.raise.onclick();await wait();assert.deepEqual(sent(calls)[1],['audio_volume_set',{level:62}]);
});
test('a raise beyond a used-up limit sends nothing and says so',async t=>{
  const {view,calls,player,wait,slide}=await mixer(t);slide(60);await wait();view.message='';slide(90);view.range.onchange();await wait();
  assert.equal(sent(calls).length,1);assert.equal(view.feedback.textContent,'The source volume is 45. Press again to go higher.');assert.equal(view.range.value,'45');
  slide(60);await wait();player.volume_level=70;await view.refresh();slide(90);await wait();  // raised elsewhere during the drag
  assert.equal(sent(calls).length,2);assert.equal(view.feedback.textContent,'The source volume is 70. Press again to go higher.');
});
test('at 0 and 100 the buttons keep the focus but do nothing; the slider speaks the readback',async t=>{
  const {view,calls,player,wait,slide}=await mixer(t,100);
  assert.deepEqual([view.raise.disabled,view.raise.attributes['aria-disabled'],view.lower.attributes['aria-disabled']],[false,'true','false']);
  view.raise.onclick();await wait();assert.deepEqual(calls,[]);
  player.volume_level=0;await view.refresh();calls.length=0;assert.deepEqual([view.lower.disabled,view.lower.attributes['aria-disabled']],[false,'true']);
  view.lower.onclick();await wait();assert.deepEqual(calls,[]);
  slide(50);assert.equal(view.range.attributes['aria-valuetext'],'0');view.range.onchange();await wait();assert.equal(view.range.attributes['aria-valuetext'],'5');
});
test('minus and plus move by 2, and quick presses become one call',async t=>{
  const {view,calls,wait}=await mixer(t);view.raise.onclick();view.raise.onclick();await wait();view.lower.onclick();await wait();
  assert.deepEqual(sent(calls),[['audio_volume_set',{level:44}],['audio_volume_set',{level:42}]]);
});
test('a change made while another is being sent is kept',async t=>{
  const {view,calls,server,wait}=await mixer(t),set=server.audio_volume_set;let release;
  server.audio_volume_set=args=>new Promise(resolve=>{release=()=>resolve(set(args));});
  view.raise.onclick();await wait();view.raise.onclick();await wait();assert.equal(sent(calls).length,1);
  release();await settle();await wait();assert.deepEqual(sent(calls)[1],['audio_volume_set',{level:44}]);
});
test('the readback is shown, also when it differs from the request or is missing',async t=>{
  const {view,server,wait,slide}=await mixer(t,40,{read:()=>33});slide(20);view.range.onchange();await wait();
  assert.equal(view.level.textContent,'33');assert.equal(view.feedback.textContent,'The source volume is 33.');
  let release;server.audio_volume_set=()=>({requested:1,readback:null});server.answer=()=>new Promise(resolve=>{release=resolve;});
  view.lower.onclick();await wait();assert.equal(view.level.textContent,'Not reported');assert.match(view.feedback.textContent,/could not be read back/);release(reply());await settle();
});
test('an old reading is read again before a raise',async t=>{
  const {view,calls,player,wait,slide}=await mixer(t);player.volume_level=10;view.readAt=Date.now()-REFRESH_MS-1;
  slide(45);view.range.onchange();await wait();assert.deepEqual(sent(calls),[]);await wait();assert.deepEqual(sent(calls),[['audio_volume_set',{level:15}]]);
});
test('a recent reading is not read again, and a slow queue does not hold up a raise',async t=>{
  const {view,calls,server,wait}=await mixer(t);view.readAt=Date.now()-REFRESH_MS/2;view.raise.onclick();await wait();assert.equal(calls[0][0],'audio_volume_set');
  server.playback_queue_get=()=>new Promise(()=>{});calls.length=0;view.readAt=0;view.raise.onclick();await wait();await wait();
  assert.deepEqual(calls.slice(0,2),[['playback_status'],['audio_volume_set',{level:44}]]);
});
test('out_of_range shows the text of the server and sends nothing else',async t=>{
  const {view,calls,server,wait,slide}=await mixer(t);server.audio_volume_set=()=>{throw new ApiError({code:'out_of_range',message:'level must be 0 to 30',requirements:['Use a value in range']},400);};
  slide(35);view.range.onchange();await wait();await wait();assert.deepEqual(sent(calls),[['audio_volume_set',{level:35}]]);
  assert.equal(view.feedback.textContent,'level must be 0 to 30 Use a value in range');assert.equal(view.level.textContent,'40');
});
test('locking drops a volume change that was not sent',async t=>{
  const {view,calls,wait}=await mixer(t);view.lower.onclick();view.lock();await wait();assert.deepEqual(calls,[]);
});
test('mute toggles and shows the readback',async t=>{
  const {view,calls,server}=await mixer(t);view.mute.onclick();await settle();
  assert.equal(view.level.textContent,'40 · muted');assert.equal(view.mute.textContent,'Unmute');assert.equal(view.feedback.textContent,'The source is muted.');
  view.mute.onclick();await settle();assert.deepEqual(sent(calls),[['audio_mute_set',{muted:true}],['audio_mute_set',{muted:false}]]);
  server.audio_mute_set=()=>({requested:true,readback:{level:40,muted:false}});view.mute.onclick();await settle();assert.equal(view.feedback.textContent,'The source is not muted.');
});
const item=name=>({name,media:{name,artists:['Band']}});
test('up next lists upcoming items as text and hides on error or when empty',async()=>{
  const {view,host,server}=await panel(()=>reply()),hostile='<img src=x onerror=alert(1)>';assert.equal(view.queue.hidden,true);
  server.playback_queue_get=()=>({queue:{current_index:0,items:3},items:[item('Now'),item(hostile),{name:'Radio',media:null}]});await view.refresh();
  assert.deepEqual(view.queueList.children.map(el=>[el.tag,el.textContent]),[['li',hostile+' · Band'],['li','Radio']]);assert.equal(view.queue.hidden,false);assert.ok(!host.all().some(el=>el.tag==='img'));
  server.playback_queue_get=()=>{throw new ApiError({message:'Queue failed'});};await view.refresh();
  assert.equal(view.queue.hidden,true);assert.equal(view.play.disabled,false);assert.doesNotMatch(host.text(),/Queue failed/);
});
test('played items are never listed as up next',async()=>{
  const all=Array.from({length:12},(_,i)=>item('T'+i)),{view,calls,server}=await panel(()=>reply());calls.length=0;
  server.playback_queue_get=({limit,offset=0})=>({queue:{current_index:7,items:12},items:all.slice(offset,offset+limit)});await view.refresh();
  assert.deepEqual(calls.slice(1),[['playback_queue_get',{limit:5}],['playback_queue_get',{limit:5,offset:8}]]);
  assert.deepEqual(view.queueList.children.map(el=>el.textContent),['T8 · Band','T9 · Band','T10 · Band','T11 · Band']);
  assert.deepEqual(upNext({queue:{current_index:4,items:5},items:all.slice(0,5)}),[]);assert.deepEqual(upNext(null),[]);
});
test('Stop is not part of the card; a press only makes the next poll read at once',async()=>{
  const {view,calls}=await panel(()=>reply());calls.length=0;view.poll(true,view.last+1);assert.equal(calls.length,0);view.due();view.poll(true,1);await settle();assert.equal(calls[0][0],'playback_status');
  assert.doesNotMatch(read('now-playing.js'),/playback_stop|audio\.stop|speakers-stop|listen-stop/);
  assert.match(read('app.js'),/closest\?\.\('#speakers-stop,#listen-stop'\)\)setTimeout\(\(\)=>\{nowPlayingPanel\.due\(\);pollNowPlaying\(\);\}/);
});
