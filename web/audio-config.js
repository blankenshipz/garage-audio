// Shared UI/MCP/agent operations. A button is NOT hardware authorization.
import {operatorOnly} from './access.js';
const node=(tag,text)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;return el;};
// Mirrors garage_audio/audio_config.py EQ_LIMITS (tests/audio_config_protection.py keeps them equal).
// The worker is the authority; these only label the form. Gain maximum 0: no boost can be expressed.
export const EQ_LIMITS={max_filters:6,gain:[-12,0],q:[0.5,10],freq:[20,1000],sub_freq_max:300};
export const OPTIONAL_KEYS=['correction','crossover','sub_alignment','mains_delay_ms'];
const SUB_ONLY=['crossover','sub_alignment','mains_delay_ms'];
// Form fields plus the optional keys of the accepted configuration, so changing routing
// from the form never silently drops an accepted correction, crossover or alignment.
// Sub-only keys (and sub correction filters) are dropped when the new layout has no sub.
export function buildConfiguration(values,current){
  const stereo=values.layout==='stereo',configuration={};
  for(const key of ['layout','left','right','sub','crossover_hz','headroom_db'])configuration[key]=key==='layout'?values.layout:key==='sub'&&stereo?null:Number(values[key]);
  for(const key of OPTIONAL_KEYS){
    if(current?.[key]===undefined||stereo&&SUB_ONLY.includes(key))continue;
    configuration[key]=JSON.parse(JSON.stringify(current[key]));
    if(key==='correction'&&stereo)configuration[key].sub=[];
  }
  return configuration;
}
// ---- Role-based configuration ("schema": 2): 2.2 and bi-amp ----
// Mirrors LAYOUTS, BIAMP_CROSSOVER_LIMITS and CROSSOVER_TYPES in garage_audio/audio_config.py
// (web/tests/audio-config.test.js keeps them equal). Role order is routing order. The worker re-checks everything.
export const LAYOUT_ROLES={
  '2.0':['main_left','main_right'],
  '2.1':['main_left','main_right','sub_1'],
  '2.2':['main_left','main_right','sub_1','sub_2'],
  'bi-amp':['high_left','high_right','low_left','low_right']};
