import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ApiError} from '../api.js';

// Minimal DOM: just what the panel uses. Installed before the module under test draws anything.
class El {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.textContent='';this.hidden=false;this.disabled=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(name,value){this.attributes[name]=value;}
  all(){return [this,...this.children.flatMap(child=>child.all())];}
  text(){return this.all().map(el=>el.textContent).join('\n');}
  buttons(){return this.all().filter(el=>el.tag==='button');}
}
globalThis.document={createElement:tag=>new El(tag)};
const {TuningPanel,tuningView,policyLines,protectionLines,approveCommand,formatRemaining,refusalText,APPROVE_SCRIPT,REFUSALS}=await import('../audio-config.js');

const ID='ab'.repeat(32),OTHER='cd'.repeat(32);
const protection={limiter_db:-1,soft_clip:false,mains_highpass_hz:null,sub_highpass_hz:20};
const hardware=(extra={})=>({revision:3,configuration:{},previous:null,proposal_id:null,binding:{kind:'hardware',wiring:'unverified'},
  hardware_apply_available:true,measurement_available:true,tuning_policy_status:'present',approval_requirement:'root-held-record',
  trial:null,pending:[],protection,...extra});
const pendingItem={proposal_id:ID,diff:{correction:{before:null,after:{left:[{freq:60,q:4,gain:-6}],right:[],sub:[]}},headroom_db:{before:-6,after:-9}}};
function panel(state,{time={now:0}}={}){
  const calls=[],api={operation:async(operation,args)=>{calls.push([operation,args]);return {};}};
  const view=new TuningPanel(api,{perform:action=>action(),now:()=>time.now});
  view.setDisabled(false);view.setState(state);
  return {view,calls,time};
}

