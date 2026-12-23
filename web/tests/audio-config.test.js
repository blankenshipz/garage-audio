import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {BIAMP_LIMITS,CROSSOVER_TYPES,ConfigurationInputError,EQ_LIMITS,LAYOUT_ROLES,buildConfiguration,buildRoleConfiguration,directApplyAvailable,formatValue,layoutChoices,limitsText,refusalText} from '../audio-config.js';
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
  const layouts=worker.match(/^LAYOUTS = \{([^}]*)\}/m)[1];
  assert.deepEqual([...layouts.matchAll(/'([^']+)': \(([^)]*)\)/g)].map(([,name,roles])=>[name,[...roles.matchAll(/'([^']+)'/g)].map(m=>m[1])]),Object.entries(LAYOUT_ROLES));
  const types=worker.match(/^CROSSOVER_TYPES = \{([\s\S]*?)\}$/m)[1];
  assert.deepEqual([...types.matchAll(/'(\w+)':/g)].map(m=>m[1]),CROSSOVER_TYPES);
});
test('EQ_LIMITS keeps the literal shape the Python protection test reads',()=>{
  // Same expression as tests/audio_config_protection.py test_web_limits_match.
  assert.match(source('../audio-config.js'),/export const EQ_LIMITS=\{max_filters:(\d+),gain:\[(-?[\d.]+),(-?[\d.]+)\],q:\[([\d.]+),([\d.]+)\],freq:\[([\d.]+),([\d.]+)\],sub_freq_max:(\d+)\};/);
});
