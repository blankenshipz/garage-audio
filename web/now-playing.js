// The "now playing" card on the Listen page: playback_status, transport, source volume and queue.
// Music Assistant names the track; only the audio worker says whether the speakers play. Titles are
// untrusted text. Stop is not here: it must work without this card and without Music Assistant.
import {REASON_HINTS,formatDuration} from './listen.js';
const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const words=value=>typeof value==='string'&&value.trim()?value:null;
export const REFRESH_MS=5000;
export const VOLUME_DELAY_MS=300;
const RAISE_LIMIT=5,STEP=2,QUEUE_LIMIT=5,VOLUME_LABEL='Source volume (Music Assistant)';
const button=(text,onclick,label)=>{const el=node('button',text);el.type='button';el.onclick=onclick;if(label)el.setAttribute('aria-label',label);return el;};
// One action lowers the volume as far as asked but raises it by at most RAISE_LIMIT.
export function volumeRequest(current,wanted){
  const highest=Math.floor(current+RAISE_LIMIT);
  return wanted>current&&wanted>highest?{level:highest,limited:true}:{level:wanted,limited:false};
}
const UNKNOWN='Playback state not reported';
// What to do about a Music Assistant or worker error: {text, detail, link}, or null without an error.
export function setupHint(error){
  if(!error)return null;
  const detail=(Array.isArray(error.requirements)?error.requirements:[]).filter(words);
  if(['ma_not_configured','ma_credential_required'].includes(error.code))return {text:'Connect Music Assistant in Setup',detail,link:{href:'#setup',label:'Open Setup'}};
  if(error.code==='ma_player_not_found')return {text:'Music Assistant does not know the player named in GARAGE_MA_PLAYER_ID.',detail,link:null};
  return {text:words(error.message)||'The player state could not be read.',detail,link:null};
}
// ['Output level', …] when the worker reports a signal snapshot, else null. dBFS, never SPL.
export function signalRow(worker){
  const signal=worker?.signal;if(!signal||typeof signal!=='object'||Array.isArray(signal))return null;
  const peaks=(Array.isArray(signal.peak_dbfs)?signal.peak_dbfs:[]).filter(finite),clipped=signal.clipped_samples;
  const level=peaks.length?`peak ${Math.max(...peaks).toFixed(1).replace('-','−')} dBFS`:'peak not reported';
  return ['Output level',finite(clipped)&&clipped>0?`${level} · ${clipped} clipped sample${clipped===1?'':'s'}`:level];
}
const artistNames=media=>(Array.isArray(media?.artists)?media.artists:[]).filter(words).join(', ')||words(media?.artist);
// The index in the queue of the item after the current one. The server lists played items too.
const nextIndex=result=>{const index=result?.queue?.current_index;return Number.isInteger(index)&&index>=0?index+1:0;};
// Texts of the items that `result`, read from `offset`, holds after the current one.
export function upNext(result,offset=0){
  const start=Math.max(0,nextIndex(result)-offset);
  return (Array.isArray(result?.items)?result.items:[]).slice(start,start+QUEUE_LIMIT)
    .map(item=>{const media=item?.media,title=words(media?.title)??words(media?.name);return title?[title,artistNames(media)].filter(Boolean).join(' · '):words(item?.name);}).filter(Boolean);
}
// What a transport reply proves: that the command was sent, never that the speakers play.
export function transportText(name,result){
  if(result?.fallback==='device_worker'){
    const error=result.music_assistant_error,state=words(result.worker?.state);
    return ['Music Assistant did not take Pause, so it went directly to the speaker output.',state?`Speaker output: ${state}.`:'The speaker output did not report its state.',words(error?.message),words(error?.requirements?.[0])].filter(Boolean).join(' ');
  }
  const remaining=result?.play_cap?.remaining_seconds;
  return `${name} sent.${finite(remaining)&&remaining>0?` Time left before output stops by itself: ${formatDuration(remaining)}.`:''}`;
}
function stateText(player,worker){
  const claimed=player?.state,speakers=worker?.state;
  // Only this branch says that the speakers play.
  if(speakers==='playing')return ['paused','idle'].includes(claimed)?`Playing on the speakers; Music Assistant reports ${claimed}`:'Playing';
  if(speakers==='measuring')return 'A measurement is running';
  if(claimed==='playing'){
    if(speakers==='paused')return 'Playing in Music Assistant, but the speakers are paused';
    if(speakers!=='off')return 'Playing in Music Assistant; the speaker state is not confirmed';
    const reason=words(worker.reason),why=reason&&(Object.hasOwn(REASON_HINTS,reason)?REASON_HINTS[reason]:reason.replaceAll('_',' '));
    return `Playing in Music Assistant, but the speakers are silent${why?`. ${why}`:''}`;
  }
  if(player?.available===false)return 'The Music Assistant player is not available';
  if(claimed==='paused'||speakers==='paused')return 'Paused';
  return claimed==='idle'?'Nothing is playing':speakers==='off'?'The speakers are not playing':UNKNOWN;
}
export function nowPlaying(result){
  const assistant=result?.music_assistant,player=assistant?.player??null,worker=result?.worker??null,media=player?.current_media;
  const source=words(player?.active_source),remaining=result?.play_cap?.remaining_seconds;
  return {configured:assistant?.configured===true,available:!!player&&player.available!==false,
    title:words(media?.title)??words(media?.name),byline:[artistNames(media),words(media?.album)].filter(Boolean).join(' · '),
    state:stateText(player,worker),volume:finite(player?.volume_level)?player.volume_level:null,
    muted:typeof player?.volume_muted==='boolean'?player.volume_muted:null,
    source:source&&(words((Array.isArray(player.sources)?player.sources:[]).find(item=>item?.id===source)?.name)??source),
    // The worker reports 0 when no cap is running, so 0 is not a countdown.
    capRemaining:['playing','paused'].includes(worker?.state)&&finite(remaining)&&remaining>0?remaining:null,
    problem:setupHint(assistant?.error||result?.worker_error)};
}
export class NowPlayingPanel {
  constructor(api,{host,onUnauthorized=()=>{}}){
    this.api=api;this.onUnauthorized=onUnauthorized;this.el=host;this.generation=0;this.session=0;this.last=-Infinity;
    host.setAttribute('aria-labelledby','now-playing-title');
    const heading=node('h2','Now playing');heading.id='now-playing-title';
    this.title=node('p');this.title.className='now-playing-title';this.byline=node('p');this.byline.className='now-playing-byline';
    this.status=node('p');this.status.className='now-playing-state';this.status.setAttribute('role','status');this.status.setAttribute('aria-live','polite');
    this.problem=node('div');this.problem.className='now-playing-problem';this.facts=node('dl');this.facts.className='listen-source';
    this.slot=node('div');this.controls=this.buildControls();
    host.append(heading,this.title,this.byline,this.status,this.problem,this.slot,this.facts);this.lock();
  }
  buildControls(){
    const controls=node('div'),transport=node('div'),volume=node('div'),row=node('div'),label=node('label',VOLUME_LABEL);
    const send=(name,operation)=>button(name,()=>this.act(operation,undefined,result=>transportText(name,result)));
    this.previous=send('Previous','playback_previous');this.play=send('Play','playback_play');this.pause=send('Pause','playback_pause');this.next=send('Next','playback_next');
    // The ma- prefix marks controls that wait for Music Assistant (see browser.test.js).
    for(const [name,el] of Object.entries({previous:this.previous,play:this.play,pause:this.pause,next:this.next}))el.id='ma-playback-'+name;
    this.play.className='primary';transport.className='now-playing-transport';transport.setAttribute('role','group');transport.setAttribute('aria-label','Playback');
    transport.append(this.previous,this.play,this.pause,this.next);
    const loudness=node('p','Play starts at the current volume. Before the first Play, turn your amplifier all the way down, then raise it slowly.');
    loudness.className='hint';loudness.id='now-playing-loudness';this.play.setAttribute('aria-describedby',loudness.id);
    this.range=node('input');Object.assign(this.range,{type:'range',min:'0',max:'100',step:'1',id:'ma-source-volume'});label.htmlFor=this.range.id;
    // input fires during a drag, change at its end; a key press fires both.
    this.range.oninput=()=>{this.base??=this.sending??this.volume();this.dragging=true;this.want(Number(this.range.value));};
    this.range.onchange=()=>this.endDrag();
    // change is not fired after a release at the starting value or a cancelled touch. The pointer may be
    // released outside the slider, so the document listens. Wait for the events that follow the release:
    // an input among them still belongs to this drag, and must not start another one.
    const endSoon=()=>setTimeout(()=>this.endDrag(),0);
    this.range.onblur=endSoon;this.range.onpointerdown=event=>{this.pointer=event.pointerId;};
    for(const type of ['pointerup','pointercancel'])document.addEventListener(type,event=>{
      if(this.pointer===undefined||event.pointerId!==this.pointer)return;
      this.pointer=undefined;endSoon();
    },true);
    this.lower=button('−',()=>this.step(-STEP),'Lower the source volume');this.raise=button('+',()=>this.step(STEP),'Raise the source volume');
    this.level=node('output');this.level.setAttribute('for',this.range.id);
    this.mute=button('Mute',()=>this.act('audio_mute_set',{muted:this.muted()!==true},result=>{
      this.adopt(result?.readback);const muted=this.muted();
      return muted===null?'Sent, but the mute state could not be read back.':muted?'The source is muted.':'The source is not muted.';
    }));
    this.lower.id='ma-volume-lower';this.raise.id='ma-volume-raise';this.mute.id='ma-mute';row.className='now-playing-volume';row.append(this.lower,this.range,this.raise,this.level,this.mute);
    const separate=node('p',`One action raises it by at most ${RAISE_LIMIT} points. The amplifier gain is separate: set it on the amplifier.`);separate.className='hint';
    separate.id='now-playing-volume-note';this.range.setAttribute('aria-describedby',separate.id);volume.append(label,row,separate);
    this.feedback=node('p');this.feedback.className='now-playing-feedback';this.feedback.setAttribute('role','status');
    this.queue=node('div');this.queue.className='now-playing-queue';this.queueList=node('ol');this.queue.append(node('h3','Up next'),this.queueList);
    controls.append(transport,loudness,volume,this.feedback,this.queue);return controls;
  }
  // Forgets everything, and drops a reply still on its way. `last` stays: a session that keeps
  // expiring must not turn into a fast loop of reads.
  lock(){
    clearTimeout(this.timer);this.timer=null;this.generation++;this.session++;
    this.operator=false;this.pending=false;this.busy=false;this.result=null;this.error=null;this.upcoming=[];this.message='';this.failed=false;
    // Volume: the wish not sent yet, the level being sent, and where the current drag began.
    this.wanted=null;this.sending=null;this.base=null;this.dragging=false;this.readAt=-Infinity;this.render();
  }
  // The playback tools are operator tools: a view-only session never calls them.
  setAccess({authenticated,canMutate}){
    const operator=authenticated===true&&canMutate===true;if(operator===this.operator)return;
    this.lock();this.operator=operator;
    // Read at once after unlocking, but not after an expiry: renewing the session could loop.
    if(operator&&!this.expired)this.due();
    this.render();
  }
  // Called with every status refresh of the page; reads at most once per REFRESH_MS while shown.
  poll(shown,now=performance.now()){if(shown&&!this.pending&&!this.busy&&now-this.last>=REFRESH_MS)return this.refresh(now,true);}
  // Something outside this card changed the playback, e.g. Stop: the next poll reads at once.
  due(){this.last=-Infinity;}
  async refresh(now=performance.now(),polled=false){
    if(!await this.readState(now,polled))return;
    const generation=this.generation,upcoming=await this.readQueue();
    if(generation===this.generation){this.upcoming=upcoming;this.render();}
  }
  // Reads the player state without the queue. True when the reply is current and usable.
  async readState(now=performance.now(),polled=false){
    if(!this.operator)return false;
    const generation=++this.generation;this.last=now;this.pending=true;
    let result=null,error=null;
    try{result=await this.api.operation('playback_status');}catch(e){error=e;}
    if(generation!==this.generation)return false;
    if(error?.status===401){await this.expire();return false;}
    this.expired=false;
    // A failed read replaces the old state, so a stale "Playing" never stays on the page.
    this.result=result;this.error=error;if(!error)this.readAt=Date.now();
    if(polled&&!this.failed)this.message='';  // its countdown is old by now; a refusal stays
    if(!this.ready())this.upcoming=[];
    this.pending=false;this.render();  // a slow queue must not hold up the next state read
    return this.ready();
  }
  async expire(){this.expired=true;this.lock();await this.onUnauthorized();}
  // The queue is an extra: any error only hides the list.
  async readQueue(){
    try{
      const first=await this.api.operation('playback_queue_get',{limit:QUEUE_LIMIT}),offset=nextIndex(first),total=first?.queue?.items;
      // The list starts with played items. Read on when it ends before the upcoming ones do.
      if(offset>0&&finite(total)&&total>QUEUE_LIMIT&&total>offset)return upNext(await this.api.operation('playback_queue_get',{limit:QUEUE_LIMIT,offset}),offset);
      return upNext(first);
    }catch{return [];}
  }
  currentProblem(){return setupHint(this.error)||nowPlaying(this.result).problem;}
  ready(){return this.operator&&this.result!==null&&!this.currentProblem();}
  volume(){return nowPlaying(this.result).volume;}
  muted(){return nowPlaying(this.result).muted;}
  // Volume and mute are shown only as the server read them back.
  adopt(readback){
    const player=this.result?.music_assistant?.player;if(!player)return;
    player.volume_level=finite(readback?.level)?readback.level:null;player.volume_muted=typeof readback?.muted==='boolean'?readback.muted:null;
  }
  // Sends one operation; a second press while it runs does nothing. Never repeated by itself.
  async act(operation,args,describe){
    if(this.busy||!this.ready())return;
    const session=this.session,focused=globalThis.document?.activeElement;
    this.busy=true;this.generation++;this.pending=false;  // a read that began before the change is old
    this.message='';this.failed=false;this.render();
    let result=null,error=null;
    try{result=await this.api.operation(operation,...(args?[args]:[]));}catch(e){error=e;}
    if(session!==this.session)return;
    this.busy=false;this.sending=null;
    if(error?.status===401){await this.expire();return;}
    this.failed=!!error||!!result?.fallback;
    this.message=error?[words(error.message)||'The command failed.',words(error.requirements?.[0])].filter(Boolean).join(' '):describe(result);
    this.render();
    // Disabling the pressed button dropped the keyboard focus; give it back unless it moved on.
    if(focused&&document.activeElement===document.body&&this.el.contains(focused))focused.focus({preventScroll:true});
    await this.refresh();
  }
  step(by){
    const from=this.wanted??this.sending??this.volume();if(from===null)return;
    const level=Math.min(100,Math.max(0,Math.round(from)+by));if(level===from)return;
    this.dragging=false;this.base=null;this.want(level);
  }
  endDrag(){if(!this.dragging)return;this.dragging=false;if(this.wanted===null)this.base=null;this.render();}
  want(level){
    if(!this.ready()||this.volume()===null)return;
    this.wanted=level;this.schedule();this.render();
  }
  schedule(){clearTimeout(this.timer);this.timer=setTimeout(()=>this.sendVolume(),VOLUME_DELAY_MS);}
  async sendVolume(){
    this.timer=null;if(this.wanted===null)return;
    if(this.busy){this.schedule();return;}
    // The raise limit counts from the real level, so an old reading (a page just shown again) is read anew.
    if(this.ready()&&this.wanted>this.volume()&&Date.now()-this.readAt>REFRESH_MS){
      await this.readState();if(this.wanted!==null&&this.timer===null)this.schedule();return;
    }
    const current=this.volume(),wanted=this.wanted;this.wanted=null;
    if(!this.ready()||current===null){this.base=null;this.render();return;}
    // A whole drag is one action: pausing halfway does not earn another raise.
    const base=this.base===null?current:Math.min(this.base,current);this.base=this.dragging?base:null;
    const {level,limited}=volumeRequest(wanted>current?base:current,wanted);
    // The limit is used up: say so, and never let a raise from an old base lower the volume.
    if(limited&&level<=current){this.failed=false;this.message=`The source volume is ${current}. Press again to go higher.`;this.render();return;}
    if(level===current){this.render();return;}
    this.sending=level;
    await this.act('audio_volume_set',{level},result=>{
      this.adopt(result?.readback);const read=this.volume();
      if(read===null)return 'Sent, but the new volume could not be read back.';
      return limited?`${read>current?'Raised to':'The source volume is'} ${read}. Press again to go higher.`:`The source volume is ${read}.`;
    });
  }
  renderControls(view,problem){
    if(this.operator!==this.attached){this.attached=this.operator;this.slot.replaceChildren(...(this.operator?[this.controls]:[]));}
    const ready=this.operator&&this.result!==null&&!problem,known=ready&&view.volume!==null,shown=this.wanted??this.sending??view.volume;
    for(const el of [this.previous,this.play,this.pause,this.next,this.mute])el.disabled=!ready||this.busy;
    for(const el of [this.range,this.lower,this.raise])el.disabled=!known;
    // At an end the button stays focusable, so a keyboard user does not lose their place; step() ignores it.
    this.lower.setAttribute('aria-disabled',String(known&&shown<=0));this.raise.setAttribute('aria-disabled',String(known&&shown>=100));
    this.range.setAttribute('aria-valuetext',view.volume===null?'Not reported':String(view.volume));
    if(!known){this.dragging=false;this.base=null;}  // a control disabled mid-drag may never report its end
    if(!this.dragging)this.range.value=String(shown??0);
    this.level.textContent=[view.volume===null?'Not reported':String(view.volume),view.muted?'muted':null].filter(Boolean).join(' · ');
    this.mute.textContent=view.muted?'Unmute':'Mute';
    if(this.feedback.textContent!==this.message)this.feedback.textContent=this.message;
    this.queueList.replaceChildren(...this.upcoming.map(text=>node('li',text)));this.queue.hidden=!this.upcoming.length;
  }
  render(){
    const read=this.result!==null||this.error!==null,view=nowPlaying(this.result),problem=this.currentProblem();
    this.el.hidden=!this.operator;
    this.title.textContent=view.title||'';this.title.hidden=!view.title;
    this.byline.textContent=view.byline;this.byline.hidden=!view.byline;
    // Live region: written only on change.
    const state=!this.operator?'':read?view.state:'Reading the player state.';if(this.status.textContent!==state)this.status.textContent=state;
    const key=JSON.stringify(problem);
    if(key!==this.problemKey){  // unchanged nodes stay, so the Setup link keeps the keyboard focus
      this.problemKey=key;const nodes=[];
      if(problem){
        nodes.push(node('p',problem.text),...problem.detail.map(text=>{const el=node('p',text);el.className='hint';return el;}));
        if(problem.link){const link=node('a',problem.link.label+' →');link.href=problem.link.href;link.className='browse-link';nodes.push(link);}
      }
      this.problem.replaceChildren(...nodes);this.problem.hidden=!problem;
    }
    this.renderControls(view,problem);
    const rows=[];
    if(view.source)rows.push(['Source',view.source]);
    if(view.capRemaining!==null)rows.push(['Stops automatically in',formatDuration(view.capRemaining)]);
    const signal=signalRow(this.result?.worker);if(signal)rows.push(signal);
    this.facts.replaceChildren(...rows.flatMap(([label,value])=>[node('dt',label),node('dd',value)]));this.facts.hidden=!rows.length;
  }
}
