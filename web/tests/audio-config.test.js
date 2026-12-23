import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {El} from './dom.js';
import {ApiError} from '../api.js';
import {AudioConfigPanel,BIAMP_LIMITS,CONFIGURATION_REQUIRED,CROSSOVER_TYPES,ConfigurationInputError,EQ_LIMITS,LAYOUT_ROLES,MAX_OUTPUT,buildConfiguration,buildRoleConfiguration,directApplyAvailable,formatValue,layoutChoices,limitsText,refusalText,removedSettings} from '../audio-config.js';
const form={layout:'powered-sub-2.1',left:'3',right:'4',sub:'5',crossover_hz:'80',headroom_db:'-6'};
const cut={freq:60,q:4,gain:-12};
test('correction limits are six cut-only filters down to -12 dB',()=>{
  assert.equal(EQ_LIMITS.max_filters,6);assert.deepEqual(EQ_LIMITS.gain,[-12,0]);assert.equal(EQ_LIMITS.sub_freq_max,300);
  assert.match(limitsText(),/at most 6 filters per channel, gain -12 to 0 dB/);
});
test('form proposal keeps accepted correction, crossover and alignment',()=>{
  const current={...buildConfiguration(form),correction:{left:[cut],right:[],sub:[cut]},crossover:{mains_highpass_hz:90,sub_lowpass_hz:70},sub_alignment:{trim_db:-3,delay_ms:2,invert:true},mains_delay_ms:1};
  const next=buildConfiguration({...form,headroom_db:'-9'},current);
  assert.equal(next.headroom_db,-9);assert.equal(next.sub,5);
  for(const key of ['correction','crossover','sub_alignment','mains_delay_ms'])assert.deepEqual(next[key],current[key]);
  assert.notEqual(next.correction,current.correction);
});
test('switching to stereo drops sub-only keys and sub filters but keeps mains correction',()=>{
  const current={...buildConfiguration(form),correction:{left:[cut],right:[],sub:[cut]},crossover:{mains_highpass_hz:90,sub_lowpass_hz:70},sub_alignment:{trim_db:-3,delay_ms:2,invert:false},mains_delay_ms:1};
  const next=buildConfiguration({...form,layout:'stereo'},current);
  assert.deepEqual(next,{layout:'stereo',left:3,right:4,sub:null,crossover_hz:80,headroom_db:-6,correction:{left:[cut],right:[],sub:[]}});
  assert.deepEqual(current.correction.sub,[cut]);
});
test('configuration without optional keys proposes exactly the base fields',()=>{
  assert.deepEqual(Object.keys(buildConfiguration(form,buildConfiguration(form))),['layout','left','right','sub','crossover_hz','headroom_db']);
});
test('proposal diff values are readable',()=>{
  assert.equal(formatValue(null),'none');assert.equal(formatValue(undefined),'none');assert.equal(formatValue(-9),'-9');
  assert.equal(formatValue({mains_highpass_hz:90}),'{"mains_highpass_hz":90}');
});

// ---- Role-based form (2.2 and bi-amp) ----
const source=path=>readFileSync(new URL(path,import.meta.url),'utf8');
// Roles deliberately out of routing order.
const biamp={layout:'bi-amp',outputs:{low_right:'4',low_left:'3',high_right:'2',high_left:'1'},headroom_db:'-6',tweeter_highpass_hz:'2500',woofer_lowpass_hz:'',crossover_type:''};
const twoSubs={layout:'2.2',outputs:{main_left:'1',main_right:'2',sub_1:'3',sub_2:'4'},headroom_db:'-6',crossover_hz:'80',sub_feed:'stereo'};
const refused=(change,code,field,protection)=>assert.throws(()=>buildRoleConfiguration({...biamp,...change},null,protection),
  error=>error instanceof ConfigurationInputError&&error.code===code&&error.field===field&&refusalText(error)===error.message,JSON.stringify(change));
