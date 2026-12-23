// Conversation content lives on the private server. Browser storage holds only its ID.
import {operatorOnly} from './access.js';
export const CONVERSATION_KEY='garage-chat-session';
const ACTIVE=['running','queued','cancelling'];
export function conversationArgs(record,message){return {id:record.id,expected_version:record.version,message:message.trim()};}
export function conversationItems(record){return (record?.items||[]).filter(item=>['user','assistant'].includes(item.role)&&typeof item.content==='string');}
export function agentStatusText(status){
  if(!status)return 'Reading the agent status…';
  if(status.inference_enabled===true)return `Agent ready (${status.provider} / ${status.model})`;
  return [status.state==='agent_not_configured'?'Configure an AI provider key to enable agent replies':status.reason||'The agent is not available',...(status.requirements||[])].join('. ')+'.';
}
// One sentence from the budget of agent.status, or '' when it is absent or malformed: never "0 left" by mistake.
export function budgetText(budget){
  const runs=[budget?.runs_per_hour,budget?.runs_per_day],tokens=budget?.tokens_per_day;
  const all=tokens?.limit===null?runs:[...runs,tokens]; // a local model has no token limit
  if(!all.every(entry=>Number.isFinite(entry?.limit)&&Number.isFinite(entry.remaining)))return '';
  const spent=all.filter(entry=>entry.remaining<=0);
  if(spent.length){
    if(!spent.every(entry=>Number.isFinite(entry.resets_at)))return '';
    return `The agent is paused until ${new Date(Math.max(...spent.map(entry=>entry.resets_at))*1000).toLocaleString()} because a usage limit is reached; the other controls still work.`;
  }
  const [hour,day]=runs.map(entry=>entry.remaining);
  return `${hour} ${hour===1?'run':'runs'} left this hour and ${day} today${all.length>2?`, with ${tokens.remaining.toLocaleString()} tokens left today`:''}.`;
}
export function toolLabel(entry){
  if(entry.state==='running')return `Running ${entry.name}…`;
  return entry.state==='done'?`Done: ${entry.name}`:`Failed: ${entry.name}${entry.detail?' · '+entry.detail:''}`;
}
// ---- agent.context: guardrails and starter prompts ----
// Used while the server has not sent its own, for example to a view-only session.
export const DEFAULT_QUICK_ACTIONS=[
  {id:'diagnose_audio_path',label:'Diagnose audio path',prompt:'Check the whole audio path and tell me what works, what does not and what to do next. Do not change or play anything.'},
  {id:'inspect_dsp_limits',label:'Inspect DSP & safety limits',prompt:'Show the current DSP settings and the speaker-safety limits that apply. Do not change anything.'},
  {id:'list_snapshots_presets',label:'List snapshots & presets',prompt:'List the saved DSP snapshots and the listening presets. Do not change anything.'},
  {id:'check_playback_dac',label:'Check playback & DAC readiness',prompt:'Is the system ready to play? Check the playback status and the audio output device. Do not start playback.'},
  {id:'review_room_profile',label:'Review room profile',prompt:'Review my rooms and listening profiles: what is set up and what is missing. Do not change anything.'}];
