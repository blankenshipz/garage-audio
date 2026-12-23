// No authority in localStorage, role strings, public code or event.isTrusted.
// HTTP trusted-home-LAN threat model: interception/modification is not defended.
import {operatorOnly} from './access.js';
import {soundHint,stateLabel,sourceLabel,topology,playbackFacts} from './listen.js';
const STOP_NOTE='Works on every page. If Spotify still shows music playing, pause it there too.';
const STALE_MS=10000;
export class SpeakersPanel {
  constructor(api,{onUnauthorized=async()=>{}}={}) {
    this.api=api;this.onUnauthorized=onUnauthorized;this.csrf=null;this.authenticated=false;this.state=null;this.configuration=null;this.pending=false;this.mode=null;
    this.el=id=>document.getElementById(id);
    this.el('speakers-setup').onclick=()=>this.perform('setup');
    this.el('speakers-enable').onclick=()=>this.perform('enable');
    for(const id of ['speakers-stop','listen-stop'])this.el(id).onclick=()=>this.perform('stop');
    operatorOnly(this.el('speakers-setup'),this.el('speakers-enable'));
    setInterval(()=>this.tick(),1000);
    this.render();
  }
  // A read that hangs keeps its one connection (browsers allow few per host, and Stop needs one),
  // but the last answer is not shown as current for longer than STALE_MS.
  tick(now=Date.now()) {
    if(!this.authenticated)return;
    if(!this.polling){this.mode?this.refresh():this.connect();return;}
    if(now-this.pollStarted>=STALE_MS){this.state=null;this.render();}
  }
  setAuthenticated(value) {
    if(value===this.authenticated)return;
    this.authenticated=value;this.session=(this.session||0)+1;this.reads=(this.reads||0)+1;
    if(value){
      const owed=this.owedStop;this.owedStop=null;this.feedback(STOP_NOTE);
      if(owed&&Date.now()<owed.until)this.perform('stop',true,owed.mode);
      this.connect();
    }
    else {this.csrf=null;this.state=null;this.configuration=null;this.mode=null;this.render();this.feedback('Unlock to use Stop.');}
  }
  // The audio configuration panel shares each audio.config.get result; null means unknown.
  setConfiguration(state){this.configuration=state;if(this.mode!=='legacy-native')this.render();}
  async connect() {
    if(this.connecting)return;this.connecting=true;
    const session=this.session,current=()=>this.authenticated&&session===this.session;
    try {
      const setup=await this.api.operation('setup.status');if(!current())return;this.mode=setup.deployment_mode;
      if(this.mode==='legacy-native'){const result=await this.api.request('/api/speakers/session',{});if(!current())return;this.csrf=result.csrf;}
      await this.refresh();
    }
    catch(e){if(!current())return;if(e.status===401)await this.onUnauthorized();else {this.render();this.el('speakers-status').textContent=e.message;}}
    finally {this.connecting=false;}
  }
  async refresh() {
    // Only the newest read counts: a poll sent before Stop may arrive after Stop's own reply.
    const read=this.reads=(this.reads||0)+1,current=()=>this.authenticated&&read===this.reads;
    // One read at a time: wait for the open one, whose answer is now ignored.
    while(this.polling){await this.polling;if(!current())return;}
    let settled;this.polling=new Promise(resolve=>{settled=resolve;});this.pollStarted=Date.now();
    try {
      let state;
      try {state=this.mode==='legacy-native'?await this.api.request('/api/speakers/status'):await this.api.operation('audio.status');}
      finally {this.polling=null;settled();}
      if(!current())return;this.state=state;this.render();
    }
    catch(e){if(!current())return;this.state=null;this.render();if(e.status===401)await this.onUnauthorized();else this.el('speakers-status').textContent=e.message;}
  }
  async perform(command,renewed=false,mode=this.mode) {
    // Stop is never gated by setup's pending request or dashboard busy lock, and never clears that request's flag.
    const stop=command==='stop',session=this.session,current=()=>this.authenticated&&(stop||session===this.session);
    if(!stop&&(this.pending||this.stopping))return;
    if(stop)this.stopping=(this.stopping||0)+1;else this.pending=true;
    this.render();
    try {
      // /api/speakers/stop works in both modes, so it also covers a Stop pressed before the mode is known.
      if(stop&&mode==='docker'){
        const result=await this.api.operation('audio.stop');if(!current())return;
        // Every earlier read is now old. One that still hangs stays open, so this state ages from here.
        this.reads=(this.reads||0)+1;this.pollStarted=Date.now();
        this.state=result;this.render();this.feedback('Stop sent. '+audioSummary(result));return;
      }
      const headers={'X-Speaker-CSRF':this.csrf};let body={};
      if(command==='enable') {
        const action=await this.api.request('/api/speakers/action',{},headers);if(!current())return;
        body={action:action.action};
      }
      await this.api.request('/api/speakers/'+command,body,headers);if(!current())return;
      this.feedback(stop?'Stop request acknowledged. Check the state shown here; physical silence is not inferred.':'Request acknowledged. '+STOP_NOTE);
      await this.refresh();
    } catch(e) {
      // An expired session must not cost a second press: Stop only ever silences, so it is
      // repeated once after the home-network session renews. Nothing else is repeated.
      if(!current()){
        // A renewal started by another request locks the page for a moment. Start none here, but
        // repeat Stop if the page unlocks again shortly.
        if(stop&&e.status===401&&!renewed)this.owedStop={mode,until:Date.now()+STALE_MS};
        return;
      }
      if(e.status===401&&!renewed){await this.onUnauthorized();if(stop&&this.authenticated)return this.perform('stop',true,mode);}
      if(this.authenticated)this.el('speakers-status').textContent=e.message;
      this.feedback(stop?`${e.message} Stop is not confirmed; pause Spotify and turn the amplifier down if needed.`:e.message);
    }
    finally {if(stop)this.stopping--;else this.pending=false;this.renderButtons();}
  }
  feedback(message){const el=this.el('speaker-stop-feedback');if(el)el.textContent=message;}
  renderButtons() {
    this.el('speakers-setup').disabled=!this.authenticated||!this.csrf||this.pending||this.stopping>0||!['stopped',undefined].includes(this.state?.state);
    this.el('speakers-enable').disabled=!this.authenticated||this.pending||this.stopping>0||this.state?.state!=='prepared'||!this.state?.music?.human_bridge_available||this.state?.player_registered!==true;
    for(const id of ['speakers-stop','listen-stop'])this.el(id).disabled=!this.authenticated;
    this.el('speakers-legacy-details').hidden=this.mode!=='legacy-native';
  }
  // Written only on change: these are live regions refreshed every second.
  write(values){for(const [id,value] of Object.entries(values)){const node=this.el(id);if(node.textContent!==value)node.textContent=value;}}
  renderFacts(rows) {
    const key=JSON.stringify(rows),host=this.el('listen-facts');if(key===this.factsKey)return;this.factsKey=key;
    host.replaceChildren(...rows.flatMap(row=>row.map((value,i)=>{const node=document.createElement(i?'dd':'dt');node.textContent=value;return node;})));
  }
  renderNext({text,sound=false,link=null}) {
    this.write({'listen-next':text});this.el('listen-caution').hidden=!sound;
    const action=this.el('listen-action');action.hidden=!link;if(link){action.href=link.href;action.textContent=link.label+' →';}
  }
  render() {
    this.renderButtons();
    const s=this.state;
    if(!this.authenticated){
      this.write({'speakers-status':'Locked','music-source-status':'Unlock to read','music-player-status':'Speaker layout not reported','speakers-human-status':''});
      this.renderFacts([]);this.renderNext({text:'Unlock the dashboard to see what the speakers are doing.'});return;
    }
    if(!this.mode&&!s){
      this.write({'speakers-status':'Checking…','music-source-status':'Checking…','music-player-status':'Speaker layout not reported','speakers-human-status':''});
      this.renderFacts([]);this.renderNext({text:'Reading the speaker state.'});return;
    }
    if(this.mode!=='legacy-native'){
      const wiring=topology(s,this.configuration);
      this.write({'speakers-status':stateLabel(s),'music-source-status':sourceLabel(s),'music-player-status':wiring.title,'speakers-human-status':audioSummary(s)});
      this.renderFacts([...wiring.rows,...playbackFacts(s)]);this.renderNext(soundHint(s));return;
    }
    const text={};
    text['music-source-status']=s?.music?.spotify_connect_configured?`Official Spotify Connect · ${s?.spotify_connect?.state||'runtime not verified'}. Phone music delivery is not inferred from saved configuration.`:s?.music?.spotify_configured===true?'MA Spotify library configuration saved · runtime login and music delivery not verified.':'Spotify Connect configuration not verified.';
    text['music-player-status']=s?.player_registered===true?'Garage Speakers playback connection verified.':'Garage Speakers playback connection not currently verified.';
    text['speakers-human-status']=s?.music?.spotify_connect_configured?
      (s?.spotify_connect?.armed&&s?.spotify_connect?.receiver_verified?'Use Spotify only → Garage Speakers → Play. No MA session, code or periodic approval. Your amplifier is the main volume control; turn it fully down for first playback, then raise it slowly.':`Spotify Connect automatic sound is ${s?.spotify_connect?.state||'not verified'}. Not ready for playback yet; no sound approval is restored. Manual controls are separate diagnostics/other-source fallback.`):
      'Spotify Connect is not configured/verified. Optional manual controls remain separate from the Spotify-only path.';
    text['speakers-status']=!s?'Speaker output status unavailable · not answering.':
      s.state==='prepared'?(s.mode==='spotify_connect'?'Spotify output preparing · exact zero output, muted; waiting for current stream.':'Speaker check prepared · zero output, muted. No sound authorized.'):
      s.state==='listening'?(s.mode==='spotify_connect'?`Spotify Connect · ${s.transport==='playing'?'playing':s.transport==='paused'?'paused / native muted':'waiting for current Spotify stream'} · fixed stereo / −6 dB headroom · Spotify volume ${s.ma_volume_percent}%.`:s.mode==='normal'?`Optional manual listening session · ${s.transport==='playing'?'playing':s.transport==='paused'?'paused / native muted':'ready / waiting for your Play'} · ${s.seconds_remaining}s remaining · fixed line output / −6 dB headroom · MA volume ${s.ma_volume_percent}%.`:`Optional speaker check active · ${s.seconds_remaining}s remaining · fixed −60 dB.`):
      s.state==='setting_up'?(s.mode==='spotify_connect'?'Preparing protected Spotify output silently.':'Preparing a silent speaker check.'):s.state==='stopping'?'Closing speaker output · waiting for verified exit.':
      s.state==='stopped'?'Speaker output stopped · no sound.':'Output stop not verified — do not start music.';
    this.write(text);this.renderFacts([]);
    this.renderNext({text:'Open Spotify, choose Garage Speakers, then press Play.',sound:true});
  }
}
export function audioSummary(s){if(!s)return 'Audio service unavailable. Stop and physical silence are not verified.';return `${s.device_mode==='standby'?'Discovery-only standby':s.device_mode==='file'?'FILE worker · no physical sound claim':'Audio worker'} · ${s.state} · ${s.device_open?'device open':'device closed'}${s.reason?` · ${s.reason.replaceAll('_',' ')}`:''}. Physical silence is not inferred from software readback.`;}
