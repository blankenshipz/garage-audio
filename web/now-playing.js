// Read-only "now playing" card on the Listen page, from playback_status. Music Assistant names the
// track; only the audio worker says whether the speakers play. Titles are untrusted text.
import {REASON_HINTS,formatDuration} from './listen.js';
const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const words=value=>typeof value==='string'&&value.trim()?value:null;
export const REFRESH_MS=5000;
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
  const artists=(Array.isArray(media?.artists)?media.artists:[]).filter(words).join(', ')||words(media?.artist);
  const source=words(player?.active_source),remaining=result?.play_cap?.remaining_seconds;
  return {configured:assistant?.configured===true,available:!!player&&player.available!==false,
    title:words(media?.title)??words(media?.name),byline:[artists,words(media?.album)].filter(Boolean).join(' · '),
    state:stateText(player,worker),volume:finite(player?.volume_level)?player.volume_level:null,
    muted:typeof player?.volume_muted==='boolean'?player.volume_muted:null,
    source:source&&(words((Array.isArray(player.sources)?player.sources:[]).find(item=>item?.id===source)?.name)??source),
    // The worker reports 0 when no cap is running, so 0 is not a countdown.
    capRemaining:['playing','paused'].includes(worker?.state)&&finite(remaining)&&remaining>0?remaining:null,
    problem:setupHint(assistant?.error||result?.worker_error)};
}
export class NowPlayingPanel {
  constructor(api,{host,onUnauthorized=()=>{}}){
    this.api=api;this.onUnauthorized=onUnauthorized;this.el=host;this.generation=0;this.last=-Infinity;
    host.setAttribute('aria-labelledby','now-playing-title');
    const heading=node('h2','Now playing');heading.id='now-playing-title';
    this.title=node('p');this.title.className='now-playing-title';this.byline=node('p');this.byline.className='now-playing-byline';
    this.status=node('p');this.status.className='now-playing-state';this.status.setAttribute('role','status');this.status.setAttribute('aria-live','polite');
    this.problem=node('div');this.problem.className='now-playing-problem';this.facts=node('dl');this.facts.className='listen-source';
    host.append(heading,this.title,this.byline,this.status,this.problem,this.facts);this.lock();
  }
  // Forgets everything, and drops a reply still on its way. `last` stays: a session that keeps
  // expiring must not turn into a fast loop of reads.
  lock(){this.generation++;this.operator=false;this.pending=false;this.result=null;this.error=null;this.render();}
  // playback_status is an operator tool: a view-only session never asks for it.
  setAccess({authenticated,canMutate}){
    const operator=authenticated===true&&canMutate===true;if(operator===this.operator)return;
    this.lock();this.operator=operator;this.render();
  }
  // Called with every status refresh of the page; reads at most once per REFRESH_MS while shown.
  poll(shown,now=performance.now()){if(shown&&!this.pending&&now-this.last>=REFRESH_MS)return this.refresh(now);}
  async refresh(now=performance.now()){
    if(!this.operator)return;
    const generation=++this.generation;this.last=now;this.pending=true;
    let result=null,error=null;
    try{result=await this.api.operation('playback_status');}catch(e){error=e;}
    if(generation!==this.generation)return;
    if(error?.status===401){this.lock();await this.onUnauthorized();return;}
    // A failed read replaces the old state, so a stale "Playing" never stays on the page.
    this.pending=false;this.result=result;this.error=error;this.render();
  }
  render(){
    const read=this.result!==null||this.error!==null,view=nowPlaying(this.result),problem=setupHint(this.error)||view.problem;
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
    const rows=[];
    if(view.volume!==null||view.muted)rows.push(['Source volume (Music Assistant)',[view.volume===null?null:`${view.volume}%`,view.muted?'muted':null].filter(Boolean).join(' · ')]);
    if(view.source)rows.push(['Playing from',view.source]);
    if(view.capRemaining!==null)rows.push(['Stops automatically in',formatDuration(view.capRemaining)]);
    const signal=signalRow(this.result?.worker);if(signal)rows.push(signal);
    this.facts.replaceChildren(...rows.flatMap(([label,value])=>[node('dt',label),node('dd',value)]));this.facts.hidden=!rows.length;
  }
}