export const BIAMP_LIMITS={tweeter_highpass_hz:[800,8000],woofer_lowpass_hz:[400,8000]};
export const CROSSOVER_TYPES=['LR4','BW2','BW4'];
// Highest output number, MAX_CHANNELS in the worker. The device policy's own channel count is checked there.
export const MAX_OUTPUT=32;
const LAYOUT_ALIASES={stereo:'2.0','powered-sub-2.1':'2.1'};
// `value` is what the form submits: the two older layouts keep their names, so buildConfiguration still serves them.
const LAYOUT_OPTIONS=[['stereo','Stereo fullrange'],['powered-sub-2.1','Stereo + powered sub (2.1)'],['2.2','Stereo + two powered subs (2.2)'],['bi-amp','Bi-amp: separate tweeter and woofer outputs']];
const canonicalLayout=layout=>Object.hasOwn(LAYOUT_ALIASES,layout)?LAYOUT_ALIASES[layout]:layout;
// The same outputs can be wired as 2.2 or bi-amp, so a layout the device policy declares cannot be changed here.
export function layoutChoices(state){
  const declared=state?.policy_layout??null;
  return LAYOUT_OPTIONS.map(([value,label])=>{
    const layout=canonicalLayout(value),disabled=declared!==null&&layout!==declared;
    return {value,layout,label,disabled,reason:disabled?`the device policy declares ${declared}`:null};
  });
}
// Input refused before any request is sent. `field` names the form value, `code` the kind of problem.
export class ConfigurationInputError extends Error {
  constructor(code,field,message){super(message);this.name='ConfigurationInputError';this.code=code;this.field=field;}
}
const blank=value=>value===undefined||value===null||typeof value==='string'&&!value.trim();
const DECIMAL=/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i;
// Number('') is 0 and Number(true) is 1: only a finite number or a decimal string counts as one here.
function numberIn(value,[low,high],field,title){
  if(blank(value))throw new ConfigurationInputError('required',field,`${title} is required.`);
  const number=typeof value==='number'?value:typeof value==='string'&&DECIMAL.test(value.trim())?Number(value):NaN;
  if(!Number.isFinite(number))throw new ConfigurationInputError('not_a_number',field,`${title} must be a number.`);
  // Negated on purpose: an unusable limit (NaN) refuses instead of accepting everything.
  if(!(number>=low&&number<=high))throw new ConfigurationInputError('out_of_range',field,`${title} must be ${low} to ${high}.`);
  return number;
}
// The lowest tweeter corner the form accepts: the built-in floor, raised (never lowered) by the root policy.
export const tweeterFloor=protection=>Math.max(BIAMP_LIMITS.tweeter_highpass_hz[0],protection?.tweeter_highpass_hz??BIAMP_LIMITS.tweeter_highpass_hz[0]);
const copyOf=value=>JSON.parse(JSON.stringify(value));
// values: {layout, outputs:{role: number}, headroom_db, crossover_hz, sub_feed} plus, for bi-amp,
// {tweeter_highpass_hz, woofer_lowpass_hz, crossover_type}. The tweeter corner is required and never
// filled in from a default, the current configuration or the policy: a wrong one can destroy a tweeter.
// Other blank optional values are left out, so the worker's own documented default applies.
export function buildRoleConfiguration(values,current,protection){
  const layout=canonicalLayout(values.layout);
  if(!Object.hasOwn(LAYOUT_ROLES,layout))throw new ConfigurationInputError('unknown_layout','layout','Choose a speaker layout.');
  const outputs={};
  for(const role of LAYOUT_ROLES[layout]){
    const title=`Output for ${role.replaceAll('_',' ')}`,output=numberIn(values.outputs?.[role],[1,MAX_OUTPUT],role,title);
    if(!Number.isInteger(output))throw new ConfigurationInputError('not_an_integer',role,`${title} must be a whole number.`);
    if(Object.values(outputs).includes(output))throw new ConfigurationInputError('duplicate_output',role,`${title} is already used by another speaker.`);
    outputs[role]=output;
  }
  const configuration={schema:2,layout,outputs,headroom_db:numberIn(values.headroom_db,[-60,-6],'headroom_db','Headroom (dB)')};
  const sameRouting=current?.layout===layout&&!!current.outputs&&LAYOUT_ROLES[layout].every(role=>current.outputs[role]===outputs[role]);
  if(layout==='bi-amp'){
    const crossover={tweeter_highpass_hz:numberIn(values.tweeter_highpass_hz,[tweeterFloor(protection),BIAMP_LIMITS.tweeter_highpass_hz[1]],'tweeter_highpass_hz','Tweeter high-pass (Hz)')};
    if(!blank(values.woofer_lowpass_hz))crossover.woofer_lowpass_hz=numberIn(values.woofer_lowpass_hz,BIAMP_LIMITS.woofer_lowpass_hz,'woofer_lowpass_hz','Woofer low-pass (Hz)');
    if(!blank(values.crossover_type)){
      if(!CROSSOVER_TYPES.includes(values.crossover_type))throw new ConfigurationInputError('unknown_choice','crossover_type',`Crossover type must be one of ${CROSSOVER_TYPES.join(', ')}.`);
      crossover.type=values.crossover_type;
    }
    configuration.crossover=crossover;
  } else if(layout!=='2.0'){
    if(!blank(values.crossover_hz))configuration.crossover_hz=numberIn(values.crossover_hz,[40,160],'crossover_hz','Crossover (Hz)');
    if(!blank(values.sub_feed)){
      if(!(layout==='2.2'?['mono','stereo']:['mono']).includes(values.sub_feed))throw new ConfigurationInputError('unknown_choice','sub_feed','This sub feed is not available for this layout.');
      configuration.sub_feed=values.sub_feed;
    }
    // An accepted split crossover overrides crossover_hz in the worker. Keep it while that field is
    // untouched; drop it when the user edits the corner, or the edit would have no effect.
    // Both corners missing also counts as untouched, so the undefined===undefined match is intended.
    if(sameRouting&&current.crossover&&configuration.crossover_hz===current.crossover_hz)configuration.crossover=copyOf(current.crossover);
  }
  // Alignment and correction were measured for one speaker on one output; they do not survive a reroute.
  if(sameRouting)for(const key of ['alignment','correction'])if(current[key]!==undefined)configuration[key]=copyOf(current[key]);
  return configuration;
}
// Names of the accepted settings that `next` no longer has. The form cannot enter these again, so it says so.
export function removedSettings(next,current){
  const lost=(current?.correction?Object.keys(current.correction):[]).filter(name=>current.correction[name]?.length&&!next?.correction?.[name]?.length),names=[];
  if(lost.length)names.push(next?.correction?`${lost.join(' and ').replaceAll('_',' ')} correction`:'correction');
  for(const [key,name] of [['alignment','alignment'],['sub_alignment','sub alignment'],['mains_delay_ms','mains delay']])if(current?.[key]!==undefined&&next?.[key]===undefined)names.push(name);
  // A bi-amp crossover has form fields of its own; the split mains/sub one does not.
  if(current?.crossover&&current.layout!=='bi-amp'&&(!next?.crossover||next.layout==='bi-amp'))names.push('split crossover');
  return names;
}
const listText=names=>names.length<2?names.join(''):`${names.slice(0,-1).join(', ')} and ${names.at(-1)}`;
// Whether the worker takes audio.config.apply_direct now. Same policy rule as do_dsp_status in
// garage_audio/control_bridge.py, plus the pending trial that makes the worker refuse every apply.
export function directApplyAvailable(state){
  if(state?.binding?.kind!=='hardware'||state.trial||state.tuning_policy_status==='invalid')return false;
  return state.tuning_policy_status==='absent'||state.hardware_apply_available===true;
}
export function formatValue(value){return value===null||value===undefined?'none':typeof value==='object'?JSON.stringify(value):String(value);}
export const limitsText=()=>`Correction is cut-only: at most ${EQ_LIMITS.max_filters} filters per channel, gain ${EQ_LIMITS.gain[0]} to ${EQ_LIMITS.gain[1]} dB, Q ${EQ_LIMITS.q[0]} to ${EQ_LIMITS.q[1]}, ${EQ_LIMITS.freq[0]} to ${EQ_LIMITS.freq[1]} Hz (sub up to ${EQ_LIMITS.sub_freq_max} Hz). A protection limiter is always the last stage on every routed output.`;
// ---- Tuning: what the device worker will accept, what waits for a human, what is on trial ----
// Display and two requests (confirm, revert). The worker decides everything from two root-owned
// inputs this page cannot write: the tuning policy and the approval records. There is no approve
// button here on purpose: a human approves in a host shell, as root.
export const APPROVE_SCRIPT='sudo scripts/approve-audio-change';
const PROPOSAL_ID=/^[0-9a-f]{64}$/;
// Only a well-formed id is ever turned into a command line for a root shell.
export const approveCommand=id=>PROPOSAL_ID.test(String(id))?`${APPROVE_SCRIPT} apply ${id}`:null;
export function formatRemaining(seconds){
  const total=Math.max(0,Math.ceil(Number(seconds)||0));
  return `${Math.floor(total/60)}:${String(total%60).padStart(2,'0')}`;
}
const hz=value=>value===null||value===undefined?'none':`${value} Hz`;
export function protectionLines(protection){
  if(!protection)return [['Protection','Unknown: the tuning policy is unusable, so Play is refused until root fixes it.']];
  return [
    ['Output limiter',`${protection.limiter_db} dBFS, ${protection.soft_clip?'soft':'hard'} clip, last stage on every routed output. It is a clipper, not a look-ahead limiter: it distorts on overs.`],
    ['Mains protection high-pass',hz(protection.mains_highpass_hz)],
    ['Sub subsonic high-pass',hz(protection.sub_highpass_hz)]];
}
export function policyLines(state){
  const status=state?.tuning_policy_status,off='disabled by root policy';
  if(status==='not_applicable')return [['Root tuning policy','Not read on this FILE binding. Nothing here reaches speakers.']];
  if(status==='invalid')return [['Root tuning policy','Unusable (wrong owner, mode or content). Hardware apply and measurement are disabled and Play is refused (tuning_policy_invalid) until root fixes the file.']];
  if(status!=='absent'&&status!=='present')return [['Root tuning policy','Not reported by this worker. Nothing is assumed to be enabled.']];
  // Without a file the worker takes the direct operations and refuses the approval-record ones.
  if(status==='absent')return [
    ['Root tuning policy','No policy file: default protection applies.'],
    ['Hardware apply (cut-only)','direct apply allowed; applying with an approval record needs a policy file'],
    ['Worker-run measurement','direct measurement allowed; measuring with an approval record needs a policy file']];
  return [
    ['Root tuning policy','Present.'],
    ['Hardware apply (cut-only)',state.hardware_apply_available===true?'enabled':off],
    ['Worker-run measurement',state.measurement_available===true?'enabled':off]];
}
const diffRows=diff=>Object.entries(diff&&typeof diff==='object'?diff:{}).map(([key,value])=>[key.replaceAll('_',' '),`${formatValue(value?.before)} → ${formatValue(value?.after)}`]);
// Pure view model of an audio.config.get result; the panel below only draws it.
export function tuningView(state){
  if(!state||state.configuration_readback_available===false)return {available:false,policy:[],protection:[],pending:[],trial:null,revertible:null,applyAvailable:false};
  // The worker refuses the approval path unless the policy file says hardware_apply: true, so no command is shown then.
  const rootHeld=state.approval_requirement==='root-held-record',recordUsable=rootHeld&&state.hardware_apply_available===true,trial=state.trial&&typeof state.trial==='object'?state.trial:null;
  const pending=(Array.isArray(state.pending)?state.pending:[]).filter(item=>item&&typeof item.proposal_id==='string').map(item=>({proposal_id:item.proposal_id,rows:diffRows(item.diff),command:recordUsable?approveCommand(item.proposal_id):null}));
  return {available:true,policy:policyLines(state),protection:protectionLines(state.protection),pending,approvalOff:rootHeld&&!recordUsable,
    trial:trial?{proposal_id:String(trial.proposal_id),seconds:Number(trial.seconds_remaining)||0}:null,
    // After a confirm the worker still allows one approval-free step back to the earlier configuration.
    revertible:!trial&&rootHeld&&state.previous&&typeof state.proposal_id==='string'?state.proposal_id:null,
    applyAvailable:recordUsable&&!trial};
}
// Texts for the codes of audio_public.py REJECTION_PATTERNS (worker texts that contain numbers).
// web/tests/tuning.test.js checks these and REFUSALS against both Python tables.
const PATTERN_REFUSALS={
  measurement_interval:'The last measurement ended only a moment ago. Wait a few seconds, then try again.',
  level_above_cap:'The requested test level is above the allowed maximum: -12 dBFS for a measurement, -20 dBFS for speaker identification, less if an approval record sets a lower one. Choose a lower level.',
  layout_unconfigured:'The active configuration does not match the outputs in the root-owned device policy, as before the first setup, so nothing may play. Enter the layout and outputs in Tune and apply them, then try again.'};
