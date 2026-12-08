import {test} from 'node:test';
import assert from 'node:assert/strict';
import {EQ_LIMITS,buildConfiguration,formatValue,limitsText} from '../audio-config.js';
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
