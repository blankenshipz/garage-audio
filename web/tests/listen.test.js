import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import {topology,wiringSummary,soundHint,stateLabel,sourceLabel,playbackFacts,formatDuration,REASON_HINTS} from '../listen.js';
import {STEREO,SUB21,STANDBY} from './fixtures.js';
const rows=(status,config)=>Object.fromEntries(topology(status,config).rows);
test('2.0 shows two outputs and no crossover or subwoofer',()=>{
  const view=topology(STEREO.status,STEREO.config),table=rows(STEREO.status,STEREO.config);
  assert.equal(view.title,'Stereo (2.0) · full range');
  assert.deepEqual(table,{Device:'Audio interface','Left speaker':'Output 3','Right speaker':'Output 4',Headroom:'−6 dB'});
});
test('2.1 shows the subwoofer output, its crossover and reported headroom',()=>{
  const table=rows(SUB21.status,SUB21.config);
  assert.equal(topology(SUB21.status,SUB21.config).title,'Stereo + powered subwoofer (2.1)');
  assert.equal(table.Subwoofer,'Output 5');assert.equal(table.Crossover,'Speakers above 90 Hz · subwoofer below 70 Hz');assert.equal(table.Headroom,'−9 dB');
  const {crossover,...single}=SUB21.config.configuration;assert.ok(crossover);
  assert.equal(rows(SUB21.status,{...SUB21.config,configuration:single}).Crossover,'80 Hz');
  assert.doesNotMatch(wiringSummary(SUB21.status),/no subwoofer/i);assert.match(wiringSummary(SUB21.status),/subwoofer on output 5/);
});
test('standby is discovery-only and claims no wiring',()=>{
  const view=topology(STANDBY.status,STANDBY.config);
  assert.match(view.title,/Discovery-only standby/);assert.deepEqual(view.rows,[]);assert.deepEqual(playbackFacts(STANDBY.status),[]);
  assert.match(soundHint(STANDBY.status).text,/discovery-only standby/);assert.equal(soundHint(STANDBY.status).sound,false);
  assert.match(sourceLabel(STANDBY.status),/discovery only/);
});
test('layout falls back to status alone, and a configuration that disagrees with it is ignored',()=>{
  assert.equal(rows(SUB21.status,null).Crossover,'Not reported');assert.equal(topology(STEREO.status,null).layout,'stereo');
  assert.equal(topology(STEREO.status,SUB21.config).layout,'stereo');
  assert.equal(topology(STEREO.status,{configuration_readback_available:false,configuration:null}).layout,'stereo');
  assert.equal(topology(null).title,'Speaker layout not reported');
  // The running graph wins over the one accepted for the next Play.
  assert.equal(topology({...STEREO.status,outputs:[3,4]},{...SUB21.config,loaded:STEREO.config.configuration}).layout,'stereo');
});
test('no view names a hard-coded product or fixed wiring',()=>{
  for(const name of readdirSync(new URL('..',import.meta.url)).filter(name=>/\.(js|html)$/.test(name)))
    assert.doesNotMatch(readFileSync(new URL('../'+name,import.meta.url),'utf8'),/fosi|UMC1820|OUT ?3|no subwoofer path/i,name);
});
test('every readiness has a hint that says what to do',()=>{
  const hint=(readiness,extra={})=>soundHint({...STEREO.status,readiness,...extra}).text;
  assert.equal(hint('waiting_for_play'),'Paused? Press Play in Spotify and choose Garage Speakers.');
  assert.match(hint('observation_unavailable'),/Wait a few seconds; if this stays, check/);assert.match(hint('receiver_unavailable'),/choose Garage Speakers/);
  assert.match(hint('network_unavailable'),/restart the audio service/);assert.match(hint('awaiting_source'),/press Pause and then Play/);
  assert.match(hint('paused'),/Press Play/);assert.match(hint('measuring'),/Press Stop/);
  assert.match(hint('playing'),/amplifier/);assert.match(hint('playing',{receiver_volume:0}),/volume is 0%/);
  assert.match(soundHint(null).text,/not answering/);assert.match(hint('something_new'),/not reported/);
});
test('waiting_for_play explains why the last output ended',()=>{
  const hint=reason=>soundHint({...STEREO.status,reason});
  assert.match(hint('capture_connect_failed').text,/music stream could not be reached. Press Play/);assert.equal(hint('capture_connect_failed').link.href,'#diagnostics');
  assert.match(hint('public_silence_only').text,/Output was stopped/);
  assert.equal(hint('tuning_policy_invalid').sound,false);assert.match(hint('tuning_policy_invalid').text,/refused/);
  for(const reason of ['brand_new_reason','constructor'])assert.match(hint(reason).text,/^Paused\? Press Play/);
});
test('every reason the worker can report has a hint',()=>{
  const sources=['audio_container','audio_config','audio_measure'].map(name=>readFileSync(new URL(`../../garage_audio/${name}.py`,import.meta.url),'utf8')).join('\n');
  const found=new Set();
  for(const pattern of [/\b(?:halt|release)\(\s*'([a-z_]+)'/g,/_revert_locked\('[a-z]+', '([a-z_]+)'/g,/halt\('[a-z_]+' if \w+ else '([a-z_]+)'/g])for(const match of sources.matchAll(pattern))found.add(match[1]);
  assert.ok(found.size>25,String(found.size));
  assert.deepEqual([...found].filter(reason=>!REASON_HINTS[reason]),[]);
});
test('receiver volume and play-cap countdown appear only when reported',()=>{
  assert.deepEqual(playbackFacts(SUB21.status),[['Spotify volume','40%'],['Stops automatically in','3:04:02 · press Play again to continue after that']]);
  assert.deepEqual(playbackFacts(STEREO.status),[['Spotify volume','40%']]);
  assert.deepEqual(playbackFacts({...STEREO.status,receiver_volume:null}),[]);
  assert.equal(formatDuration(59.9),'0:59');assert.equal(formatDuration(-1),'0:00');
});
test('state labels never report playback from an unknown readiness',()=>{
  assert.equal(stateLabel(null),'Audio service not answering');assert.equal(stateLabel({readiness:'x'}),'State not reported');
  assert.equal(stateLabel({device_mode:'standby',readiness:'playing'}),'Discovery-only standby');assert.equal(stateLabel(SUB21.status),'Playing');
});