// Whitelisted worker refusal codes (garage_audio/audio_public.py REJECTION_REASONS) in plain words.
export const REFUSALS={
  ...PATTERN_REFUSALS,
  approval_required:'The worker found no valid approval record for this exact proposal. A human runs the command shown in Tuning in a host shell; nothing in this page can approve.',
  hardware_apply_disabled:'Hardware apply is disabled by the root tuning policy.',
  measurement_disabled:'Worker-run measurement is disabled by the root tuning policy.',
  tuning_policy_invalid:'The root tuning policy file is unusable; root must fix it.',
  trial_pending:'A configuration trial is pending. Confirm or revert it first.',
  no_trial_pending:'No trial is pending for this proposal.',
  trial_expired:'The trial expired and the worker already reverted to the earlier configuration.',
  nothing_to_revert:'There is nothing to revert for this proposal.',
  stale_proposal:'The proposal is stale: the accepted configuration changed. Propose again.',
  unknown_proposal:'The worker no longer knows this proposal (restart or eviction). Propose and validate again.',
  not_validated:'Validate the exact proposal before applying it.',
  validation_failed:'CamillaDSP rejected the compiled graph.',
  outputs_differ_from_policy:'The proposed outputs differ from the root-owned device policy.',
  layout_differs_from_policy:'The proposed speaker layout differs from the one the root-owned device policy declares for these outputs.',
  tweeter_below_protection_floor:'The tweeter high-pass is below the protection floor. The floor is set by root on the audio host and this page cannot lower it. Enter a higher tweeter high-pass, at least the corner your tweeter is rated for.',
  tweeter_highpass_required:'Bi-amp needs an explicit tweeter high-pass and none was given. Enter the corner your tweeter is rated for. It must not be below the protection floor, which is set by root on the audio host; this page cannot lower it.',
  playback_active:'Music is playing, so the measurement did not start. Press Stop, then measure again.',
  playback_paused:'Playback is paused and still holds the audio output, so the measurement did not start. Press Stop, then measure again.',
  playback_starting:'Playback is just starting, so the measurement did not start. Press Stop, or wait until it plays and then stop it, and measure again.',
  measurement_running:'Another measurement is already running. Wait until it ends, or stop it, then try again.',
  network_unavailable:'The audio worker has no valid network state, so it refuses to start sound. Wait a moment and try again. If it stays, check the audio service on the audio host.',
  no_sub_routed:'The measurement asks for the sub, but the current configuration has no sub output. Measure left or right, or apply a layout with a sub in Tune first.',
  role_not_routed:'The chosen speaker is not part of the current configuration. Choose one that the current layout has, or apply the matching layout in Tune first.',
  interrupted:'Stop ended this request before it finished, so nothing was changed or started. Start it again when you are ready.',
  measurement_start_failed:'The measurement could not start because its recording process stopped right away. Check the audio interface and microphone, then try again.',
  measurement_unavailable:'Measurements are not available in the mode the audio worker is running in. Check the audio service setup on the audio host.',
  device_unavailable:'The audio interface named in the device policy is not connected or not switched on. Connect it and switch it on, then try again.',
  device_changed:'The connected audio interface is not the one the device policy describes, so nothing was changed. Check that the right interface is connected to the same USB port, then try again.'};