test('bi-amp proposal has the roles in routing order and only what was entered',()=>{
  const next=buildRoleConfiguration(biamp);
  assert.deepEqual(next,{schema:2,layout:'bi-amp',outputs:{high_left:1,high_right:2,low_left:3,low_right:4},headroom_db:-6,crossover:{tweeter_highpass_hz:2500}});
  assert.deepEqual(Object.keys(next.outputs),LAYOUT_ROLES['bi-amp']);
  assert.deepEqual(buildRoleConfiguration({...biamp,woofer_lowpass_hz:'2000',crossover_type:'BW4'}).crossover,{tweeter_highpass_hz:2500,woofer_lowpass_hz:2000,type:'BW4'});
});
test('the tweeter corner is required, numeric and inside the limits',()=>{
  for(const value of ['','  ',null,undefined])refused({tweeter_highpass_hz:value},'required','tweeter_highpass_hz');
  for(const value of ['abc','2500 Hz','0x9c4',NaN,Infinity,'Infinity',true,[2500]])refused({tweeter_highpass_hz:value},'not_a_number','tweeter_highpass_hz');
  for(const value of ['0','-2500','799',799.9,'8001'])refused({tweeter_highpass_hz:value},'out_of_range','tweeter_highpass_hz');
  for(const value of ['800','8000',800])assert.equal(buildRoleConfiguration({...biamp,tweeter_highpass_hz:value}).crossover.tweeter_highpass_hz,Number(value));
});
test('a blank tweeter corner is never filled in from the current configuration or the policy',()=>{
  const current=buildRoleConfiguration(biamp);
  assert.throws(()=>buildRoleConfiguration({...biamp,tweeter_highpass_hz:''},current,{tweeter_highpass_hz:2000}),ConfigurationInputError);
});
test('the policy floor raises the tweeter limit and never lowers it',()=>{
  refused({tweeter_highpass_hz:'1999'},'out_of_range','tweeter_highpass_hz',{tweeter_highpass_hz:2000});
  assert.equal(buildRoleConfiguration({...biamp,tweeter_highpass_hz:'2000'},null,{tweeter_highpass_hz:2000}).crossover.tweeter_highpass_hz,2000);
  refused({tweeter_highpass_hz:'799'},'out_of_range','tweeter_highpass_hz',{tweeter_highpass_hz:100});
  refused({},'out_of_range','tweeter_highpass_hz',{tweeter_highpass_hz:'unusable'});
  for(const protection of [null,undefined,{},{tweeter_highpass_hz:null}])refused({tweeter_highpass_hz:'799'},'out_of_range','tweeter_highpass_hz',protection);
});
test('other bi-amp values are checked too',()=>{
  refused({woofer_lowpass_hz:'399'},'out_of_range','woofer_lowpass_hz');refused({crossover_type:'LR8'},'unknown_choice','crossover_type');
  refused({headroom_db:'0'},'out_of_range','headroom_db');refused({headroom_db:''},'required','headroom_db');refused({layout:'5.1'},'unknown_layout','layout');
  refused({outputs:{...biamp.outputs,low_right:''}},'required','low_right');refused({outputs:{...biamp.outputs,low_right:'1'}},'duplicate_output','low_right');
  refused({outputs:{...biamp.outputs,low_right:'3.5'}},'not_an_integer','low_right');refused({outputs:undefined},'required','high_left');
});
test('2.2 proposal and the older layouts in role form',()=>{
  assert.deepEqual(buildRoleConfiguration(twoSubs),{schema:2,layout:'2.2',outputs:{main_left:1,main_right:2,sub_1:3,sub_2:4},headroom_db:-6,crossover_hz:80,sub_feed:'stereo'});
  assert.deepEqual(buildRoleConfiguration({...twoSubs,layout:'stereo'}),{schema:2,layout:'2.0',outputs:{main_left:1,main_right:2},headroom_db:-6});
  assert.throws(()=>buildRoleConfiguration({...twoSubs,layout:'2.1'}),{code:'unknown_choice',field:'sub_feed'});
  assert.deepEqual(buildRoleConfiguration({...twoSubs,layout:'2.1',sub_feed:'mono'}).outputs,{main_left:1,main_right:2,sub_1:3});
});
test('alignment and correction survive only the same layout on identical outputs',()=>{
  const extra={alignment:{sub_1:{trim_db:-3,delay_ms:2,invert:true}},correction:{main_left:[cut]}},current={...buildRoleConfiguration(twoSubs),...extra};
  const same=buildRoleConfiguration({...twoSubs,headroom_db:'-9'},current);
  assert.deepEqual(same.alignment,extra.alignment);assert.deepEqual(same.correction,extra.correction);assert.notEqual(same.correction,current.correction);
  const swapped={...twoSubs,outputs:{...twoSubs.outputs,sub_1:'4',sub_2:'3'}};
  for(const next of [buildRoleConfiguration(biamp,current),buildRoleConfiguration(swapped,current),buildRoleConfiguration(twoSubs,{...buildConfiguration(form),correction:{left:[cut],right:[],sub:[]}})]){
    assert.equal(next.alignment,undefined);assert.equal(next.correction,undefined);
  }
});
test('an accepted split crossover survives until the corner is edited or the routing changes',()=>{
  const crossover={mains_highpass_hz:90,sub_lowpass_hz:70},current={...buildRoleConfiguration(twoSubs),crossover};
  assert.deepEqual(buildRoleConfiguration({...twoSubs,headroom_db:'-9'},current).crossover,crossover);
  assert.equal(buildRoleConfiguration({...twoSubs,crossover_hz:'100'},current).crossover,undefined);
  assert.deepEqual(buildRoleConfiguration(biamp,current).crossover,{tweeter_highpass_hz:2500});
});
test('layout choices are locked to the layout the device policy declares',()=>{
  const values=['stereo','powered-sub-2.1','2.2','bi-amp'];
  for(const state of [null,{},{policy_layout:null}]){const free=layoutChoices(state);assert.deepEqual(free.map(c=>c.value),values);assert.ok(free.every(c=>!c.disabled&&c.reason===null));}
  for(const [policy,value] of [['2.0','stereo'],['2.1','powered-sub-2.1'],['2.2','2.2'],['bi-amp','bi-amp']]){
    const locked=layoutChoices({policy_layout:policy});
    assert.deepEqual(locked.filter(c=>!c.disabled).map(c=>c.value),[value]);
    for(const choice of locked.filter(c=>c.disabled))assert.equal(choice.reason,`the device policy declares ${policy}`);
  }
});
test('direct apply follows the worker policy and waits for a trial',()=>{
  const hardware={binding:{kind:'hardware'},trial:null};
  assert.equal(directApplyAvailable({...hardware,tuning_policy_status:'absent',hardware_apply_available:false}),true);
  assert.equal(directApplyAvailable({...hardware,tuning_policy_status:'present',hardware_apply_available:true}),true);
  for(const state of [null,{},{configuration_readback_available:false,hardware_apply_available:false},{...hardware},
    {...hardware,tuning_policy_status:'present',hardware_apply_available:false},{...hardware,tuning_policy_status:'invalid',hardware_apply_available:false},
    {...hardware,tuning_policy_status:'absent',trial:{proposal_id:'a',seconds_remaining:5}},{...hardware,hardware_apply_available:true,trial:{proposal_id:'a'}},
    {binding:{kind:'file'},tuning_policy_status:'not_applicable',hardware_apply_available:false}])assert.equal(directApplyAvailable(state),false,JSON.stringify(state));
});
test('role, crossover and type mirrors match the worker source',()=>{
  const worker=source('../../garage_audio/audio_config.py');
  assert.match(worker,new RegExp(`^TWEETER_HIGHPASS_MIN_HZ = ${BIAMP_LIMITS.tweeter_highpass_hz[0]}$`,'m'));
  assert.match(worker,new RegExp(`^TWEETER_HIGHPASS_MAX_HZ = ${BIAMP_LIMITS.tweeter_highpass_hz[1]}$`,'m'));
  assert.ok(worker.includes(`'woofer_lowpass_hz': (${BIAMP_LIMITS.woofer_lowpass_hz.join(', ')})`));
  assert.match(worker,new RegExp(`^MAX_CHANNELS = ${MAX_OUTPUT}\\b`,'m'));
  const layouts=worker.match(/^LAYOUTS = \{([^}]*)\}/m)[1];
  assert.deepEqual([...layouts.matchAll(/'([^']+)': \(([^)]*)\)/g)].map(([,name,roles])=>[name,[...roles.matchAll(/'([^']+)'/g)].map(m=>m[1])]),Object.entries(LAYOUT_ROLES));
  const types=worker.match(/^CROSSOVER_TYPES = \{([\s\S]*?)\}$/m)[1];
  assert.deepEqual([...types.matchAll(/'(\w+)':/g)].map(m=>m[1]),CROSSOVER_TYPES);
});
test('EQ_LIMITS keeps the literal shape the Python protection test reads',()=>{
  // Same expression as tests/audio_config_protection.py test_web_limits_match.
  assert.match(source('../audio-config.js'),/export const EQ_LIMITS=\{max_filters:(\d+),gain:\[(-?[\d.]+),(-?[\d.]+)\],q:\[([\d.]+),([\d.]+)\],freq:\[([\d.]+),([\d.]+)\],sub_freq_max:(\d+)\};/);
});

