// Listening presets and the one-step A/B switch on the Listen page. The server names the active and
// the previous sound (dsp_status "tone") and decides every change; nothing here starts playback.
import {operatorOnly,VIEWER_NOTE} from './access.js';
import {refusalText,REFUSALS} from './audio-config.js';
const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
export const FLAT={id:'flat',name:'Reference / Flat'};
export const COMPARE_NOTE='Switching stops playback; press Play in Spotify again. Levels are not loudness-matched.';
const PLAY_AGAIN='Playback is stopped; press Play in Spotify again.';
// The active or previous sound in words. A correction that is no built-in preset is the owner's own.
export function toneLabel(id,presets=[]){
  if(typeof id!=='string')return 'Not reported';
  if(id==='custom')return 'Your correction';
  return presets.find(preset=>preset.id===id)?.name||(id===FLAT.id?FLAT.name:'Built-in preset');
}
export function groupPresets(presets){
  const list=(Array.isArray(presets)?presets:[]).filter(preset=>preset&&typeof preset.id==='string'&&typeof preset.name==='string');
  return {builtin:list.filter(preset=>preset.kind==='builtin'),saved:list.filter(preset=>preset.kind==='saved')};
}
const SHELVES=new Map([['Highshelf','High shelf '],['Lowshelf','Low shelf ']]);
// One row per filter, as text: speakers, frequency (after the kind of shelf, if it is one), Q, gain.
export function filterRows(preset){
  const rows=(label,filters)=>(Array.isArray(filters)?filters:[]).map(eq=>[label,`${SHELVES.get(eq.type)||''}${eq.freq} Hz`,String(eq.q),`${String(eq.gain).replace('-','−')} dB`]);
  return [...rows('Mains',preset?.filters?.mains),...rows('Subwoofer',preset?.filters?.sub)];
}
// For a view-only session, which may read audio.config.get but not dsp_status.
export function correctionSummary(state){
  const configuration=state?.configuration_readback_available===false?null:state?.configuration;
  if(!configuration)return 'Correction: not reported';
  const count=Object.values(configuration.correction||{}).reduce((sum,filters)=>sum+(Array.isArray(filters)?filters.length:0),0);
  return count?`Correction: ${count} filter${count===1?'':'s'}`:'Correction: none';
}
// Why no preset can be applied now, or null.
export function blockedReason(dsp,phase='idle'){
  if(!dsp?.tone)return 'The active sound is not reported.';
  if(phase!=='idle')return 'Changing the sound…';
  if(dsp.trial)return REFUSALS.trial_pending;
  if(dsp.direct_changes?.available!==true)return dsp.direct_changes?.blocked_by||'Direct changes are not available on this server.';
  return null;
}
export function compareView(dsp,presets=[],phase='idle'){
  const tone=dsp?.tone,previous=tone?.previous??null;
  const reason=blockedReason(dsp,phase)||(previous===null?'Nothing to compare yet. Choose another sound first.':
    tone.tone_only!==true?'The previous setup differs in more than its correction, so this is not a sound comparison. Open Tune to go back.':null);
  return {a:previous===null?'none yet':toneLabel(previous,presets),b:toneLabel(tone?.active,presets),enabled:reason===null,reason};
}
// The question to answer before a preset replaces a correction that is not a built-in one, or drops it
// from the single previous step the server keeps; null: just apply. No preset is a way back to 'custom'
// (only Switch is), and choose() has already left out the built-in preset that is active.
export function confirmation(dsp,preset){
  if(dsp?.tone?.active!=='custom')return dsp?.tone?.previous!=='custom'?null:
    `Your correction will no longer be one step away: after this change, Switch cannot bring it back.${preset?.kind==='saved'?' This also changes levels, delays and crossover.':''}`;
  return preset?.kind==='saved'?'This replaces your measured correction, and levels, delays and crossover with it. Tune can bring the current setup back one step.':
    'This replaces your measured correction; Switch brings it back one step.';
}
export class TonePanel {
  constructor(api,{host,onChanged=()=>{},onUnauthorized=()=>{}}) {
    this.api=api;this.onChanged=onChanged;this.onUnauthorized=onUnauthorized;
    this.reset();this.authenticated=false;this.operator=false;
    host.className='tone-panel';host.id='tone';host.setAttribute('aria-labelledby','tone-title');this.el=host;
    const heading=node('div'),title=node('h2','Sound');heading.className='card-heading';title.id='tone-title';
    this.pill=node('span');this.pill.className='badge tone-active';heading.append(title,this.pill);
    this.controls=node('div');this.row=node('div');this.savedGroup=node('div');this.savedGroup.className='tone-saved';this.saved=node('div');
    for(const [row,label] of [[this.row,'Listening presets'],[this.saved,'Saved profiles']]){row.className='tone-presets';row.setAttribute('role','group');row.setAttribute('aria-label',label);}
    const savedNote=node('p','Saved profiles · also changes levels, delays and crossover');savedNote.className='hint';this.savedGroup.append(savedNote,this.saved);
    this.confirm=node('div');this.confirm.className='tone-confirm';this.confirm.setAttribute('role','group');this.confirm.setAttribute('aria-label','Replace your correction?');
    this.question=node('p');this.accept=node('button','Replace');this.accept.type='button';this.accept.className='primary';this.dismiss=node('button','Keep my correction');this.dismiss.type='button';
    this.accept.onclick=()=>this.apply(this.confirming);
    this.dismiss.onclick=()=>{this.confirming=null;this.selected=null;this.render();};this.confirm.append(this.question,this.accept,this.dismiss);
    this.summary=node('p');this.summary.className='tone-summary';
    this.details=node('details');this.table=node('table');this.details.append(node('summary','Filters in this preset'),this.table);
    const compare=node('div');compare.className='tone-compare';this.pair=node('p');
    this.swap=node('button','Switch to A');this.swap.type='button';this.swap.id='tone-switch';this.swap.setAttribute('aria-describedby','tone-switch-reason');this.swap.onclick=()=>this.switchBack();compare.append(this.pair,this.swap);
    this.reason=node('p');this.reason.className='hint';this.reason.id='tone-switch-reason';
    const note=node('p',COMPARE_NOTE);note.className='hint';
    this.feedback=node('p');this.feedback.className='tone-feedback';this.feedback.setAttribute('role','status');
    this.controls.append(this.row,this.savedGroup,this.confirm,this.summary,this.details,compare,this.reason,note,this.feedback);operatorOnly(this.controls);
    this.viewer=node('div');this.viewerText=node('p');const unlock=node('p',VIEWER_NOTE);unlock.className='hint';this.viewer.append(this.viewerText,unlock);
    host.append(heading,this.controls,this.viewer);this.render();
  }
  reset(){this.state=null;this.dsp=null;this.presets=[];this.selected=null;this.confirming=null;this.phase='idle';this.seen=null;this.reading=false;this.retry=false;this.message='';this.readError='';this.tableKey=null;this.generation=(this.generation||0)+1;}
  setAccess({authenticated,canMutate}){
    const operator=authenticated&&canMutate===true;
    if(authenticated===this.authenticated&&operator===this.operator)return;
    this.reset();this.authenticated=authenticated;this.operator=operator;this.render();
    if(operator)this.refresh();
  }
  // Every audio.config.get result the page reads. A new revision or trial, also one made by an agent
  // or another browser, means the named sounds must be read again.
  // So does a failed read: the next poll repeats it, but never beside one that is still running.
  setState(state){
    this.state=state;
    if(!this.operator){this.render();return;}
    const seen=state?JSON.stringify([state.revision,state.trial?.proposal_id??null]):null;
    if(seen===null||this.phase!=='idle'||(seen===this.seen&&(!this.retry||this.reading)))return;
    this.seen=seen;return this.refresh();
  }
  async refresh(){
    const generation=this.generation,read=this.read=(this.read||0)+1;this.reading=true;
    const [status,list]=await Promise.allSettled([this.api.operation('dsp_status'),this.api.operation('audio_preset_list')]);
    if(generation!==this.generation||read!==this.read)return;
    this.reading=false;this.retry=[status,list].some(result=>result.status==='rejected');
    if([status,list].some(result=>result.reason?.status===401)){await this.onUnauthorized();return;}
    this.dsp=status.status==='fulfilled'?status.value:null;
    if(list.status==='fulfilled')this.presets=Array.isArray(list.value?.presets)?list.value.presets:[];
    const failed=[status,list].find(result=>result.status==='rejected');
    this.readError=failed?refusalText(failed.reason):'';
    this.render();
  }
  choose(preset){
    this.selected=preset.id;this.message='';
    if(preset.kind==='builtin'&&preset.id===this.dsp?.tone?.active){this.confirming=null;this.render();return;}
    if(confirmation(this.dsp,preset)){this.confirming=preset;this.render();this.accept.focus?.();return;}
    return this.apply(preset);
  }
  apply(preset){
    return this.change('audio_preset_apply',{preset:preset.id},result=>[result.changed===false?`${preset.name} is already active. Nothing changed.`:`${preset.name} is set. ${PLAY_AGAIN}`,...(result.notes||[]).map(note=>`Note: ${note}.`)].join(' '));
  }
  switchBack(){
    const name=compareView(this.dsp,this.presets).a;this.selected=null;
    return this.change('audio_ab_compare',{action:'swap'},()=>`${name} is set. ${PLAY_AGAIN}`);
  }
  async change(operation,args,describe){
    if(this.phase!=='idle'||!this.operator)return;
    const generation=this.generation,focused=globalThis.document?.activeElement;this.phase='applying';this.confirming=null;this.message='Changing the sound…';this.render();
    let error=null;
    try{const result=await this.api.operation(operation,args);if(generation===this.generation)this.message=describe(result);}
    catch(e){error=e;}
    if(generation!==this.generation)return;
    if(error?.status===401){await this.onUnauthorized();return;}
    if(error)this.message=refusalText(error);
    this.selected=null;
    await this.refresh();
    if(generation!==this.generation)return;
    this.phase='idle';this.render();
    // Disabling the pressed button dropped the keyboard focus; give it back unless it moved on.
    if(focused&&document.activeElement===document.body&&this.el.contains(focused))focused.focus({preventScroll:true});
    if(!error)this.onChanged();
  }
  drawPresets(row,presets,blocked){
    const key=JSON.stringify(presets.map(({id,name})=>[id,name]));
    if(row.dataset.key!==key){
      row.dataset.key=key;
      row.replaceChildren(...presets.map(preset=>{const button=node('button',preset.name);button.type='button';button.value=preset.id;button.onclick=()=>this.choose(this.presets.find(item=>item.id===preset.id)||preset);return button;}));
    }
    for(const button of row.children){button.disabled=blocked;button.setAttribute('aria-pressed',String(button.value===this.dsp?.tone?.active));}
  }
  render(){
    this.el.hidden=!this.authenticated;this.controls.hidden=!this.operator;this.viewer.hidden=!this.authenticated||this.operator;
    this.viewerText.textContent=correctionSummary(this.state);
    this.pill.hidden=!this.operator;this.pill.textContent=toneLabel(this.dsp?.tone?.active,this.presets);
    if(!this.operator)return;
    const groups=groupPresets(this.presets),blocked=blockedReason(this.dsp,this.phase);
    this.drawPresets(this.row,groups.builtin,blocked!==null);this.drawPresets(this.saved,groups.saved,blocked!==null);this.savedGroup.hidden=!groups.saved.length;
    this.confirm.hidden=!this.confirming;this.question.textContent=this.confirming?confirmation(this.dsp,this.confirming)||`Replace the current sound with ${this.confirming.name}?`:'';
    this.accept.disabled=blocked!==null;
    const shown=this.presets.find(preset=>preset.id===(this.selected??this.dsp?.tone?.active)),rows=filterRows(shown);
    this.summary.textContent=shown?shown.kind==='saved'?`${shown.name}: a saved profile with its own levels, delays and crossover.`:`${shown.name}: ${shown.summary}.`:this.dsp?.tone?.active==='custom'?`${correctionSummary(this.dsp)}, not one of the built-in presets.`:'';
    this.details.hidden=!rows.length;this.drawTable(rows);
    const compare=compareView(this.dsp,this.presets,this.phase);
    this.pair.textContent=`A: ${compare.a} ⇄ B: ${compare.b}`;this.swap.disabled=!compare.enabled;
    this.reason.textContent=compare.reason||'';this.reason.hidden=!compare.reason;
    const message=[this.message,this.readError].filter(Boolean).join(' ');if(this.feedback.textContent!==message)this.feedback.textContent=message;
  }
  drawTable(rows){
    const key=JSON.stringify(rows);if(key===this.tableKey)return;this.tableKey=key;
    const line=(tag,cells)=>{const row=node('tr');row.append(...cells.map(text=>{const cell=node(tag,text);if(tag==='th')cell.setAttribute('scope','col');return cell;}));return row;};
    const head=node('thead'),body=node('tbody');head.append(line('th',['Speakers','Frequency','Q','Gain']));body.append(...rows.map(cells=>line('td',cells)));
    this.table.replaceChildren(head,body);
  }
}