export const refusalText=error=>(Object.hasOwn(REFUSALS,error?.reason??'')?REFUSALS[error.reason]:null)||error?.message||'The request failed.';
export class TuningPanel {
  // perform(action) runs one request under the owner's busy lock and reports failures there.
  constructor(api,{perform,now=()=>Date.now()}) {
    this.api=api;this.perform=perform;this.now=now;this.view=tuningView(null);this.key=null;this.deadline=null;this.disabled=true;this.buttons=[];
    this.el=node('section');this.el.className='tuning-panel';this.el.id='tuning';
    this.policy=node('dl');this.protection=node('dl');this.trial=node('div');this.trial.className='tuning-trial';this.pending=node('div');
    this.countdown=node('p');this.countdown.setAttribute('role','timer');
    this.note=node('p');this.note.className='hint';this.note.setAttribute('role','status');
    this.el.append(node('h3','Tuning'),node('p','What the device worker accepts right now. Apply now and connected agents change the configuration directly, without an approval. Correction stays cut-only and the protection limiter stays on. The owner can switch this off: hardware_apply: false in the root tuning policy refuses every hardware apply. An approval is optional: a short-lived record that a human writes as root in a host shell, for a change that starts as a trial. This page has no approve button, and Confirm is not an approval.'),
      node('h4','Root policy'),this.policy,node('h4','Trial'),this.trial,node('h4','Proposals waiting for a human'),this.pending,node('h4','Active protection'),this.protection,this.note);
    this.render();
  }
  setState(state){
    const view=tuningView(state),key=JSON.stringify({...view,trial:view.trial?.proposal_id??null});
    this.view=view;this.deadline=view.trial?this.now()+view.trial.seconds*1000:null;
    // An unchanged reread only resyncs the countdown, so a selected command line or a focused button survives the poll.
    if(key===this.key){if(view.trial)this.countdown.textContent=this.countdownText(this.remaining());return;}
    this.key=key;this.render();
  }
  setDisabled(value){this.disabled=value;for(const button of this.buttons)button.disabled=value;}
  remaining(){return this.deadline===null?null:Math.max(0,(this.deadline-this.now())/1000);}
  // Called once a second by the owner. True when the local countdown just reached zero: reread then.
  tick(){
    if(this.deadline===null)return false;
    const left=this.remaining();this.countdown.textContent=this.countdownText(left);
    if(left>0)return false;
    this.deadline=null;return true;
  }
  countdownText(left){return left>0?`Reverts automatically in ${formatRemaining(left)} unless confirmed.`:'Trial window over. The worker reverts by itself; reading the result…';}
  button(text,action,className){const button=node('button',text);button.type='button';if(className)button.className=className;button.disabled=this.disabled;button.onclick=()=>this.perform(action);this.buttons.push(button);return operatorOnly(button);}
  list(target,rows){target.replaceChildren();for(const [label,value] of rows)target.append(node('dt',label),node('dd',value));}
  async copy(pre,result){
    try{await globalThis.navigator.clipboard.writeText(pre.textContent);result.textContent='Command copied. Compare the id with this panel before running it.';}
    catch{try{const selection=globalThis.getSelection(),range=document.createRange();range.selectNodeContents(pre);selection.removeAllRanges();selection.addRange(range);}catch{/* selection is a convenience only */}result.textContent='Clipboard unavailable in this browser. The command is selected: use your device’s Copy action.';}
  }
  render(){
    const view=this.view;this.buttons=[];
    if(!view.available){this.list(this.policy,[]);this.list(this.protection,[]);this.trial.replaceChildren(node('p','Unknown. Unlock and read the configuration; nothing is assumed.'));this.pending.replaceChildren();return;}
    this.list(this.policy,view.policy);this.list(this.protection,view.protection);
    this.trial.replaceChildren();
    if(view.trial){
      const id=view.trial.proposal_id,identity=node('p',`On trial: proposal ${id}`);identity.className='tuning-id';
      this.countdown.textContent=this.countdownText(this.remaining());
      this.trial.append(identity,this.countdown,
        this.button('Confirm: keep this configuration',()=>this.api.operation('audio.config.confirm',{proposal_id:id}),'primary'),
        this.button('Revert now',()=>this.api.operation('audio.config.revert',{proposal_id:id}),'danger-button'),
        node('p','Confirm only stops the automatic revert of a change a human already approved. Revert needs no approval. Apply, revert and expiry all stop playback: press Play again afterwards.'));
    } else {
      this.trial.append(node('p','No configuration is on trial.'));
      if(view.revertible){const id=view.revertible;this.trial.append(this.button('Revert the last applied change',()=>this.api.operation('audio.config.revert',{proposal_id:id}),'danger-button'),node('p','Returns once to the configuration before the last apply. Stops playback; needs no approval.'));}
    }
    this.pending.replaceChildren();
    if(!view.pending.length)this.pending.append(node('p','None. A validated proposal for the current revision appears here.'));
    for(const item of view.pending){
      const card=node('article'),identity=node('p',item.proposal_id),diff=node('dl');card.className='tuning-proposal';identity.className='tuning-id';
      this.list(diff,item.rows);card.append(node('strong','Proposal id'),identity,diff);
      if(item.command){
        const pre=node('pre',item.command),result=node('p'),copy=node('button','Copy command');pre.tabIndex=0;pre.setAttribute('aria-label','Approval command for a root shell on the audio host');
        result.className='hint';result.setAttribute('role','status');copy.type='button';copy.onclick=()=>this.copy(pre,result);
        card.append(node('p','To approve exactly this change, a human runs in a host shell, from the root-owned release copy of garage-audio (never from a checkout an agent can edit):'),pre,copy,result,
          node('p','Compare the id with the one shown here, not with what an agent told you. The record is one-use and short-lived.'));
        if(view.applyAvailable)card.append(this.button('Apply (the worker checks the approval record)',()=>this.api.operation('audio.config.apply',{proposal_id:item.proposal_id})));
      } else if(view.approvalOff)card.append(node('p','An approval record cannot be used here: that path needs a root tuning policy file with hardware_apply: true.'));
      this.pending.append(card);
    }
    this.setDisabled(this.disabled);
  }
}
// One form field per configuration value. Roles the two older layouts also have keep their older field names.
const ROLE_FIELDS={main_left:'left',main_right:'right',sub_1:'sub'};
const fieldOf=name=>Object.hasOwn(ROLE_FIELDS,name)?ROLE_FIELDS[name]:name;
const OUTPUT_FIELDS=[['left','Left output'],['right','Right output'],['sub','Powered sub output'],['sub_2','Second powered sub output'],
  ['high_left','Left tweeter output'],['high_right','Right tweeter output'],['low_left','Left woofer output'],['low_right','Right woofer output']];
