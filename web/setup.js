export function agentConfigArgs(form){return {provider:form.get('provider'),model:form.get('model').trim(),credential_ref:'application-agent',max_turns:Number(form.get('max_turns')),timeout_seconds:Number(form.get('timeout_seconds'))};}
export function spotifyReadinessText(state){return (state?.spotify_readiness?.code||'status_unavailable').replaceAll('_',' ')+' · runtime playback not qualified';}
export class SetupPanel {
  constructor(api,{host,onStatus=()=>{}}){
    this.api=api;this.host=host;this.onStatus=onStatus;this.authenticated=false;this.canMutate=false;this.accessMode=null;this.pending=false;
    host.innerHTML='<div class="section-heading compact"><div><p class="eyebrow">ONE-TIME SETUP</p><h2>Make this room yours</h2><p class="subtitle">Nothing on this page starts playback.</p></div></div><div class="card"><div class="card-heading"><h3>Connection & readiness</h3><button id="setup-refresh" type="button">Check setup</button></div><ul id="setup-readiness" class="setup-readiness"><li>Unlock to read actual setup state.</li></ul><p id="setup-feedback" class="hint" role="status"></p><form id="setup-name-form"><label>Room display name<input name="display_name" maxlength="80" required placeholder="Garage audio"></label><button class="primary" type="submit">Save display name</button></form></div><details class="stage-disclosure"><summary>Agent configuration</summary><p id="agent-config-state" class="hint"></p><p class="hint">Keys are set on the server (.env or a private file), never here. A provider or model set there wins over this form.</p><form id="agent-config-form"><label>Provider<select name="provider"><option value="anthropic">Anthropic</option><option value="openai">OpenAI</option><option value="openai_compatible">Local or OpenAI-compatible server</option></select></label><label>Model<input name="model" maxlength="120" pattern="[a-zA-Z0-9][a-zA-Z0-9._:\\/@\\-]*" required></label><div class="form-grid"><label>Maximum steps per message<input name="max_turns" type="number" min="1" max="16" required></label><label>Wait for the provider (seconds)<input name="timeout_seconds" type="number" min="1" max="300" required></label></div><button type="submit">Save agent configuration</button></form></details>';
    this.el=id=>host.querySelector('#'+id);this.el('setup-refresh').onclick=()=>this.refresh();
    const spotifyHost=document.createElement('section');spotifyHost.className='card spotify-setup';spotifyHost.id='spotify-setup';host.querySelector('.section-heading').after(spotifyHost);this.spotify=new SpotifySetupPanel(api,{host:spotifyHost,onReadback:()=>this.refreshReadiness()});
    const maHost=document.createElement('section');maHost.className='card';maHost.id='ma-enrollment';spotifyHost.before(maHost);this.enrollment=new MAEnrollmentPanel(api,{host:maHost,onReadback:()=>this.refreshReadiness()});
    this.el('setup-name-form').onsubmit=e=>{e.preventDefault();const args={display_name:new FormData(e.target).get('display_name').trim()};this.action(async current=>{await api.operation('setup.config.set',args);if(!current())return;this.edited.delete('setup-name-form');await this.read();if(current())this.feedback('Display name saved. No speaker or provider action.');});};
    // A read must not replace what is being typed; saving that form ends the edit.
    this.edited=new Set();for(const id of ['setup-name-form','agent-config-form'])this.el(id).oninput=()=>this.edited.add(id);
    this.el('agent-config-form').onsubmit=e=>{e.preventDefault();const args=agentConfigArgs(new FormData(e.target));this.action(async current=>{await api.operation('agent.config.set',args);if(!current())return;this.edited.delete('agent-config-form');await this.read();if(current())this.feedback('Agent configuration saved.');});};operatorOnly(this.el('setup-name-form'),this.el('agent-config-form').closest('details'));this.render();
  }
  feedback(value){this.el('setup-feedback').textContent=value;}
   setAuthenticated(value){if(value===this.authenticated)return;this.authenticated=value;this.generation=(this.generation||0)+1;this.pending=false;this.edited=new Set();this.reread=false;this.spotify.setAuthenticated(value);this.enrollment.setAuthenticated(value);if(value)this.refresh();else{this.clear();this.feedback('Unlock to read setup. No readiness is assumed.');this.onStatus(null);this.render();}}
  // What was read belongs to the session that read it.
  clear(){
    this.el('setup-readiness').replaceChildren();this.el('agent-config-state').textContent='';
    for(const id of ['setup-name-form','agent-config-form'])this.el(id).reset();
  }
  // A role change rereads setup: an operator session may continue a Spotify flow a viewer may not read.
  setAccess({authenticated,canMutate,accessMode}){
    const changed=canMutate!==this.canMutate||accessMode!==this.accessMode;this.canMutate=canMutate;this.accessMode=accessMode;
    this.spotify.canMutate=canMutate;this.enrollment.setAccessMode(accessMode);
    if(authenticated!==this.authenticated)this.setAuthenticated(authenticated);else if(authenticated&&changed)this.refresh();
  }
   render(){this.host.querySelectorAll('button,input,select').forEach(el=>{if(!el.closest('#spotify-setup,#ma-enrollment'))el.disabled=!this.authenticated||this.pending;});}
  async action(fn){if(!this.authenticated||this.pending)return;const current=this.guard();this.pending=true;this.render();
    try{await fn(current);}catch(e){if(current())this.feedback([e.message,...(e.requirements||[])].join(' '));}
    finally{if(current()){this.pending=false;this.render();if(this.reread){this.reread=false;await this.refresh();}}}}
  guard(){const generation=this.generation;return ()=>this.authenticated&&generation===this.generation;}
  async read(){
    const current=this.guard();let state;
    try{state=await this.api.operation('setup.status');}catch(e){if(current())this.onStatus(null);throw e;}
    if(!current())return;this.onStatus(state);this.renderReadiness(state);
    await this.spotify.acceptStatus(state.spotify_setup);
    // Its own late flow or error was just stored and drawn: lock it again.
    if(!current()){if(!this.authenticated)this.spotify.setAuthenticated(false);return;}
    if(!this.edited?.has('setup-name-form'))this.el('setup-name-form').elements.display_name.value=state.config?.display_name||'';
    const config=await this.api.operation('agent.config.get');if(!current())return;if(!this.edited?.has('agent-config-form'))for(const name of ['provider','model','max_turns','timeout_seconds'])this.el('agent-config-form').elements[name].value=config[name];
    this.el('agent-config-state').textContent=agentStatusText(state.agent)+(config.set_by_environment?.length?` Set on the server: ${[...new Set(config.set_by_environment)].join(', ')}.`:'');
  }
  renderReadiness(state){
    const list=this.el('setup-readiness');list.replaceChildren();
    const rows=[['Audio worker',state.audio?.available?(state.audio.readback?.device_mode==='file'?'FILE readiness only · no physical sound claim':'Worker readback available · not a listening test'):state.audio?.error?.code||'Not verified'],['Audio device',state.device?.verified?'Identity verified':state.device?.code||'Not verified'],['Playback backend credential',state.credentials?.music_assistant?.available?'Private reference ready':state.credentials?.music_assistant?.code||'Not verified'],['Ordinary playback','Spotify → Garage Speakers'],['Speaker layout',state.deployment_mode==='legacy-native'?'Fixed native outputs':wiringSummary(state.audio?.readback)],['Agent',agentStatusText(state.agent)]];
    for(const [label,value] of rows){const row=document.createElement('li'),strong=document.createElement('strong'),detail=document.createElement('span');strong.textContent=label;detail.textContent=label==='Agent'?value:value.replaceAll('_',' ');row.append(strong,detail);list.append(row);}
    const value=Object.assign(document.createElement('span'),{id:'spotify-readiness-value',textContent:spotifyReadinessText(state)});value.dataset.code=state.spotify_readiness?.code||'status_unavailable';
    const readiness=document.createElement('li');readiness.append(Object.assign(document.createElement('strong'),{textContent:'Spotify readiness'}),value);list.append(readiness);
  }
  async refreshReadiness(){
    if(!this.authenticated)return;const current=this.guard();
    try{const state=await this.api.operation('setup.status');if(current()){this.renderReadiness(state);this.onStatus(state);}}
    catch(e){if(current()){const value=this.el('spotify-readiness-value');if(value){value.textContent='Readback unavailable · runtime playback not qualified';value.dataset.code='status_unavailable';}this.feedback(e.message);this.onStatus(null);}}
  }
  async refresh(){if(this.pending){this.reread=true;return;}await this.action(async current=>{await this.read();if(current())this.feedback('Setup read from server. Missing device or credential references require operator provisioning; no readiness is inferred.');});}
}
import {SpotifySetupPanel} from './spotify-setup.js';
import {MAEnrollmentPanel} from './ma-enrollment.js';
import {operatorOnly} from './access.js';
import {agentStatusText} from './chat.js';
import {wiringSummary} from './listen.js';
