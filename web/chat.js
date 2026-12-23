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
function toolError(content){try{return JSON.parse(content).error?.message||'';}catch{return '';}}
// What the log shows, for a saved conversation: messages plus one badge per tool call.
export function conversationEntries(record){
  const entries=[];
  for(const item of record?.items||[]){
    if(typeof item.content!=='string')continue;
    if(item.role==='tool')entries.push({kind:'tool',name:item.name,state:item.ok?'done':'failed',detail:item.ok?'':toolError(item.content)});
    else if(['user','assistant'].includes(item.role)&&item.content.trim())entries.push({kind:item.role,text:item.content,partial:item.partial===true});
  }
  return entries;
}
// Adds one stream event to the entries of the running reply.
export function applyEvent(entries,event){
  const last=entries.at(-1);
  if(event.type==='delta'){if(last?.kind==='assistant')last.text+=event.text;else entries.push({kind:'assistant',text:event.text});}
  else if(event.type==='tool_call')entries.push({kind:'tool',id:event.id,name:event.name,summary:event.summary,state:'running'});
  else if(event.type==='tool_result'){
    const entry=entries.findLast(e=>e.kind==='tool'&&e.id===event.id&&e.state==='running');
    if(entry){entry.state=event.ok?'done':'failed';entry.detail=event.error?.message||'';}
  }
  return entries;
}
function entryNode(entry){
  if(entry.kind==='tool'){
    const badge=document.createElement('p');badge.className='chat-tool '+entry.state;badge.textContent=toolLabel(entry);if(entry.summary)badge.title=entry.summary;return badge;
  }
  const row=document.createElement('article');row.className='chat-message '+entry.kind;
  const label=document.createElement('strong');label.textContent=entry.kind==='user'?'You':entry.partial?'Agent · stopped early':'Agent';
  const content=document.createElement('p');content.textContent=entry.text;row.append(label,content);return row;
}
export class ChatPanel {
  constructor(api,{host,storage=globalThis.localStorage,onUnauthorized=()=>{}}){
    this.api=api;this.host=host;this.storage=storage;this.onUnauthorized=onUnauthorized;this.authenticated=false;this.canMutate=false;this.pending=false;this.record=null;this.status=null;this.live=null;this.timer=null;
    host.innerHTML='<div class="section-heading hero-heading"><div><p class="eyebrow">YOUR LISTENING ROOM</p><h1>What would you like to work on?</h1><p class="subtitle">Ask the agent to play music, change the sound, or measure and tune the room.</p></div></div><div class="chat-policy"><span class="dot amber" id="chat-policy-dot"></span><p id="chat-policy-text"></p></div><div class="chat-shortcuts"><a href="#setup">Set up speakers →</a><a href="#check">Rooms & photos →</a><a href="#calibration">Import measurements →</a></div><div class="card chat-card"><div class="card-heading"><h2>Conversation</h2><button type="button" id="chat-new" class="text-button">New conversation</button></div><div id="chat-messages" class="chat-messages" role="log" aria-label="Saved conversation" aria-live="polite"></div><form id="chat-form"><label for="chat-message">Your message</label><textarea id="chat-message" maxlength="8000" rows="3" placeholder="For example: turn the volume down to 30" required></textarea><div class="chat-actions"><button id="chat-save" class="primary" type="submit">Send message</button><button id="chat-reload" type="button">Reload conversation</button><button id="chat-cancel" type="button" hidden>Cancel agent run</button></div><p id="chat-feedback" role="status" class="hint">Unlock to read private conversations.</p></form></div>';
    this.el=id=>host.querySelector('#'+id);
    const state=document.createElement('p');state.id='chat-run-state';state.className='hint';const budget=document.createElement('p');budget.id='chat-budget';budget.className='hint';this.el('chat-messages').before(state);this.el('chat-messages').before(budget);
    this.sessions=[];const label=document.createElement('label');label.textContent='Saved conversation';const select=document.createElement('select');select.id='chat-session';label.append(select);const remove=document.createElement('button');remove.id='chat-delete';remove.type='button';remove.className='danger-button';remove.textContent='Delete conversation';remove.onclick=()=>this.remove();const row=document.createElement('div');row.className='chat-session-row';row.append(label,remove);this.el('chat-messages').before(row);select.onchange=()=>this.load(select.value);
    this.el('chat-form').onsubmit=e=>{e.preventDefault();this.send();};
    this.el('chat-new').onclick=()=>this.create();this.el('chat-reload').onclick=()=>this.refresh();this.el('chat-cancel').onclick=()=>this.cancel();operatorOnly(this.el('chat-form'),this.el('chat-new'),remove);this.render();
  }
  storedID(){try{return this.storage.getItem(CONVERSATION_KEY);}catch{return null;}}
  remember(id){try{this.storage.setItem(CONVERSATION_KEY,id);}catch{this.feedback('Conversation saved on the server; this browser cannot remember its ID.');}}
  forget(){try{this.storage.removeItem(CONVERSATION_KEY);}catch{}}
  get ai(){return this.status?.inference_enabled===true;}
  get running(){return !!this.live||ACTIVE.includes(this.record?.state);}
  feedback(value){this.el('chat-feedback').textContent=value;}
  // The dashboard rereads the server status regularly; a new key or model shows up without a reload.
  setStatus(status){if(!status||JSON.stringify(status)===JSON.stringify(this.status))return;this.status=status;if(this.authenticated)this.renderState();}
  // The budget changes with every run, and nothing else rereads the status then.
  async readStatus(){try{const status=await this.api.operation('agent.status');if(this.authenticated)this.setStatus(status);}catch{}}
  setAccess({canMutate}){if(canMutate===this.canMutate)return;this.canMutate=canMutate;this.renderState();}
  setAuthenticated(value){if(value===this.authenticated)return;this.authenticated=value;if(value)this.refresh();else{this.clear();this.el('chat-message').value='';this.render();}}
  clear(){clearTimeout(this.timer);this.live=null;this.record=null;this.sessions=[];this.status=null;this.feedback('Dashboard locked. Unlock to retrieve your conversation.');}
  failure(e){this.feedback([e.message,...(e.requirements||[])].join(' '));if(e.status===401)this.onUnauthorized();}
  async action(fn){if(this.pending)return;this.pending=true;this.render();try{await fn();}catch(e){this.failure(e);}finally{if(!this.authenticated)this.clear();this.pending=false;this.render();this.watch();}}
  async refresh(){if(!this.authenticated||this.live)return;await this.action(async()=>{this.status=await this.api.operation('agent.status');this.sessions=await this.api.operation('agent.session.list');const id=this.record?.id||this.storedID();if(id)this.record=await this.api.operation('agent.session.get',{id});this.feedback(this.record?'Saved conversation retrieved.':'Ready for a new conversation.');});}
  async load(id){if(!id||!this.authenticated||this.live)return;await this.action(async()=>{this.record=await this.api.operation('agent.session.get',{id});this.remember(id);this.feedback('Saved conversation retrieved.');});}
  async newRecord(){this.record=await this.api.operation('agent.session.create',{name:'Listening room conversation'});this.remember(this.record.id);}
  async create(){if(!this.authenticated||this.live)return;await this.action(async()=>{await this.newRecord();this.feedback('New conversation created. Previous conversations are retained on the server.');});}
  async remove(){
    const record=this.record;if(!record||!this.authenticated||!this.canMutate||this.pending||this.running)return;
    if(!globalThis.confirm(`Delete the conversation “${record.name}”? Its messages are removed from the server and cannot be restored. Changes the agent made stay in place.`))return;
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
    const live=this.live={started:false,entries:[{kind:'user',text:message}]},args=conversationArgs(this.record,message);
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
    this.render();this.watch();await this.readStatus();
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
      try{const record=await this.api.operation('agent.session.get',{id});if(this.authenticated&&!this.live&&this.record?.id===id&&record.version>=this.record.version){this.record=record;this.render();if(!this.running){this.feedback('Saved conversation retrieved.');this.readStatus();}}}
      catch(e){if(e.status===401){this.failure(e);return;}}
      this.watch();
    },2000);
  }
  renderState(){
    this.el('chat-policy-text').textContent=!this.authenticated?'Private conversation locked.':agentStatusText(this.status)+(this.ai?' · It makes the changes you ask for directly. The speaker-safety limits always apply.':'');
    this.el('chat-policy-dot').className=this.authenticated&&this.ai?'dot online':'dot amber';
    const state=this.record?.state;
    this.el('chat-run-state').textContent=!this.authenticated?'Private conversation locked':this.running?state==='cancelling'?'Cancelling…':'The agent is working…':state==='cancelled'?'Last run cancelled':state==='interrupted'?'The last run was interrupted by a restart':state==='failed'?`Last run failed: ${this.record.last_error?.message||'unknown error'}`:this.ai?'No active agent run':'Agent replies are not available yet';
    const budget=this.authenticated&&this.ai?budgetText(this.status.budget):'';this.el('chat-budget').textContent=budget;this.el('chat-budget').hidden=!budget;
    const busy=!this.authenticated||this.pending||this.running;
    this.el('chat-session').disabled=!this.authenticated||this.pending||!!this.live;
    for(const id of ['chat-new','chat-reload'])this.el(id).disabled=!this.authenticated||this.pending||!!this.live;
    for(const id of ['chat-save','chat-message'])this.el(id).disabled=busy||!this.ai;
    this.el('chat-delete').disabled=busy||!this.record||!this.canMutate;
    const cancel=this.el('chat-cancel');cancel.hidden=!(this.live?.started||!this.live&&this.running);cancel.disabled=!this.authenticated;
    this.el('chat-save').textContent=this.running?'Agent is working…':'Send message';
  }
  renderLive(){
    const messages=this.el('chat-messages');let box=this.el('chat-live');
    if(!box){box=document.createElement('div');box.id='chat-live';messages.append(box);}
    box.replaceChildren(...(this.live?.entries||[]).map(entryNode));messages.scrollTop=messages.scrollHeight;
  }
  render(){
    const select=this.el('chat-session');select.replaceChildren(new Option('Choose a conversation',''));const records=this.authenticated?[...this.sessions]:[];if(this.authenticated&&this.record&&!records.some(r=>r.id===this.record.id))records.unshift(this.record);for(const record of records)select.add(new Option(`${record.name} · ${new Date(record.updated_at*1000).toLocaleString()}`,record.id));select.value=this.authenticated?this.record?.id||'':'';
    const messages=this.el('chat-messages'),entries=conversationEntries(this.authenticated?this.record:null);
    messages.setAttribute('aria-busy',String(!!this.live)); // announce the finished reply, not every token
    messages.replaceChildren(...entries.map(entryNode));
    if(!entries.length&&!this.live){const empty=document.createElement('p');empty.className='empty';empty.textContent=!this.authenticated?'Your private conversation appears after unlocking.':this.ai?`No messages yet. Messages and tool results go to ${this.status.provider}.`:'No messages yet.';messages.append(empty);}
    this.renderLive();this.renderState();
  }
}