const FIELDS=[['layout','Layout'],...OUTPUT_FIELDS.map(([key,title])=>[key,title,{min:1,max:MAX_OUTPUT,step:1}]),
  ['crossover_hz','Crossover (Hz)',{min:40,max:160,step:1}],
  ['sub_feed','Sub feed',[['','Default (mono)'],['mono','Mono: both subs play left + right'],['stereo','Stereo: each sub plays its own side']]],
  ['tweeter_highpass_hz','Tweeter high-pass (Hz), required',{min:BIAMP_LIMITS.tweeter_highpass_hz[0],max:BIAMP_LIMITS.tweeter_highpass_hz[1],step:1}],
  ['woofer_lowpass_hz','Woofer low-pass (Hz), optional',{min:BIAMP_LIMITS.woofer_lowpass_hz[0],max:BIAMP_LIMITS.woofer_lowpass_hz[1],step:1}],
  ['crossover_type','Crossover type',[['','Default (LR4)'],...CROSSOVER_TYPES.map(type=>[type,type])]],
  ['headroom_db','Headroom (dB)',{min:-60,max:-6,step:.5}]];
const TWEETER_FIELDS=['high_left','high_right','tweeter_highpass_hz'];
const BIAMP_FIELDS=['tweeter_highpass_hz','woofer_lowpass_hz','crossover_type'];
// Form values of an audio.config.get result. `outputs` is the device policy's output list from
// audio.status, in role order; null when the worker does not report it. A value nobody declared
// stays empty: above all the tweeter corner, which only an applied bi-amp configuration can fill.
export function formValues(state,outputs=null){
  const current=state.configuration,layout=canonicalLayout(current.layout),declared=state.policy_layout??null,wanted=declared??layout;
  const values=Object.fromEntries(FIELDS.map(([key])=>[key,'']));
  values.layout=LAYOUT_OPTIONS.find(([value])=>canonicalLayout(value)===wanted)?.[0]??'';
  for(const key of ['headroom_db','crossover_hz','sub_feed'])values[key]=current[key]??'';
  const roles=LAYOUT_ROLES[wanted]??[];
  if(declared!==null&&layout!==wanted&&Array.isArray(outputs)&&outputs.length===roles.length&&outputs.every(Number.isInteger))roles.forEach((role,index)=>{values[fieldOf(role)]=outputs[index];});
  else if(current.outputs){if(layout===wanted)for(const role of roles)values[fieldOf(role)]=current.outputs[role]??'';}
  // The placeholder of a bi-amp policy is stereo on the woofer pair. Its outputs are never the tweeters.
  else if(wanted==='bi-amp'){values.low_left=current.left??'';values.low_right=current.right??'';}
  else for(const key of ['left','right','sub'])values[key]=current[key]??'';
  if(layout==='bi-amp'&&wanted==='bi-amp'){
    values.tweeter_highpass_hz=current.crossover?.tweeter_highpass_hz??'';values.woofer_lowpass_hz=current.crossover?.woofer_lowpass_hz??'';values.crossover_type=current.crossover?.type??'';
  }
  return values;
}
export const CONFIGURATION_REQUIRED='Play is refused until a configuration for this layout is applied.';
export class AudioConfigPanel {
  constructor(api,{host,onState=()=>{}}) {
    this.api=api;this.onState=onState;this.authenticated=false;this.pending=false;this.proposal=null;this.state=null;this.observed=null;
    host.className='card audio-config-panel';host.id='audio-configuration';
    host.append(node('h2','Speaker layout and crossover'),node('p','See what the next Play uses and change it. Apply now is missing while a trial is pending or when the audio host’s tuning policy does not allow it (see Tuning below), or on a virtual FILE output.'));
    this.required=node('p',CONFIGURATION_REQUIRED);this.required.id='audio-config-required';this.required.className='audio-config-notice';this.required.hidden=true;
    this.feedback=node('p','Unlock to inspect configuration.');this.feedback.setAttribute('role','status');
    this.readback=node('div');this.readback.className='metadata';
    this.form=node('form');this.form.className='audio-config-fields';
    // Checked in configuration() instead, so a missing value gets the same words from both buttons.
    this.form.noValidate=true;
    this.inputs={};this.labels={};
    for(const [key,title,kind] of FIELDS){
      const label=node('label',title),select=key==='layout'||Array.isArray(kind),input=node(select?'select':'input');input.name=key;
      if(select)for(const [value,text] of key==='layout'?LAYOUT_OPTIONS:kind){const option=node('option',text);option.value=value;input.append(option);}
      else {input.type='number';for(const limit of ['min','max','step'])input[limit]=kind[limit];}
      input.id='audio-config-'+key;label.htmlFor=input.id;label.append(input);this.form.append(label);this.inputs[key]=input;this.labels[key]=label;
    }
    for(const key of ['tweeter_highpass_hz','headroom_db',...OUTPUT_FIELDS.map(([key])=>key)])this.inputs[key].required=true;
    this.layoutReason=node('p');this.layoutReason.className='hint audio-config-wide';this.layoutReason.hidden=true;
    this.warning=node('p');this.warning.id='audio-config-biamp-warning';this.warning.className='audio-config-notice audio-config-wide';
    for(const key of TWEETER_FIELDS)this.inputs[key].setAttribute('aria-describedby',this.warning.id);
    this.formError=node('p');this.formError.id='audio-config-error';this.formError.className='audio-config-notice audio-config-wide';this.formError.hidden=true;
    this.removal=node('p');this.removal.id='audio-config-removal';this.removal.className='audio-config-notice audio-config-wide';this.removal.hidden=true;
    this.invalid=null;
    this.inputs.layout.onchange=()=>this.controls();
    this.propose=node('button','Create exact proposal');this.propose.type='submit';
    this.applyNow=node('button','Apply now');this.applyNow.type='button';this.applyNow.id='audio-config-apply-now';this.applyNow.className='primary';operatorOnly(this.applyNow);
    this.form.append(this.layoutReason,this.warning,this.removal,this.formError,this.propose,this.applyNow);
    this.form.onsubmit=e=>{e.preventDefault();return this.submit(async configuration=>{this.proposal=await api.operation('audio.config.propose',{configuration});this.showProposal();});};
    this.applyNow.onclick=()=>this.submit(async configuration=>{
      const removed=removedSettings(configuration,this.state.configuration),note=removed.length?` Removed: ${listText(removed)}.`:'';
      const proposal=this.proposal=await api.operation('audio.config.propose',{configuration});this.showProposal();
      // The worker accepts a proposal against its newest revision. This form was filled from an older
      // one, so applying it would silently undo a change made elsewhere in the meantime.
      if(proposal.base_revision!==this.state.revision)throw new ConfigurationInputError('stale_form','layout','The configuration changed after this form was read. Press Read configuration, then enter your change again.');
      await api.operation('audio.config.validate',{proposal_id:proposal.proposal_id});proposal.validated=true;this.showProposal();
      await api.operation('audio.config.apply_direct',{proposal_id:proposal.proposal_id});
      this.proposal=null;this.showProposal();
      // The change is in effect from here on, so a failed reread must not read as a failed apply.
      try{await this.refresh();}catch{return 'Applied; the reread failed, press Read configuration.'+note;}
      return 'Applied. Playback is stopped; press Play to use the new configuration.'+note;
    });
    this.card=node('section');this.card.className='audio-config-proposal';this.card.hidden=true;
    this.diff=node('dl');this.identity=node('p');this.identity.className='hint';this.validation=node('p');
    this.validate=node('button','Validate exact proposal');this.apply=node('button','Accept for next Play');
    this.validate.onclick=()=>this.run(async()=>{await api.operation('audio.config.validate',{proposal_id:this.proposal.proposal_id});this.proposal.validated=true;this.showProposal();});
    this.apply.onclick=()=>this.run(async()=>{await api.operation(this.proposal.rollback?'audio.config.rollback':'audio.config.apply',{proposal_id:this.proposal.proposal_id});this.proposal=null;await this.refresh();});
    this.card.append(node('h3','Exact configuration proposal'),this.identity,this.diff,this.validation,this.validate,this.apply);
    this.reload=node('button','Read configuration');this.reload.onclick=()=>this.run(()=>this.refresh());
    this.rollback=node('button','Propose rollback');this.rollback.onclick=()=>this.run(async()=>{this.proposal=await api.operation('audio.config.propose',{configuration:this.state.previous});this.proposal.rollback=true;this.showProposal();});
    this.tuning=new TuningPanel(api,{perform:action=>this.run(async()=>{await action();this.proposal=null;await this.refresh();})});
    // One-second tick for the trial countdown; a quiet reread every fifth tick so proposals made by an
    // agent and the worker's own revert show up without a click. The poll never touches the form.
    this.ticks=0;setInterval(()=>{const expired=this.tuning.tick();if(expired||++this.ticks%5===0)this.poll();},1000);
    host.append(this.required,this.feedback,this.reload,this.readback,this.form,node('p',limitsText()),this.card,this.rollback,this.tuning.el,node('p','Accepting a FILE graph never starts playback. Applying a change on hardware stops playback; keep the amplifier low for the next Play.'));
    operatorOnly(this.form,this.card,this.rollback);
    this.controls();
  }
  setAuthenticated(value){const changed=value!==this.authenticated;this.authenticated=value;if(!value){this.state=null;this.observed=null;this.onState(null);this.proposal=null;this.readback.replaceChildren();this.card.hidden=true;this.tuning.setState(null);}this.controls();if(changed&&value)this.run(()=>this.refresh());}
  // True when the form submits role-based ("schema": 2) configurations. The two older layouts keep
  // their older form unless the accepted configuration is already role-based.
  usesRoles(){return !Object.hasOwn(LAYOUT_ALIASES,this.inputs.layout.value)||!!this.state?.configuration?.outputs;}
  configuration(){
    const values=Object.fromEntries(Object.entries(this.inputs).map(([key,input])=>[key,input.value])),current=this.state?.configuration;
    if(!this.usesRoles())return buildConfiguration(values,current);
    const layout=canonicalLayout(values.layout),outputs=Object.fromEntries((LAYOUT_ROLES[layout]??[]).map(role=>[role,values[fieldOf(role)]]));
    // Only 2.2 offers a sub feed; an accepted 2.1 one is kept.
    const sub_feed=layout==='2.2'?values.sub_feed:canonicalLayout(current?.layout)===layout?current.sub_feed:'';
    return buildRoleConfiguration({...values,outputs,sub_feed},current,this.state?.protection);
  }
  // Checks the form before anything is sent. action(configuration) then runs under the busy lock.
  submit(action){
    if(this.pending||!this.authenticated)return;
    if(!this.state){this.feedback.textContent='The current configuration is unknown. Press Read configuration first.';return;}
    this.clearError();
    if(!this.usesRoles()&&this.form.reportValidity?.()===false)return;
    let configuration;
    try{configuration=this.configuration();}catch(error){this.refuse(error);return;}
    return this.run(()=>action(configuration));
  }
  refuse(error){
    this.feedback.textContent=this.formError.textContent=refusalText(error)+' Nothing was applied.';this.formError.hidden=false;
    const key=fieldOf(error.field),input=this.inputs[key];if(!input)return;
    // The field keeps its own description (the wiring warning) next to the error.
    this.invalid={input,description:TWEETER_FIELDS.includes(key)?this.warning.id:null};
    // A form that is out of date has no wrong field; it only needs a reread.
    if(error.code!=='stale_form')input.setAttribute('aria-invalid','true');
    input.setAttribute('aria-describedby',[this.invalid.description,this.formError.id].filter(Boolean).join(' '));
    input.focus?.();
  }
  clearError(){
    this.formError.hidden=true;if(!this.invalid)return;
    const {input,description}=this.invalid;this.invalid=null;input.removeAttribute('aria-invalid');
    if(description)input.setAttribute('aria-describedby',description);else input.removeAttribute('aria-describedby');
  }
  // A notice, not a gate: which accepted settings a change in this form would remove.
  removalText(){
    const current=this.state?.configuration;if(!current)return '';
    // A role-based configuration keeps them only on the same outputs; the older form drops only what stereo cannot have.
    const roles=this.usesRoles(),names=removedSettings(roles?null:buildConfiguration({layout:this.inputs.layout.value},current),current);
    return names.length?`${roles?'Changing the layout or an output':'Changing to this layout'} removes the accepted ${listText(names)}.`:'';
  }
  // action may return the message to show on success.
  async run(action){
    if(this.pending||!this.authenticated)return;
    this.pending=true;this.controls();let refused=null;
    try{const message=await action();this.feedback.textContent=message||'Configuration readback current. No playback started.';}
    catch(error){if(error instanceof ConfigurationInputError)refused=error;else this.feedback.textContent=refusalText(error)+' No configuration success is inferred. Reload if the proposal is stale.';}
    finally{this.pending=false;this.controls();}
    if(refused)this.refuse(refused);
  }
  async poll(){
    if(!this.authenticated||this.pending||this.polling||globalThis.document?.hidden)return;
    this.polling=true;
    try{const state=await this.api.operation('audio.config.get');if(this.authenticated)this.onState(state);if(this.authenticated&&!this.pending){this.tuning.setState(state);this.observed=state;this.controls();}}
    catch{if(this.authenticated)this.onState(null);/* the next explicit read reports the failure; a quiet poll claims nothing */}
    finally{this.polling=false;}
  }
  // The device policy's outputs only save typing. Without them (older worker, failed read) the form still works.
  async policyOutputs(){try{return (await this.api.operation('audio.status'))?.policy_outputs??null;}catch{return null;}}
  async refresh(){
    const [state,outputs]=await Promise.all([this.api.operation('audio.config.get'),this.policyOutputs()]);
    this.state=this.observed=state;this.clearError();this.onState(state);this.tuning.setState(state);this.readback.replaceChildren();
    if(state.configuration_readback_available===false){this.proposal=null;this.card.hidden=true;this.readback.append(node('strong','Configuration unknown'),node('p',state.unavailable_reason),node('p',`Observed status only: ${state.observed_status?.device_mode||'unknown'} / ${state.observed_status?.state||'unknown'}. No desired, accepted or loaded graph is assumed.`));for(const input of Object.values(this.inputs))input.value='';this.controls();return;}
    for(const [label,value] of [['Binding',`${state.binding.kind} · ${state.binding.wiring}`],['Accepted revision',state.revision],['Desired / accepted for next Play',JSON.stringify(state.accepted_for_next_play)],['Loaded',state.loaded?JSON.stringify(state.loaded):'Not running'],['Load evidence',state.load_verification],['Physically verified','No']]){this.readback.append(node('strong',label),node('p',String(value)));}
    const choices=layoutChoices(state),reason=choices.find(choice=>choice.disabled)?.reason;
    [...this.inputs.layout.children].forEach((option,index)=>{option.disabled=choices[index].disabled;option.title=choices[index].reason||'';});
    this.layoutReason.textContent=reason?`Other layouts are unavailable: ${reason}.`:'';this.layoutReason.hidden=!reason;
    const floor=tweeterFloor(state.protection);this.inputs.tweeter_highpass_hz.min=floor;
    this.warning.textContent=`Check the wiring before you apply: a wrong tweeter output can destroy a tweeter. The tweeter high-pass has no default. Enter the corner your tweeter is rated for, ${floor} Hz or higher.`;
    for(const [key,value] of Object.entries(formValues(state,outputs)))this.inputs[key].value=value;
    this.controls();this.showProposal();
  }
  // Fields the chosen layout does not use are removed, and disabled so they take no part in the form.
  fields(){
    const layout=canonicalLayout(this.inputs.layout.value),shown=new Set(['layout','headroom_db',...(LAYOUT_ROLES[layout]??[]).map(fieldOf)]);
    if(layout==='bi-amp')BIAMP_FIELDS.forEach(key=>shown.add(key));
    // The older stereo form still carries a crossover value.
    else if(layout!=='2.0'||!this.usesRoles())shown.add('crossover_hz');
    if(layout==='2.2')shown.add('sub_feed');
    return shown;
  }
  showProposal(){this.card.hidden=!this.proposal;if(!this.proposal)return;const p=this.proposal;this.identity.textContent=`Proposal ${p.proposal_id} · base revision ${p.base_revision}`;this.diff.replaceChildren();for(const [key,value] of Object.entries(p.diff)){this.diff.append(node('dt',key.replaceAll('_',' ')),node('dd',`${formatValue(value.before)} → ${formatValue(value.after)}`));}this.validation.textContent=`Validated: ${p.validated?'yes (Camilla software only)':'no'} · Authority: ${p.approval_requirement}`;this.controls();}
  controls(){const disabled=!this.authenticated||this.pending,configurationDisabled=disabled||this.state?.configuration_readback_available===false;for(const control of this.form.elements)control.disabled=configurationDisabled;const shown=this.fields();for(const [key,input] of Object.entries(this.inputs)){this.labels[key].hidden=!shown.has(key);input.disabled=configurationDisabled||!shown.has(key);}this.warning.hidden=!shown.has('tweeter_highpass_hz');
    this.removal.textContent=this.removalText();this.removal.hidden=!this.removal.textContent;
    this.required.hidden=this.observed?.configuration_required!==true;this.applyNow.hidden=!this.state||!directApplyAvailable(this.observed);
    this.reload.disabled=disabled;this.validate.disabled=configurationDisabled||!this.proposal;this.apply.disabled=configurationDisabled||!this.proposal?.validated||this.state?.binding.kind!=='file';this.rollback.disabled=configurationDisabled||!this.state?.previous;this.tuning?.setDisabled(disabled);
    // Controls this binding can never use are removed, not greyed out.
    this.form.hidden=this.state?.configuration_readback_available===false;this.apply.hidden=!!this.state&&this.state.binding.kind!=='file';this.rollback.hidden=!!this.state&&!this.state.previous;}
}
