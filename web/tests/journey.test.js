import {test} from 'node:test';
import assert from 'node:assert/strict';
import {STAGES,stageForTarget,stageGuidance} from '../journey.js';
test('Listen is first, chat is last, and every older deep link still resolves',()=>{
  assert.deepEqual(STAGES,['listen','setup','tune','improve','check','calibration','verify','advanced','connect']);
  for(const [target,stage] of Object.entries({jobs:'calibration',profiles:'improve',diagnostics:'advanced',connect:'connect',tone:'listen',tuning:'tune','audio-configuration':'tune','ma-enrollment':'setup','calibration-lifecycle':'verify'}))assert.equal(stageForTarget(target),stage);
  for(const unknown of ['arbitrary','constructor',''])assert.equal(stageForTarget(unknown),null);
});
test('room and import deep links reveal the correct existing stage',()=>{assert.equal(stageForTarget('room-workspace'),'check');assert.equal(stageForTarget('measurement-import'),'calibration');});
test('stage guidance never equates copying or navigation with agent connection',()=>{
  assert.match(stageGuidance('connect',{authenticated:true}),/without hardware/);assert.match(stageGuidance('calibration',{authenticated:true}),/Choose your room/);assert.match(stageGuidance('connect'),/Unlock/);assert.doesNotMatch(stageGuidance('connect',{authenticated:true}),/agent connected|approved/);
});
test('running cancellation is explained from every stage without sound authority',()=>{
  for(const stage of STAGES){const guidance=stageGuidance(stage,{authenticated:true,job:{state:'running'}});assert.match(guidance,/Cancel remains available/);assert.match(guidance,/no hardware or sound/);}
});
test('superseded and predicted results are not current acoustic success',()=>{
  assert.match(stageGuidance('improve',{authenticated:true,session:{derived_results_superseded:true}}),/superseded/);assert.doesNotMatch(stageGuidance('improve',{authenticated:true}),/verified acoustically|success/);assert.match(stageGuidance('verify',{authenticated:true}),/without hardware/);
});