// ---- Panel ----
Object.defineProperty(El.prototype,'elements',{get(){return this.all().filter(el=>['input','select','button'].includes(el.tag));}});
El.prototype.removeAttribute=function(name){delete this.attributes[name];};
const PROPOSAL='ab'.repeat(32),clone=value=>JSON.parse(JSON.stringify(value));
const stereo={layout:'stereo',left:3,right:4,sub:null,crossover_hz:80,headroom_db:-6};
const reported=(configuration,extra={})=>({revision:3,configuration,accepted_for_next_play:configuration,previous:null,loaded:null,load_verification:'not_running',proposal_id:null,
  binding:{kind:'hardware',wiring:'unverified'},policy_layout:null,configuration_required:false,tuning_policy_status:'absent',hardware_apply_available:false,measurement_available:false,
  approval_requirement:'root-held-record',trial:null,pending:[],protection:{limiter_db:-1,soft_clip:false,mains_highpass_hz:null,sub_highpass_hz:20},...extra});
// What a bi-amp host reports before its first configuration: stereo on the woofer pair, Play refused.
const placeholder=(extra={})=>reported(stereo,{policy_layout:'bi-amp',configuration_required:true,...extra});
// A fake worker: remembers proposals and accepts them like audio_config.py does.
async function panel(state,{status={},fail={}}={}){
  const worker={state,calls:[]},proposals={};let tick;
  const api={operation:async(operation,args)=>{
    worker.calls.push([operation,args]);if(fail[operation])throw fail[operation];
    if(operation==='audio.status')return status;
    if(operation==='audio.config.get')return clone(worker.state);
    if(operation==='audio.config.propose'){proposals[PROPOSAL]=clone(args.configuration);return {proposal_id:PROPOSAL,base_revision:worker.state.revision,diff:{},validated:false,approval_requirement:'root-held-record'};}
    if(operation==='audio.config.apply_direct')worker.state={...worker.state,revision:worker.state.revision+1,configuration:proposals[args.proposal_id],accepted_for_next_play:proposals[args.proposal_id],configuration_required:false};
    return {};
  }};
  const real=globalThis.setInterval;let view;
  globalThis.setInterval=callback=>{tick=callback;return 0;};
  try{view=new AudioConfigPanel(api,{host:new El('section')});}finally{globalThis.setInterval=real;}
  view.setAuthenticated(true);await settle();
  const sent=()=>worker.calls.filter(([operation])=>!['audio.config.get','audio.status'].includes(operation));
  return {view,worker,sent,choose:layout=>{view.inputs.layout.value=layout;view.inputs.layout.onchange();},
    type:values=>{for(const [key,value] of Object.entries(values))view.inputs[key].value=value;},
    shown:()=>Object.keys(view.inputs).filter(key=>!view.labels[key].hidden),
    submit:()=>view.form.onsubmit({preventDefault(){}}),
    poll:async()=>{for(let i=0;i<5;i++)tick();await settle();}};
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const BIAMP_OUTPUTS={high_left:'1',high_right:'2',low_left:'3',low_right:'4'};

test('each layout shows one output per role and only its own fields',async()=>{
  const {view,choose,shown}=await panel(reported(stereo));
  assert.deepEqual(shown(),['layout','left','right','crossover_hz','headroom_db']);
  choose('powered-sub-2.1');assert.deepEqual(shown(),['layout','left','right','sub','crossover_hz','headroom_db']);
  choose('2.2');assert.deepEqual(shown(),['layout','left','right','sub','sub_2','crossover_hz','sub_feed','headroom_db']);
  choose('bi-amp');assert.deepEqual(shown(),['layout','high_left','high_right','low_left','low_right','tweeter_highpass_hz','woofer_lowpass_hz','crossover_type','headroom_db']);
  for(const [key,input] of Object.entries(view.inputs)){assert.equal(input.disabled,!shown().includes(key),key);assert.equal(input.id,'audio-config-'+key);}
  assert.equal(view.warning.hidden,false);assert.match(view.warning.textContent,/Check the wiring[^]*can destroy a tweeter/);
  choose('stereo');assert.equal(view.warning.hidden,true);
});
test('choosing bi-amp leaves every output and the required corner empty',async()=>{
  const {view,choose}=await panel(reported(stereo,{protection:{limiter_db:-1,soft_clip:false,mains_highpass_hz:null,sub_highpass_hz:20,tweeter_highpass_hz:2000}}));
  choose('bi-amp');
  for(const key of [...LAYOUT_ROLES['bi-amp'],'tweeter_highpass_hz','woofer_lowpass_hz'])assert.equal(view.inputs[key].value,'',key);
  assert.equal(view.inputs.tweeter_highpass_hz.required,true);assert.equal(view.inputs.tweeter_highpass_hz.min,2000);assert.match(view.warning.textContent,/2000 Hz or higher/);
});
test('without a usable tweeter corner neither button sends a request',async()=>{
  const {view,sent,type,submit,worker}=await panel(placeholder());type(BIAMP_OUTPUTS);
  for(const [corner,message] of [['',/Tweeter high-pass \(Hz\) is required\. Nothing was applied\./],['799',/must be 800 to 8000/]]){
    type({tweeter_highpass_hz:corner});
    for(const action of [submit,()=>view.applyNow.onclick()]){
      view.formError.hidden=true;const before=worker.calls.length;await action();
      assert.equal(worker.calls.length,before);assert.equal(view.formError.hidden,false);assert.match(view.formError.textContent,message);assert.equal(view.feedback.textContent,view.formError.textContent);
    }
  }
  assert.deepEqual(sent(),[]);
});
test('Apply now proposes, validates and applies the exact bi-amp configuration, then rereads',async()=>{
  const {view,sent,type,worker}=await panel(placeholder());
  assert.equal(view.required.hidden,false);assert.equal(view.required.textContent,CONFIGURATION_REQUIRED);assert.equal(view.applyNow.hidden,false);
  type({...BIAMP_OUTPUTS,tweeter_highpass_hz:'2500'});await view.applyNow.onclick();
  const configuration={schema:2,layout:'bi-amp',outputs:{high_left:1,high_right:2,low_left:3,low_right:4},headroom_db:-6,crossover:{tweeter_highpass_hz:2500}};
  assert.deepEqual(sent(),[['audio.config.propose',{configuration}],['audio.config.validate',{proposal_id:PROPOSAL}],['audio.config.apply_direct',{proposal_id:PROPOSAL}]]);
  assert.ok(worker.calls.slice(-2).some(([operation])=>operation==='audio.config.get'));
  assert.equal(view.state.revision,4);assert.equal(view.required.hidden,true);assert.equal(view.card.hidden,true);assert.match(view.feedback.textContent,/^Applied\. Playback is stopped/);
  assert.equal(view.inputs.tweeter_highpass_hz.value,2500);
});
test('all four layouts can be applied from the form',async()=>{
  for(const [layout,values,expected] of [
    ['stereo',{left:'1',right:'2'},{...stereo,left:1,right:2}],
    ['powered-sub-2.1',{left:'1',right:'2',sub:'3'},{...stereo,layout:'powered-sub-2.1',left:1,right:2,sub:3}],
    ['2.2',{left:'1',right:'2',sub:'3',sub_2:'4',sub_feed:'stereo'},{schema:2,layout:'2.2',outputs:{main_left:1,main_right:2,sub_1:3,sub_2:4},headroom_db:-6,crossover_hz:80,sub_feed:'stereo'}],
    ['bi-amp',{...BIAMP_OUTPUTS,tweeter_highpass_hz:'3000',crossover_type:'BW4'},{schema:2,layout:'bi-amp',outputs:{high_left:1,high_right:2,low_left:3,low_right:4},headroom_db:-6,crossover:{tweeter_highpass_hz:3000,type:'BW4'}}]]){
    const {view,worker,choose,type}=await panel(reported(stereo));choose(layout);type(values);await view.applyNow.onclick();
    assert.deepEqual(worker.state.configuration,expected,layout);assert.equal(view.inputs.layout.value,layout);
  }
});
test('a refused step stops the sequence and shows the worker reason',async()=>{
  const refused=reason=>new ApiError({code:'audio_operation_rejected',message:'Audio operation rejected',reason},409);
  const {view,sent,type}=await panel(placeholder(),{fail:{'audio.config.validate':refused('outputs_differ_from_policy')}});
  type({...BIAMP_OUTPUTS,tweeter_highpass_hz:'2500'});await view.applyNow.onclick();
  assert.deepEqual(sent().map(([operation])=>operation),['audio.config.propose','audio.config.validate']);assert.match(view.feedback.textContent,/outputs differ from the root-owned device policy/);
  assert.equal(view.inputs.tweeter_highpass_hz.value,'2500');
});
test('a form older than the accepted configuration is not applied over it',async()=>{
  const {view,worker,sent,type}=await panel(placeholder());type({...BIAMP_OUTPUTS,tweeter_highpass_hz:'2500'});
  worker.state={...worker.state,revision:9};await view.applyNow.onclick();
  assert.deepEqual(sent().map(([operation])=>operation),['audio.config.propose']);assert.match(view.formError.textContent,/changed after this form was read[^]*Nothing was applied/);
});
test('Apply now follows the worker policy; the approval path stays without it',async()=>{
  for(const extra of [{tuning_policy_status:'present'},{trial:{proposal_id:PROPOSAL,seconds_remaining:60}},{binding:{kind:'file',wiring:'virtual'},tuning_policy_status:'not_applicable'}]){
    const {view,submit,sent,type}=await panel(reported(stereo,extra));assert.equal(view.applyNow.hidden,true,JSON.stringify(extra));
    type({headroom_db:'-9'});await submit();assert.deepEqual(sent(),[['audio.config.propose',{configuration:{...stereo,headroom_db:-9}}]]);
    assert.equal(view.card.hidden,false);assert.equal(view.apply.hidden,view.state.binding.kind!=='file');
  }
});
test('the device policy locks the layout and prefills outputs, never the corner',async()=>{
  const {view,shown}=await panel(placeholder());
  assert.equal(view.inputs.layout.value,'bi-amp');assert.ok(shown().includes('tweeter_highpass_hz'));
  assert.deepEqual(view.inputs.layout.children.map(option=>[option.value,option.disabled,option.title]),['stereo','powered-sub-2.1','2.2'].map(value=>[value,true,'the device policy declares bi-amp']).concat([['bi-amp',false,'']]));
  assert.match(view.layoutReason.textContent,/the device policy declares bi-amp/);
  const filled=current=>[...LAYOUT_ROLES['bi-amp'],'tweeter_highpass_hz'].map(key=>current.inputs[key].value);
  assert.deepEqual(filled(view),['','',3,4,'']);
  assert.deepEqual(filled((await panel(placeholder(),{status:{policy_outputs:[1,2,3,4]}})).view),[1,2,3,4,'']);
  // A failed, short or malformed status read costs only the convenience.
  for(const options of [{fail:{'audio.status':new Error('unsupported')}},{status:null},{status:{policy_outputs:[1,2]}},{status:{policy_outputs:'1234'}}]){
    const {view:other}=await panel(placeholder(),options);assert.deepEqual(filled(other),['','',3,4,'']);assert.match(other.feedback.textContent,/readback current/);
  }
});
test('an active role-based configuration fills the form and keeps what the form does not show',async()=>{
  const active={...buildRoleConfiguration({...biamp,woofer_lowpass_hz:'2000',crossover_type:'BW4'}),correction:{low_left:[cut]}};
  const first=await panel(reported(active,{policy_layout:'bi-amp'}));
  assert.deepEqual(['high_left','low_right','tweeter_highpass_hz','woofer_lowpass_hz','crossover_type'].map(key=>first.view.inputs[key].value),[1,4,2500,2000,'BW4']);
  first.type({headroom_db:'-9'});await first.view.applyNow.onclick();assert.deepEqual(first.worker.state.configuration,{...active,headroom_db:-9});
  // 2.1 saved in role form by an agent stays in role form.
  const sub={schema:2,layout:'2.1',outputs:{main_left:3,main_right:4,sub_1:5},headroom_db:-6,crossover_hz:80,sub_feed:'mono',correction:{main_left:[cut]}},second=await panel(reported(sub));
  assert.equal(second.view.inputs.layout.value,'powered-sub-2.1');assert.equal(second.view.inputs.sub.value,5);
  second.type({headroom_db:'-9'});await second.view.applyNow.onclick();assert.deepEqual(second.worker.state.configuration,{...sub,headroom_db:-9});
});
test('the poll updates the banner and never overwrites typed values',async()=>{
  const {view,worker,type,poll}=await panel(placeholder()),typed={...BIAMP_OUTPUTS,tweeter_highpass_hz:'2750',headroom_db:'-12'};type(typed);
  worker.state=reported(buildRoleConfiguration(biamp),{revision:4,policy_layout:'bi-amp',trial:{proposal_id:PROPOSAL,seconds_remaining:60}});
  const before=worker.calls.length;await poll();assert.deepEqual(worker.calls.slice(before).map(([operation])=>operation),['audio.config.get']);
  for(const [key,value] of Object.entries(typed))assert.equal(view.inputs[key].value,value,key);
  assert.equal(view.inputs.layout.value,'bi-amp');assert.equal(view.required.hidden,true);assert.equal(view.applyNow.hidden,true);
});
test('a viewer session sees the banner but no form',async()=>{
  const {view}=await panel(placeholder());
  // style.css hides every [data-operator] element in a viewer session; browser.test.js proves it in a browser.
  assert.match(source('../style.css'),/body\[data-access="viewer"\] \[data-operator\][^{]*\{display:none!important\}/);
  for(const el of [view.form,view.card,view.rollback,view.applyNow])assert.equal(el.attributes['data-operator'],'');
  assert.ok(view.form.all().includes(view.applyNow));assert.equal(view.required.attributes['data-operator'],undefined);
});
test('every output field allows the worker range, in both form modes',async()=>{
  const {view,worker,type}=await panel(reported(stereo));
  for(const key of ['left','right','sub','sub_2',...LAYOUT_ROLES['bi-amp']]){assert.equal(view.inputs[key].min,1,key);assert.equal(view.inputs[key].max,MAX_OUTPUT,key);}
  type({left:'13',right:'32'});await view.applyNow.onclick();assert.deepEqual(worker.state.configuration,{...stereo,left:13,right:32});
});
test('the form says which accepted settings a reroute removes, and still applies it',async()=>{
  const active={schema:2,layout:'2.2',outputs:{main_left:1,main_right:2,sub_1:3,sub_2:4},headroom_db:-6,crossover_hz:80,correction:{main_left:[cut]},alignment:{sub_1:{delay_ms:2}}};
  const {view,worker,type}=await panel(reported(active));
  assert.equal(view.removal.hidden,false);assert.equal(view.removal.textContent,'Changing the layout or an output removes the accepted correction and alignment.');
  type({headroom_db:'-9'});await view.applyNow.onclick();assert.deepEqual(worker.state.configuration,{...active,headroom_db:-9});assert.doesNotMatch(view.feedback.textContent,/Removed/);
  type({sub:'4',sub_2:'3'});await view.applyNow.onclick();
  assert.equal(worker.state.configuration.correction,undefined);assert.match(view.feedback.textContent,/^Applied\.[^]* Removed: correction and alignment\.$/);
  assert.equal(view.removal.hidden,true);
});
test('the older form names only what it really drops',async()=>{
  const sub={...stereo,layout:'powered-sub-2.1',sub:5,correction:{left:[cut],right:[],sub:[cut]},crossover:{mains_highpass_hz:90,sub_lowpass_hz:70},mains_delay_ms:1};
  const {view,choose}=await panel(reported(sub));
  // Here a changed output keeps them, so there is nothing to announce.
  assert.equal(view.removal.hidden,true);
  choose('stereo');assert.equal(view.removal.textContent,'Changing to this layout removes the accepted sub correction, mains delay and split crossover.');
  choose('2.2');assert.equal(view.removal.textContent,'Changing the layout or an output removes the accepted correction, mains delay and split crossover.');
  assert.deepEqual(removedSettings(stereo,{...stereo,correction:{left:[],right:[],sub:[]}}),[]);
  // The bi-amp crossover is in the form itself.
  assert.deepEqual(removedSettings(null,buildRoleConfiguration(biamp)),[]);
});
test('a failed reread after a successful apply is not reported as a failed apply',async()=>{
  const fail={},{view,sent,type}=await panel(placeholder(),{fail});type({...BIAMP_OUTPUTS,tweeter_highpass_hz:'2500'});
  fail['audio.config.get']=new Error('offline');await view.applyNow.onclick();
  assert.equal(sent().at(-1)[0],'audio.config.apply_direct');assert.equal(view.feedback.textContent,'Applied; the reread failed, press Read configuration.');assert.equal(view.card.hidden,true);
});
test('a refused field is marked and linked to the error until the next submit',async()=>{
  const {view,type}=await panel(placeholder()),{tweeter_highpass_hz:corner,low_left:woofer}=view.inputs;type(BIAMP_OUTPUTS);
  await view.applyNow.onclick();assert.equal(corner.attributes['aria-invalid'],'true');assert.equal(corner.attributes['aria-describedby'],'audio-config-biamp-warning audio-config-error');
  type({tweeter_highpass_hz:'2500',low_left:''});await view.applyNow.onclick();
  assert.equal(corner.attributes['aria-invalid'],undefined);assert.equal(corner.attributes['aria-describedby'],'audio-config-biamp-warning');
  assert.equal(woofer.attributes['aria-invalid'],'true');assert.equal(woofer.attributes['aria-describedby'],'audio-config-error');
  type({low_left:'3'});await view.applyNow.onclick();assert.equal(woofer.attributes['aria-invalid'],undefined);assert.equal(woofer.attributes['aria-describedby'],undefined);
});