const filled=value=>typeof value==='string'&&!!value.trim();
export function quickActions(context){
  const actions=(Array.isArray(context?.quick_actions)?context.quick_actions:[]).filter(action=>filled(action?.label)&&filled(action.prompt)&&action.prompt.length<=8000).slice(0,8);
  return actions.length?actions:DEFAULT_QUICK_ACTIONS;
}
export function guardrailText(context){
  const rails=Array.isArray(context?.safety_guardrails)?context.safety_guardrails.filter(rail=>filled(rail?.label)):[];
  if(!rails.length)return {text:'Speaker-safety limits always apply',detail:''};
  const minutes=rails.find(rail=>rail.id==='play_cap')?.value,cap=Number.isFinite(minutes)&&minutes>0?` & ${Number((minutes/60).toFixed(1))}h cap`:'';
  return {text:`${context.direct_apply_enabled===true?'Direct-apply · ':''}Speaker safety${cap} active`,detail:rails.map(rail=>filled(rail.description)?rail.description:rail.label).join('\n')};
}
// From status.audio of the dashboard. Says what was read, never that sound can be heard.
export function audioReadiness(audio){
  if(typeof audio?.available!=='boolean')return {text:'Audio: not checked',state:'unknown'};
  if(!audio.available)return {text:'Audio: service unavailable',state:'error'};
  const device=audio.readback?.device_mode;
  return device==='file'?{text:'Audio: virtual output only',state:'unknown'}:device==='standby'?{text:'Audio: standby, no output device',state:'unknown'}:{text:'Audio: service answering',state:'ok'};
}
// ---- tool activity ----
const TOOL_STATUS={running:'Running',done:'OK',failed:'Error'};
const cut=(text,limit)=>text.length>limit?text.slice(0,limit-1)+'…':text;
export function argumentsText(value){return value&&typeof value==='object'&&Object.keys(value).length?cut(JSON.stringify(value,null,2),2000):'';}
// The start of a saved tool result. The server redacted it before it was saved.
function savedOutput(content){
  try{const value=JSON.parse(content),result=value.truncated?value.text:value.result;return result===null||result===undefined?'':cut(typeof result==='string'?result:JSON.stringify(result),1000);}catch{return cut(content,1000);}
}
// ---- saved conversations: what the switcher says about each one ----
const count=(n,one)=>`${n} ${one}${n===1?'':'s'}`;
export function sessionTitle(session){return session?.title||session?.name||'Conversation';}
// Counts come from agent.session.list. An older server does not send them; then they are left out, not shown as 0.
export function sessionFacts(session){
  const at=session?.last_activity??session?.updated_at,facts=[];
  if(Number.isInteger(session?.message_count))facts.push(count(session.message_count,'message'));
  if(Number.isFinite(at))facts.push(`last active ${new Date(at*1000).toLocaleString()}`);
  return facts;
}
// Attempts count too, so the wording does not claim that every call changed something.
export function mutationBadge(session){const n=session?.mutating_tool_call_count;return Number.isInteger(n)&&n>0?count(n,'change call'):'';}
export function sessionOption(session){return [sessionTitle(session),...sessionFacts(session),mutationBadge(session)].filter(Boolean).join(' · ');}
export function exportFilename(record,now=new Date()){return `garage-conversation-${record.id.slice(0,8)}-${now.toISOString().slice(0,10)}.json`;}
export function downloadJSON(filename,value){
  const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'})),link=document.createElement('a');
  link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
}
// ---- what one turn changed ----
export function durationText(ms){return !Number.isFinite(ms)||ms<0?'':ms<1000?`${Math.round(ms)} ms`:`${(ms/1000).toFixed(1)} s`;}
export function changeRow(change){
  const failed=change.status!=='ok',status=failed?`Failed${change.error?': '+change.error:''}`:change.changed===false?'Nothing changed':'OK';
  return {state:failed?'error':'ok',label:change.label||change.tool||'Change',target:change.target||'',status,duration:durationText(change.duration_ms)};
}
// The changes of a message or a done/error event as one log entry, or null when there are none.
function changesEntry(source){
  const changes=(Array.isArray(source?.changes_made)?source.changes_made:[]).filter(change=>change&&typeof change==='object');
  return changes.length?{kind:'changes',changes,summary:source.change_summary||{}}:null;
}
// dsp_revert goes back one step, so only the last turn that touched the DSP can offer it.
export function undoOffer(entries){
  const touched=entry=>entry.summary.dsp_changes>0||entry.changes.some(change=>change.revert_available===true||Number.isInteger(change.dsp_revision));
  const entry=entries.findLast(e=>e.kind==='changes'&&(e.summary.dsp_revert_available===true||touched(e)));if(!entry)return null;
  const change=entry.changes.find(c=>c.revert_available===true);if(entry.summary.dsp_revert_available!==true&&!change)return null;
  return {entry,revision:entry.summary.dsp_revision??change?.dsp_revision??null};
}
function toolError(content){try{return JSON.parse(content).error?.message||'';}catch{return '';}}
// What the log shows, for a saved conversation: messages plus one badge per tool call.
export function conversationEntries(record){
  const entries=[],calls=new Map(),durations=new Map();let changes=null;
  const list=value=>(Array.isArray(value)?value:[]).filter(item=>item&&typeof item==='object');
  for(const run of list(record?.runs))for(const call of list(run.tool_calls))durations.set(call.id,call.duration_ms);
  // The server puts the changes on the last assistant item, which can come before the tool results of a failed run.
  const endTurn=()=>{if(changes)entries.push(changes);changes=null;};
  for(const item of record?.items||[]){
    if(item.role==='user')endTurn();
    if(item.role==='assistant'){changes=changesEntry(item)||changes;for(const call of list(item.tool_calls))calls.set(call.id,call.arguments);}
    if(typeof item.content!=='string')continue;
    if(item.role==='tool'){
      const id=item.tool_call_id;
      entries.push({kind:'tool',id,name:item.name,state:item.ok?'done':'failed',detail:item.ok?'':toolError(item.content),duration:durations.get(id),arguments:calls.get(id),output:item.ok?savedOutput(item.content):''});
    }
    else if(['user','assistant'].includes(item.role)&&item.content.trim())entries.push({kind:item.role,text:item.content,partial:item.partial===true});
  }
  endTurn();return entries;
}
// Adds one stream event to the entries of the running reply.
export function applyEvent(entries,event){
  const last=entries.at(-1);
  if(event.type==='delta'){if(last?.kind==='assistant')last.text+=event.text;else entries.push({kind:'assistant',text:event.text});}
  else if(event.type==='tool_call')entries.push({kind:'tool',id:event.id,name:event.name,summary:event.summary,arguments:event.arguments,state:'running'});
  else if(event.type==='tool_result'){
    const entry=entries.findLast(e=>e.kind==='tool'&&e.id===event.id&&e.state==='running');
    if(entry){entry.state=event.ok?'done':'failed';entry.detail=event.error?.message||'';entry.duration=event.duration_ms;entry.output=event.ok?event.result_summary||'':'';}
  }
  else if(event.type==='done'||event.type==='error'){const changes=changesEntry(event);if(changes)entries.push(changes);}
  return entries;
}
function element(tag,className,text=''){const el=document.createElement(tag);el.className=className;el.textContent=text;return el;}
// undo: null, or {text, button, disabled, onclick} for the one card that offers it.
function changesNode(entry,undo){
  const card=element('div','chat-changes'),failed=entry.changes.filter(change=>change.status!=='ok').length,list=element('ul','chat-change-list');
  card.setAttribute('role','group');card.setAttribute('aria-label','Changes made');
  list.append(...entry.changes.map(change=>{
    const row=changeRow(change),item=element('li','chat-change '+row.state);item.append(element('strong','',row.label));
    for(const [name,text] of [['target',row.target],['status',row.status],['duration',row.duration]])if(text)item.append(element('span','chat-change-'+name,text));
    return item;}));
  card.append(element('p','chat-changes-title',`Changes made · ${entry.changes.length}${failed?` (${failed} failed)`:''}`),list);
  if(undo){
    const row=element('div','chat-undo');
    if(undo.button){const button=element('button','',undo.button);button.type='button';button.disabled=undo.disabled;button.onclick=undo.onclick;row.append(button);}
    row.append(element('span','hint',undo.text));card.append(operatorOnly(row));
  }
  return card;
}
function entryNode(entry,undo=null){
  if(entry.kind==='changes')return changesNode(entry,undo);
  const row=document.createElement('article');row.className='chat-message '+entry.kind;
  const label=document.createElement('strong');label.textContent=entry.kind==='user'?'You':entry.partial?'Agent · stopped early':'Agent';
  const content=document.createElement('p');content.textContent=entry.text;row.append(label,content);return row;
}
// openTools: the ids of the calls whose details are open, so that a redraw does not close them.
function toolNode(entry,openTools){
  const row=element('li','chat-tool '+entry.state),duration=entry.state==='running'?'':durationText(entry.duration);
  row.append(element('span','chat-tool-status',TOOL_STATUS[entry.state]),element('span','chat-tool-label',toolLabel(entry)));
  if(duration)row.append(element('span','chat-tool-duration',duration));
  const parts=[['Arguments',argumentsText(entry.arguments)||entry.summary],['Result',entry.output],['Error',entry.detail]].filter(([,text])=>text);
  if(parts.length){
    const details=element('details','chat-tool-details');details.append(element('summary','','Details'));
    for(const [name,text] of parts)details.append(element('strong','',name),element('pre','',text));
    if(entry.id){details.open=openTools.has(entry.id);details.ontoggle=()=>{if(details.open)openTools.add(entry.id);else openTools.delete(entry.id);};}
    row.append(details);
  }
  return row;
}
// Consecutive tool calls share one timeline; every other entry is one node.
function logNodes(entries,openTools,undoFor=()=>null){
  const nodes=[];let list=null;
  for(const entry of entries){
    if(entry.kind!=='tool'){list=null;nodes.push(entryNode(entry,undoFor(entry)));continue;}
    if(!list){
      const block=element('div','chat-timeline');block.setAttribute('role','group');block.setAttribute('aria-label','Tool activity');
      list=element('ol','chat-timeline-list');block.append(element('p','chat-timeline-title','Tool activity'),list);nodes.push(block);
    }
    list.append(toolNode(entry,openTools));
  }
  return nodes;
}
export class ChatPanel {
  constructor(api,{host,storage=globalThis.localStorage,onUnauthorized=()=>{},onChanged=()=>{},download=downloadJSON}){
    this.api=api;this.host=host;this.storage=storage;this.onUnauthorized=onUnauthorized;this.onChanged=onChanged;this.download=download;this.dspRevision=null;this.undo=null;this.authenticated=false;this.canMutate=false;this.pending=false;this.record=null;this.status=null;this.live=null;this.timer=null;this.context=null;this.contextRead=null;this.audio=null;this.openTools=new Set();
    host.innerHTML='<div class="section-heading hero-heading"><div><p class="eyebrow">YOUR LISTENING ROOM</p><h1>What would you like to work on?</h1><p class="subtitle">Ask the agent to play music, change the sound, or measure and tune the room.</p></div></div><div class="chat-health" id="chat-health" role="group" aria-label="Audio health and safety"></div><div class="chat-policy"><span class="dot amber" id="chat-policy-dot"></span><p id="chat-policy-text"></p></div><div class="chat-shortcuts"><a href="#setup">Set up speakers →</a><a href="#check">Rooms & photos →</a><a href="#calibration">Import measurements →</a></div><div class="card chat-card"><div class="card-heading"><h2>Conversation</h2><button type="button" id="chat-new" class="text-button">New conversation</button></div><div id="chat-messages" class="chat-messages" role="log" aria-label="Saved conversation" aria-live="polite"></div><form id="chat-form"><div class="chat-quick" id="chat-quick" role="group" aria-label="Quick actions"></div><label for="chat-message">Your message</label><textarea id="chat-message" maxlength="8000" rows="3" placeholder="For example: turn the volume down to 30" required></textarea><div class="chat-actions"><button id="chat-save" class="primary" type="submit">Send message</button><button id="chat-reload" type="button">Reload conversation</button><button id="chat-cancel" type="button" hidden>Cancel agent run</button></div><p id="chat-feedback" role="status" class="hint">Unlock to read private conversations.</p></form></div>';
    this.el=id=>host.querySelector('#'+id);
    const state=document.createElement('p');state.id='chat-run-state';state.className='hint';const budget=document.createElement('p');budget.id='chat-budget';budget.className='hint';this.el('chat-messages').before(state);this.el('chat-messages').before(budget);
    this.sessions=[];const label=document.createElement('label');label.textContent='Saved conversation';const select=document.createElement('select');select.id='chat-session';label.append(select);const row=document.createElement('div');row.className='chat-session-row';row.append(label);
    const manage=[['chat-rename','Rename','',()=>this.rename()],['chat-export','Export JSON','',()=>this.exportSession()],['chat-clear','Clear history','danger-button',()=>this.clearHistory()],['chat-delete','Delete conversation','danger-button',()=>this.remove()]]
      .map(([id,text,className,onclick])=>{const button=element('button',className,text);button.id=id;button.type='button';button.onclick=onclick;return button;});
    row.append(...manage);const meta=element('p','hint chat-session-meta');meta.id='chat-session-meta';this.el('chat-messages').before(row);this.el('chat-messages').before(meta);select.onchange=()=>this.load(select.value);
    this.el('chat-form').onsubmit=e=>{e.preventDefault();this.send();};
    this.el('chat-new').onclick=()=>this.create();this.el('chat-reload').onclick=()=>this.refresh();this.el('chat-cancel').onclick=()=>this.cancel();operatorOnly(this.el('chat-form'),this.el('chat-new'),...manage);this.render();
  }
  storedID(){try{return this.storage.getItem(CONVERSATION_KEY);}catch{return null;}}
  remember(id){try{this.storage.setItem(CONVERSATION_KEY,id);}catch{this.feedback('Conversation saved on the server; this browser cannot remember its ID.');}}
  forget(){try{this.storage.removeItem(CONVERSATION_KEY);}catch{}}
  get ai(){return this.status?.inference_enabled===true;}
  get running(){return !!this.live||ACTIVE.includes(this.record?.state);}
  feedback(value){this.el('chat-feedback').textContent=value;}
  // The dashboard rereads the server status regularly; a new key or model shows up without a reload.
  setStatus(status){if(!status||JSON.stringify(status)===JSON.stringify(this.status))return;this.status=status;if(this.authenticated)this.renderState();}
  setAudio(audio){this.audio=audio??null;this.renderHealth();}
  // View-only sessions may not read it, so they keep the defaults. A failure is not worth a message either.
  loadContext(){
    if(!this.authenticated||!this.canMutate)return null;
    return this.contextRead??=(async()=>{
      try{const context=await this.api.operation('agent.context');if(this.authenticated&&context&&typeof context==='object'){this.context=context;this.renderState();}}
      catch{/* the defaults stay */}finally{this.contextRead=null;}
    })();
  }
  // The budget changes with every run, and nothing else rereads the status then.
  async readStatus(){try{const status=await this.api.operation('agent.status');if(this.authenticated)this.setStatus(status);}catch{}}
  setAccess({canMutate}){if(canMutate===this.canMutate)return;this.canMutate=canMutate;this.render();this.readRevision();this.loadContext();}
  setAuthenticated(value){if(value===this.authenticated)return;this.authenticated=value;if(value)this.refresh();else{this.clear();this.el('chat-message').value='';this.render();}}
  clear(){clearTimeout(this.timer);this.live=null;this.record=null;this.sessions=[];this.status=null;this.dspRevision=null;this.undo=null;this.context=null;this.openTools.clear();this.feedback('Dashboard locked. Unlock to retrieve your conversation.');}
  failure(e){this.feedback([e.message,...(e.requirements||[])].join(' '));if(e.status===401)this.onUnauthorized();}
  async action(fn){if(this.pending)return;this.pending=true;this.render();try{await fn();}catch(e){this.failure(e);}finally{if(!this.authenticated)this.clear();this.pending=false;this.render();this.watch();}}
  async refresh(){if(!this.authenticated||this.live)return;this.loadContext();await this.action(async()=>{this.status=await this.api.operation('agent.status');this.sessions=await this.api.operation('agent.session.list');const id=this.record?.id||this.storedID();if(id)this.record=await this.api.operation('agent.session.get',{id});this.feedback(this.record?'Saved conversation retrieved.':'Ready for a new conversation.');});await this.readRevision();}
  async load(id){if(!id||!this.authenticated||this.live)return;await this.action(async()=>{this.record=await this.api.operation('agent.session.get',{id});this.remember(id);this.feedback('Saved conversation retrieved.');});await this.readRevision();}
  async newRecord(){this.record=await this.api.operation('agent.session.create',{name:'Listening room conversation'});this.remember(this.record.id);}
  async create(){if(!this.authenticated||this.live)return;await this.action(async()=>{await this.newRecord();this.feedback('New conversation created. Previous conversations are retained on the server.');await this.readSessions();});}
  // The list carries the counts and times. A failed read keeps the older list; the action itself succeeded.
  async readSessions(){try{const sessions=await this.api.operation('agent.session.list');if(this.authenticated&&Array.isArray(sessions))this.sessions=sessions;}catch{}}
  get manageable(){return !!this.record&&this.authenticated&&this.canMutate&&!this.pending&&!this.running;}
  async rename(){
    const record=this.record;if(!this.manageable)return;
    const answer=globalThis.prompt('New title for this conversation',sessionTitle(record));if(answer===null)return;
    const title=answer.trim();if(title===sessionTitle(record))return;
    if(!title||[...title].length>120){this.feedback('Not renamed. A title needs 1 to 120 characters.');return;}
    await this.action(async()=>{this.record=await this.api.operation('agent.session.rename',{id:record.id,expected_version:record.version,title});this.feedback('Conversation renamed.');await this.readSessions();});
  }
  async clearHistory(){
    const record=this.record;if(!this.manageable)return;
    if(!globalThis.confirm(`Clear the history of “${sessionTitle(record)}”? Its messages and tool log are removed from the server and cannot be restored. The conversation and changes the agent made stay in place.`))return;
    await this.action(async()=>{
      this.record=await this.api.operation('agent.session.clear',{id:record.id,expected_version:record.version});this.undo=null;
      this.sessions=this.sessions.filter(session=>session.id!==record.id);this.feedback('History cleared.');await this.readSessions();
    });
  }
  async exportSession(){
    const record=this.record;if(!this.manageable)return;
    await this.action(async()=>{const saved=await this.api.operation('agent.session.export',{id:record.id});if(!this.authenticated)return;this.download(exportFilename(record),saved);this.feedback('Transcript and tool log exported. Recognized credentials are redacted; the rest is private, so check it before you share it.');});
  }
  offer(){return this.authenticated&&this.canMutate?undoOffer(conversationEntries(this.record)):null;}
  undoKey(offer){return `${this.record.id}/${offer.revision}/${conversationEntries(this.record).filter(entry=>entry.kind==='changes').length}`;}
  // Any later DSP change, also one from another page or client, makes the offer of this conversation stale.
  async readRevision(){
    this.dspRevision=null;if(!this.offer())return;
    try{const status=await this.api.operation('dsp_status');if(this.authenticated)this.dspRevision=status?.revision??null;}catch{/* unknown: revertDsp() checks again */}
    if(this.authenticated)this.render();
  }
  undoView(offer){
    const mine=this.undo?.key===this.undoKey(offer)?this.undo:null;
    if(mine?.done)return {text:mine.text};
    if(offer.revision!==null&&this.dspRevision!==null&&offer.revision!==this.dspRevision)return {text:'The sound settings changed after this, so it cannot be undone from here.'};
    return {button:mine?.working?'Undoing…':'Undo DSP change',disabled:this.pending||this.running,text:mine?.text||'Goes back one step and stops playback.',onclick:()=>this.revertDsp()};
  }
  async revertDsp(){
    const offer=this.offer();if(!offer||this.pending||this.running)return;
    const key=this.undoKey(offer);if(this.undo?.key===key&&this.undo.done)return;
    this.undo={key,working:true};
    await this.action(async()=>{
      try{
        // dsp_revert undoes whatever came last, so make sure that this is still the last change.
        const status=await this.api.operation('dsp_status');this.dspRevision=status?.revision??null;
        if(!this.authenticated)return;
        if(offer.revision!==null&&this.dspRevision!==offer.revision){this.undo=null;this.feedback('Nothing was undone now: the sound settings no longer match this reply.');return;}
        const result=await this.api.operation('dsp_revert',{});
        this.dspRevision=result?.revision??null;const text='DSP change undone. Playback is stopped; press Play to hear it.';
        this.undo={key,done:true,text};this.feedback(text);this.onChanged();
      }catch(e){this.undo={key,text:`Not confirmed: ${[e.message,...(e.requirements||[])].join(' ')}`};throw e;}
    });
  }
  async remove(){
    const record=this.record;if(!this.manageable)return;
    if(!globalThis.confirm(`Delete the conversation “${sessionTitle(record)}”? Its messages are removed from the server and cannot be restored. Changes the agent made stay in place.`))return;
    await this.action(async()=>{
      await this.api.operation('agent.session.delete',{id:record.id,expected_version:record.version});
      this.forget();this.record=null;this.sessions=this.sessions.filter(session=>session.id!==record.id);this.feedback('Conversation deleted.');
      this.sessions=await this.api.operation('agent.session.list');
    });
  }
  async send(){
    const input=this.el('chat-message'),message=input.value.trim();
    if(!message||!this.authenticated||!this.ai||this.pending||this.running)return;
    if(!this.record){await this.action(()=>this.newRecord());if(!this.record)return;}
    const live=this.live={started:false,entries:[{kind:'user',text:message}]},args={...conversationArgs(this.record,message),...(this.context?{timeline:true}:{})}; // a server without agent.context refuses the argument
    input.value='';this.feedback('The agent is working…');this.render();
    let record=null,error=null;
    try{record=await this.api.chat(args,event=>{if(this.live!==live)return;if(event.type==='run_start'){live.started=true;this.renderState();}else{applyEvent(live.entries,event);this.renderLive();}});}
    catch(e){
      error=e;record=e.session||null;
      // The connection may have ended while the run goes on, so read the result; never send twice.
      if(!record&&e.status!==401)record=await this.api.operation('agent.session.get',{id:args.id}).catch(()=>null);
    }
    if(this.live!==live)return; // locked meanwhile
    this.live=null;if(record)this.record=record;
    if(error){if(!record||record.version===args.expected_version)input.value=message;this.failure(error);}
    else this.feedback(this.record.state==='cancelled'?'Agent run cancelled. Changes already made stay in place.':'');
    this.dspRevision=null;this.render();this.watch();await Promise.all([this.readStatus(),this.readSessions(),this.readRevision()]);if(this.authenticated)this.render();
  }
  get canSend(){return this.authenticated&&this.canMutate&&this.ai&&!this.pending&&!this.running;}
  // Sends a starter prompt like a typed message. A draft in the composer comes back afterwards.
  async quickAction(action){
    if(!this.canSend)return;
    const input=this.el('chat-message'),draft=input.value;input.value=action.prompt;await this.send();
    if(draft.trim()&&this.authenticated&&['',action.prompt].includes(input.value))input.value=draft;
  }
  async cancel(){
    if(!this.record||!this.authenticated||!this.running)return;
    const live=this.live;this.feedback('Cancelling…');
    try{const record=await this.api.operation('agent.cancel',{id:this.record.id,expected_version:this.record.version});if(!live&&this.authenticated)this.record=record;}
    catch(e){this.failure(e);}
    if(!live){this.render();this.watch();}
  }
  // A run started elsewhere, or before a reload, has no stream here: read it until it ends.
  watch(){
    clearTimeout(this.timer);if(!this.authenticated||this.live||!ACTIVE.includes(this.record?.state))return;
    this.timer=setTimeout(async()=>{
      const id=this.record?.id;if(!id||this.live||this.pending){this.watch();return;}
      try{const record=await this.api.operation('agent.session.get',{id});if(this.authenticated&&!this.live&&this.record?.id===id&&record.version>=this.record.version){this.record=record;this.render();if(!this.running){this.feedback('Saved conversation retrieved.');this.readStatus();this.readRevision();this.readSessions().then(()=>{if(this.authenticated)this.render();});}}}
      catch(e){if(e.status===401){this.failure(e);return;}}
      this.watch();
    },2000);
  }
  renderHealth(){
    const ready=this.authenticated&&this.ai,audio=audioReadiness(this.authenticated?this.audio:null),rails=guardrailText(this.context);
    const agent=!this.authenticated?'Agent: locked':!this.status?'Agent: not checked':!this.ai?'Agent: not available':this.running?'Agent: working':'Agent: ready';
    const badge=element('span','chat-health-item guardrails',rails.text);if(rails.detail)badge.title=rails.detail;
    this.el('chat-health').replaceChildren(element('span','chat-health-item '+(ready?'ok':'unknown'),agent),element('span','chat-health-item '+audio.state,audio.text),badge);
  }
  renderQuick(){
    const bar=this.el('chat-quick'),actions=quickActions(this.context),disabled=!this.canSend,key=JSON.stringify(actions);
    // Rebuilt only for other actions, so that a status read does not take the keyboard focus away.
    if(this.shownActions!==key){
      this.shownActions=key;
      bar.replaceChildren(...actions.map(action=>{const chip=element('button','chat-chip',action.label);chip.type='button';chip.title=action.prompt;chip.onclick=()=>this.quickAction(action);return chip;}));
    }
    for(const chip of bar.children)chip.disabled=disabled;
  }
  renderState(){
    this.renderHealth();this.renderQuick();
    this.el('chat-policy-text').textContent=!this.authenticated?'Private conversation locked.':agentStatusText(this.status)+(this.ai?' · It makes the changes you ask for directly. The speaker-safety limits always apply.':'');
    this.el('chat-policy-dot').className=this.authenticated&&this.ai?'dot online':'dot amber';
    const state=this.record?.state;
    this.el('chat-run-state').textContent=!this.authenticated?'Private conversation locked':this.running?state==='cancelling'?'Cancelling…':'The agent is working…':state==='cancelled'?'Last run cancelled':state==='interrupted'?'The last run was interrupted by a restart':state==='failed'?`Last run failed: ${this.record.last_error?.message||'unknown error'}`:this.ai?'No active agent run':'Agent replies are not available yet';
    const budget=this.authenticated&&this.ai?budgetText(this.status.budget):'';this.el('chat-budget').textContent=budget;this.el('chat-budget').hidden=!budget;
    const busy=!this.authenticated||this.pending||this.running;
    this.el('chat-session').disabled=!this.authenticated||this.pending||!!this.live;
    for(const id of ['chat-new','chat-reload'])this.el(id).disabled=!this.authenticated||this.pending||!!this.live;
    for(const id of ['chat-save','chat-message'])this.el(id).disabled=busy||!this.ai;
    for(const id of ['chat-rename','chat-export','chat-clear','chat-delete'])this.el(id).disabled=!this.manageable;
    const cancel=this.el('chat-cancel');cancel.hidden=!(this.live?.started||!this.live&&this.running);cancel.disabled=!this.authenticated;
    this.el('chat-save').textContent=this.running?'Agent is working…':'Send message';
  }
  renderLive(){
    const messages=this.el('chat-messages');let box=this.el('chat-live');
    if(!box){box=document.createElement('div');box.id='chat-live';messages.append(box);}
    box.replaceChildren(...logNodes(this.live?.entries||[],this.openTools));messages.scrollTop=messages.scrollHeight;
  }
  render(){
    const select=this.el('chat-session');select.replaceChildren(new Option('Choose a conversation',''));const open=this.authenticated?this.record:null,records=this.authenticated?[...this.sessions]:[];
    // The open record has no counts of its own; its title and messages are newer than the list.
    const known=records.findIndex(r=>r.id===open?.id),shown=open&&{...records[known],id:open.id,title:sessionTitle(open),updated_at:open.updated_at,message_count:conversationItems(open).filter(item=>item.content.trim()).length};
    if(shown){if(known<0)records.unshift(shown);else records[known]=shown;}
    for(const record of records)select.add(new Option(sessionOption(record),record.id));select.value=this.authenticated?this.record?.id||'':'';
    const meta=this.el('chat-session-meta'),badge=mutationBadge(shown);meta.hidden=!shown;meta.replaceChildren(...(shown?[element('span','',sessionFacts(shown).join(' · '))]:[]),...(badge?[element('span','chat-mutations',badge)]:[]));
    const messages=this.el('chat-messages'),entries=conversationEntries(open),offer=this.canMutate?undoOffer(entries):null;
    messages.setAttribute('aria-busy',String(!!this.live)); // announce the finished reply, not every token
    messages.replaceChildren(...logNodes(entries,this.openTools,entry=>offer?.entry===entry?this.undoView(offer):null));
    if(!entries.length&&!this.live){const empty=document.createElement('p');empty.className='empty';empty.textContent=!this.authenticated?'Your private conversation appears after unlocking.':this.ai?`No messages yet. Messages and tool results go to ${this.status.provider}.`:'No messages yet.';messages.append(empty);}
    this.renderLive();this.renderState();
  }
}