test('policy lines say what the root policy allows, and never assume',()=>{
  const lines=state=>policyLines(state).map(row=>row.join(': ')).join('\n');
  assert.match(lines(hardware()),/Hardware apply \(cut-only\): enabled\nWorker-run measurement: enabled/);
  const off=lines(hardware({hardware_apply_available:false,measurement_available:false}));
  assert.match(off,/Hardware apply \(cut-only\): disabled by root policy/);assert.match(off,/Worker-run measurement: disabled by root policy/);
  // No file is not "off": the worker takes the direct operations and refuses only the approval-record ones.
  const absent=lines(hardware({tuning_policy_status:'absent',hardware_apply_available:false,measurement_available:false}));
  assert.match(absent,/No policy file: default protection applies[^]*direct apply allowed[^]*direct measurement allowed/);assert.doesNotMatch(absent,/disabled/);
  assert.match(lines(hardware({tuning_policy_status:'invalid'})),/Unusable[^]*Play is refused \(tuning_policy_invalid\)/);
  assert.match(lines({tuning_policy_status:'not_applicable'}),/FILE binding/);
  assert.match(lines({}),/Not reported by this worker\. Nothing is assumed/);
  // A truthy non-boolean is not "enabled".
  assert.match(lines(hardware({hardware_apply_available:'yes'})),/Hardware apply \(cut-only\): disabled by root policy/);
});
test('active protection values are shown, and an unusable policy shows none',()=>{
  const rows=Object.fromEntries(protectionLines({limiter_db:-3,soft_clip:true,mains_highpass_hz:60,sub_highpass_hz:null}));
  assert.match(rows['Output limiter'],/^-3 dBFS, soft clip, last stage on every routed output\. It is a clipper/);
  assert.equal(rows['Mains protection high-pass'],'60 Hz');assert.equal(rows['Sub subsonic high-pass'],'none');
  assert.match(Object.fromEntries(protectionLines(protection))['Output limiter'],/^-1 dBFS, hard clip/);
  assert.match(protectionLines(null)[0][1],/Play is refused/);
});
test('approval command is built only from a well-formed proposal id',()=>{
  assert.equal(approveCommand(ID),`${APPROVE_SCRIPT} apply ${ID}`);
  for(const bad of [ID+'; rm -rf /',ID.toUpperCase(),ID.slice(1),'',null,undefined,`${ID}\n`,'$(id)'])assert.equal(approveCommand(bad),null);
  const view=tuningView(hardware({pending:[pendingItem,{proposal_id:'x; reboot',diff:{}},{diff:{}},null]}));
  assert.deepEqual(view.pending.map(item=>item.command),[`sudo scripts/approve-audio-change apply ${ID}`,null]);
  // FILE mode needs no approval record, so it shows no root command.
  assert.equal(tuningView({...hardware({pending:[pendingItem]}),approval_requirement:'none-file-only'}).pending[0].command,null);
});
test('pending proposal shows the full id, the diff and the copyable command',()=>{
  const {view}=panel(hardware({pending:[pendingItem]}));
  const text=view.el.text();
  assert.ok(text.includes(ID));assert.ok(text.includes(`sudo scripts/approve-audio-change apply ${ID}`));
  assert.match(text,/headroom db\n-6 → -9/);assert.match(text,/correction\nnone → \{"left":\[\{"freq":60,"q":4,"gain":-6\}\]/);
  assert.match(text,/root-owned release copy/);assert.match(text,/not with what an agent told you/);
  const pre=view.el.all().find(el=>el.tag==='pre');assert.equal(pre.textContent,`sudo scripts/approve-audio-change apply ${ID}`);
  assert.ok(view.el.buttons().some(button=>button.textContent==='Copy command'));
});
test('no approval command is shown where the worker refuses the approval path',()=>{
  for(const extra of [{tuning_policy_status:'absent'},{tuning_policy_status:'present'},{tuning_policy_status:'invalid',protection:null}]){
    const state=hardware({...extra,hardware_apply_available:false,pending:[pendingItem]}),text=panel(state).view.el.text();
    assert.equal(tuningView(state).pending[0].command,null);assert.ok(text.includes(ID));assert.ok(!text.includes(APPROVE_SCRIPT));
    assert.match(text,/approval record cannot be used here[^]*hardware_apply: true/);
  }
  assert.doesNotMatch(panel(hardware({pending:[pendingItem]})).view.el.text(),/cannot be used here/);
});
test('the introduction describes direct apply and the owner switch',()=>{
  const text=panel(hardware()).view.el.text();
  assert.match(text,/change the configuration directly, without an approval/);assert.match(text,/hardware_apply: false in the root tuning policy refuses every hardware apply/);
  assert.match(text,/no approve button, and Confirm is not an approval/);assert.doesNotMatch(text,/after a human approval/);
});
test('there is no approve button in any state',()=>{
  const states=[null,hardware(),hardware({pending:[pendingItem]}),hardware({trial:{proposal_id:ID,seconds_remaining:600}}),
    hardware({previous:{},proposal_id:ID}),hardware({tuning_policy_status:'invalid',protection:null,hardware_apply_available:false}),
    {configuration_readback_available:false}];
  for(const state of states){
    const {view,calls}=panel(state);
    for(const button of view.el.buttons()){
      assert.doesNotMatch(button.textContent,/^\s*approve|grant|authori[sz]e/i,button.textContent);
      if(button.textContent!=='Copy command')button.onclick();
    }
    for(const [operation] of calls)assert.ok(['audio.config.confirm','audio.config.revert','audio.config.apply'].includes(operation),operation);
  }
});
test('trial shows a countdown with Confirm and Revert for the exact proposal',async()=>{
  const {view,calls,time}=panel(hardware({trial:{proposal_id:ID,seconds_remaining:125.4},pending:[]}));
  assert.match(view.el.text(),/Reverts automatically in 2:06 unless confirmed/);
  assert.match(view.el.text(),/Confirm only stops the automatic revert/);
  time.now=65000;assert.equal(view.tick(),false);assert.match(view.countdown.textContent,/in 1:01 unless/);
  const [confirm,revert]=view.el.buttons();
  assert.match(confirm.textContent,/^Confirm/);assert.match(revert.textContent,/^Revert now/);
  await confirm.onclick();await revert.onclick();
  assert.deepEqual(calls,[['audio.config.confirm',{proposal_id:ID}],['audio.config.revert',{proposal_id:ID}]]);
  // No apply while a trial is pending.
  assert.equal(tuningView(hardware({trial:{proposal_id:ID,seconds_remaining:5},pending:[pendingItem]})).applyAvailable,false);
});
test('countdown end asks for one reread and claims no result itself',()=>{
  const {view,time}=panel(hardware({trial:{proposal_id:ID,seconds_remaining:2}}));
  time.now=1000;assert.equal(view.tick(),false);
  time.now=2500;assert.equal(view.tick(),true);assert.match(view.countdown.textContent,/The worker reverts by itself/);
  assert.equal(view.tick(),false);
  view.setState(hardware());assert.match(view.el.text(),/No configuration is on trial/);assert.equal(view.tick(),false);
});
test('an unchanged reread keeps the drawn nodes; a change redraws',()=>{
  const {view,time}=panel(hardware({pending:[pendingItem],trial:null}));
  const pre=view.el.all().find(el=>el.tag==='pre');
  view.setState(hardware({pending:[pendingItem]}));
  assert.equal(view.el.all().find(el=>el.tag==='pre'),pre);
  view.setState(hardware({pending:[{...pendingItem,proposal_id:OTHER}]}));
  assert.notEqual(view.el.all().find(el=>el.tag==='pre'),pre);assert.ok(view.el.text().includes(OTHER));assert.ok(!view.el.text().includes(ID));
  view.setState(hardware({trial:{proposal_id:ID,seconds_remaining:100}}));time.now=40000;
  view.setState(hardware({trial:{proposal_id:ID,seconds_remaining:50}}));
  assert.match(view.countdown.textContent,/in 0:50 unless/);
});
test('apply is offered only with the policy switch on, and sends the exact id',async()=>{
  const off=panel(hardware({hardware_apply_available:false,pending:[pendingItem]}));
  assert.ok(!off.view.el.buttons().some(button=>/^Apply/.test(button.textContent)));
  const {view,calls}=panel(hardware({pending:[pendingItem]}));
  const apply=view.el.buttons().find(button=>/^Apply/.test(button.textContent));
  assert.match(apply.textContent,/worker checks the approval record/);
  await apply.onclick();assert.deepEqual(calls,[['audio.config.apply',{proposal_id:ID}]]);
});
test('after a confirm one approval-free revert of the last apply is offered',async()=>{
  assert.equal(tuningView(hardware({previous:{},proposal_id:ID})).revertible,ID);
  assert.equal(tuningView(hardware({previous:null,proposal_id:ID})).revertible,null);
  assert.equal(tuningView({...hardware({previous:{},proposal_id:ID}),approval_requirement:'none-file-only'}).revertible,null);
  const {view,calls}=panel(hardware({previous:{},proposal_id:ID}));
  await view.el.buttons().find(button=>/^Revert the last applied change/.test(button.textContent)).onclick();
  assert.deepEqual(calls,[['audio.config.revert',{proposal_id:ID}]]);
});
test('locked or unreadable state draws nothing actionable and buttons follow the lock',()=>{
  for(const state of [null,{configuration_readback_available:false}]){
    const {view}=panel(state);assert.equal(view.el.buttons().length,0);assert.match(view.el.text(),/nothing is assumed/);
  }
  const {view}=panel(hardware({trial:{proposal_id:ID,seconds_remaining:60}}));
  view.setDisabled(true);assert.ok(view.el.buttons().every(button=>button.disabled));
  view.setState(hardware({trial:{proposal_id:OTHER,seconds_remaining:60}}));assert.ok(view.el.buttons().every(button=>button.disabled));
});
test('worker refusal codes become plain words; unknown ones keep the service message',()=>{
  const refused=new ApiError({code:'audio_operation_rejected',message:'Audio operation rejected',reason:'approval_required'},409);
  assert.equal(refused.reason,'approval_required');assert.match(refusalText(refused),/no valid approval record[^]*nothing in this page can approve/);
  assert.equal(new ApiError({code:'x',message:'m',reason:{}}).reason,null);
  assert.equal(refusalText(new ApiError({code:'audio_operation_rejected',message:'Audio operation rejected'})),'Audio operation rejected');
  assert.equal(refusalText(new ApiError({code:'x',message:'Rejected',reason:'constructor'})),'Rejected');
});
test('each worker refusal says what happened and what to do next',()=>{
  const expected={
    tweeter_below_protection_floor:/below the protection floor[^]*set by root on the audio host[^]*cannot lower it[^]*Enter a higher/,
    tweeter_highpass_required:/needs an explicit tweeter high-pass[^]*Enter the corner[^]*set by root on the audio host[^]*cannot lower it/,
    playback_active:/Music is playing[^]*Press Stop/,
    playback_paused:/Playback is paused[^]*Press Stop/,
    playback_starting:/Playback is just starting[^]*Press Stop/,
    measurement_running:/Another measurement is already running[^]*Wait/,
    network_unavailable:/no valid network state[^]*try again/,
    no_sub_routed:/no sub output[^]*Measure left or right/,
    role_not_routed:/speaker is not part of the current configuration[^]*Choose one/,
    measurement_interval:/ended only a moment ago[^]*Wait/,
    level_above_cap:/above the allowed maximum: -12 dBFS for a measurement, -20 dBFS for speaker identification[^]*Choose a lower level/,
    layout_unconfigured:/does not match the outputs in the root-owned device policy[^]*apply them/};
  for(const [reason,pattern] of Object.entries(expected))
    assert.match(refusalText(new ApiError({code:'audio_operation_rejected',message:'Audio operation rejected',reason},409)),pattern,reason);
});
test('every refusal code of the worker has a text, and no text has an unknown code',()=>{
  const source=readFileSync(new URL('../../garage_audio/audio_public.py',import.meta.url),'utf8');
  const reasons=source.match(/^REJECTION_REASONS = \{\n([^]*?)^\}/m)[1],patterns=source.match(/^REJECTION_PATTERNS = \(\n([^]*?)^\)/m)[1];
  const reasonCodes=[...reasons.matchAll(/: '([a-z_]+)',?$/gm)].map(match=>match[1]),patternCodes=[...patterns.matchAll(/'([a-z_]+)'\),?$/gm)].map(match=>match[1]);
  // An entry in a form these expressions do not read must fail here, not go unchecked.
  assert.equal(reasonCodes.length,reasons.split('\n').filter(line=>line.trim()&&!line.trim().startsWith('#')).length);
  assert.equal(patternCodes.length,patterns.split('re.compile(').length-1);
  assert.ok(reasonCodes.length&&patternCodes.length);
  const codes=[...new Set([...reasonCodes,...patternCodes])];
  for(const code of codes)assert.ok(Object.hasOwn(REFUSALS,code)&&REFUSALS[code].trim(),`no text for ${code}`);
  assert.deepEqual(Object.keys(REFUSALS).filter(code=>!codes.includes(code)),[]);
});
test('remaining time formats as minutes and seconds',()=>{
  assert.equal(formatRemaining(900),'15:00');assert.equal(formatRemaining(59.2),'1:00');assert.equal(formatRemaining(0),'0:00');
  assert.equal(formatRemaining(-3),'0:00');assert.equal(formatRemaining(undefined),'0:00');
});
