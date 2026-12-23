import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {ApiError} from '../api.js';

// Minimal DOM: just what the panel uses.
class El {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.dataset={};this.textContent='';this.hidden=false;this.disabled=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(name,value){this.attributes[name]=value;}
  shown(){return this.hidden?[]:[this,...this.children.flatMap(child=>child.shown())];}
  text(){return this.shown().map(el=>el.textContent).join('\n');}
  buttons(){return this.shown().filter(el=>el.tag==='button');}
}
globalThis.document={createElement:tag=>new El(tag)};
const {TonePanel,toneLabel,groupPresets,filterRows,correctionSummary,blockedReason,compareView,confirmation,COMPARE_NOTE}=await import('../presets.js');

const FLAT={id:'flat',name:'Reference / Flat',kind:'builtin',summary:'No correction EQ',filters:{mains:[],sub:[]}};
const NIGHT={id:'builtin:late-night',name:'Late Night (Reduced Bass)',kind:'builtin',summary:'Trims deep bass',filters:{mains:[{freq:60,q:.7,gain:-6}],sub:[{freq:35,q:.7,gain:-9}]}};
const SAVED={id:'a'.repeat(32),name:'<b>Mine</b>',kind:'saved',verified_acoustically:false};
const PRESETS=[FLAT,NIGHT,SAVED];
const status=(tone,extra={})=>({revision:1,configuration:{},trial:null,direct_changes:{available:true,blocked_by:null},tone:{active:'flat',previous:null,tone_only:false,...tone},...extra});
const settle=()=>new Promise(resolve=>setImmediate(resolve));

async function panel(dsp,{canMutate=true,reply=()=>({changed:true,notes:[]})}={}){
  const calls=[],server={dsp},seen={changed:0,unauthorized:0},host=new El('section');
  const api={operation:async(operation,args)=>{calls.push(args?[operation,args]:[operation]);
    if(operation==='dsp_status')return server.dsp;if(operation==='audio_preset_list')return {presets:PRESETS};return reply(server,operation,args);}};
  const view=new TonePanel(api,{host,onChanged:()=>seen.changed++,onUnauthorized:async()=>{seen.unauthorized++;}});
  view.setAccess({authenticated:true,canMutate});await settle();
  const button=name=>host.buttons().find(el=>el.textContent===name);
  return {view,host,calls,server,seen,button,changes:()=>calls.filter(([operation])=>!['dsp_status','audio_preset_list'].includes(operation))};
}

test('tone labels name built-in presets and call anything else your correction',()=>{
  assert.equal(toneLabel('flat'),'Reference / Flat');assert.equal(toneLabel('builtin:late-night',PRESETS),'Late Night (Reduced Bass)');
  assert.equal(toneLabel('custom',PRESETS),'Your correction');assert.equal(toneLabel(undefined),'Not reported');assert.equal(toneLabel('builtin:later'),'Built-in preset');
});
test('presets are grouped by kind; malformed entries are left out',()=>{
  const groups=groupPresets([...PRESETS,null,{id:1,name:'x',kind:'saved'},{id:'x',name:'x',kind:'other'}]);
  assert.deepEqual(groups.builtin,[FLAT,NIGHT]);assert.deepEqual(groups.saved,[SAVED]);assert.deepEqual(groupPresets(undefined),{builtin:[],saved:[]});
});
test('filter rows show speakers, frequency, Q and gain',()=>{
  assert.deepEqual(filterRows(NIGHT),[['Mains','60 Hz','0.7','−6 dB'],['Subwoofer','35 Hz','0.7','−9 dB']]);
  assert.deepEqual(filterRows(SAVED),[]);assert.deepEqual(filterRows(undefined),[]);
});
test('filter rows name shelves and leave peaking filters as they were',()=>{
  const eq={freq:4000,q:.7,gain:-3},rows=filters=>filterRows({filters:{mains:filters,sub:[{...eq,type:'Lowshelf',freq:80}]}});
  assert.deepEqual(rows([{...eq,type:'Highshelf'},{...eq,type:'Lowshelf',freq:200},{...eq,type:'Peaking'},eq]),[
    ['Mains','High shelf 4000 Hz','0.7','−3 dB'],['Mains','Low shelf 200 Hz','0.7','−3 dB'],
    ['Mains','4000 Hz','0.7','−3 dB'],['Mains','4000 Hz','0.7','−3 dB'],['Subwoofer','Low shelf 80 Hz','0.7','−3 dB']]);
});
test('a filter of an unknown type gets a plain row without a made-up prefix',()=>{
  const eq={freq:4000,q:.7,gain:-3};
  for(const type of ['Notch','highshelf','constructor','__proto__','',null,7,{}])
    assert.deepEqual(filterRows({filters:{mains:[{...eq,type}],sub:[]}}),[['Mains','4000 Hz','0.7','−3 dB']]);
});
test('viewer summary counts filters and claims nothing unread',()=>{
  const eq={freq:60,q:1,gain:-3},config=correction=>({configuration:{layout:'stereo',...(correction&&{correction})}});
  assert.equal(correctionSummary(config()),'Correction: none');assert.equal(correctionSummary(config({left:[],right:[],sub:[]})),'Correction: none');
  assert.equal(correctionSummary(config({left:[eq],right:[],sub:[]})),'Correction: 1 filter');assert.equal(correctionSummary(config({main_left:[eq,eq],sub_1:[eq]})),'Correction: 3 filters');
  assert.equal(correctionSummary(null),'Correction: not reported');assert.equal(correctionSummary({configuration_readback_available:false,configuration:{}}),'Correction: not reported');
});
test('compare is enabled only for a pure tone difference, no trial and allowed direct changes',()=>{
  const both={active:'builtin:late-night',previous:'flat',tone_only:true};
  assert.deepEqual(compareView(status(both),PRESETS),{a:'Reference / Flat',b:'Late Night (Reduced Bass)',enabled:true,reason:null});
  const off=(dsp,pattern,phase)=>{const view=compareView(dsp,PRESETS,phase);assert.equal(view.enabled,false);assert.match(view.reason,pattern);};
  off(status({}),/Nothing to compare yet/);off(status({...both,tone_only:false}),/more than its correction/);
  off(status(both,{trial:{proposal_id:'x'}}),/trial is pending/);off(status(both,{direct_changes:{available:false,blocked_by:'The owner said no.'}}),/^The owner said no\.$/);
  off(status(both,{direct_changes:undefined}),/not available/);off(status(both),/Changing/,'applying');off(null,/not reported/);off({revision:1},/not reported/);
  assert.equal(blockedReason(status({})),null);
});
test('only a custom correction needs a confirmation, and a saved profile does not promise the switch',()=>{
  assert.equal(confirmation(status({}),NIGHT),null);assert.equal(confirmation(status({active:'builtin:late-night'}),FLAT),null);
  assert.equal(confirmation(status({active:'custom'}),NIGHT),'This replaces your measured correction; Switch brings it back one step.');
  assert.match(confirmation(status({active:'custom'}),SAVED),/levels, delays and crossover[^]*Tune/);assert.doesNotMatch(confirmation(status({active:'custom'}),SAVED),/Switch/);
});
test('the panel marks the active preset, applies another one and rereads the result',async()=>{
  const {view,host,calls,seen,button,changes}=await panel(status({}),{reply:(server,_,args)=>{server.dsp=status({active:args.preset,previous:'flat',tone_only:true});return {changed:true,notes:['no subwoofer is routed']};}});
  assert.equal(view.pill.textContent,'Reference / Flat');assert.equal(view.row.attributes.role,'group');
  assert.deepEqual(view.row.children.map(el=>el.attributes['aria-pressed']),['true','false']);assert.ok(host.text().includes(COMPARE_NOTE));
  assert.ok(host.text().includes('also changes levels, delays and crossover'));assert.ok(host.text().includes('<b>Mine</b>'));assert.equal(button('Switch to A').disabled,true);
  const done=button(NIGHT.name).onclick();
  assert.ok(view.row.children.every(el=>el.disabled));button(NIGHT.name).onclick();await done;  // a second press does nothing
  assert.deepEqual(changes(),[['audio_preset_apply',{preset:NIGHT.id}]]);assert.ok(calls.at(-1)[0]==='audio_preset_list');
  assert.equal(view.pill.textContent,NIGHT.name);assert.equal(seen.changed,1);assert.equal(button('Switch to A').disabled,false);
  assert.match(view.feedback.textContent,/is set\. Playback is stopped; press Play in Spotify again\. Note: no subwoofer is routed\./);
  assert.match(host.text(),/Subwoofer\n35 Hz\n0\.7\n−9 dB/);
  await button(NIGHT.name).onclick();assert.equal(changes().length,1);  // already active
});
test('Switch sends one swap',async()=>{
  const {view,button,changes}=await panel(status({active:NIGHT.id,previous:'custom',tone_only:true}),{reply:server=>{server.dsp=status({active:'custom',previous:NIGHT.id,tone_only:true});return {changed:true};}});
  assert.equal(view.pair.textContent,'A: Your correction ⇄ B: Late Night (Reduced Bass)');
  await button('Switch to A').onclick();assert.deepEqual(changes(),[['audio_ab_compare',{action:'swap'}]]);
  assert.equal(view.pill.textContent,'Your correction');assert.equal(view.pair.textContent,'A: Late Night (Reduced Bass) ⇄ B: Your correction');
});
test('a custom correction is replaced only after the inline confirmation',async()=>{
  const {view,button,changes}=await panel(status({active:'custom'}));
  button(NIGHT.name).onclick();assert.equal(view.confirm.hidden,false);assert.match(view.question.textContent,/^This replaces your measured correction/);assert.deepEqual(changes(),[]);
  button('Keep my correction').onclick();assert.equal(view.confirm.hidden,true);assert.deepEqual(changes(),[]);
  button(NIGHT.name).onclick();await button('Replace').onclick();assert.deepEqual(changes(),[['audio_preset_apply',{preset:NIGHT.id}]]);assert.equal(view.confirm.hidden,true);
});
test('a second preset asks again before the correction leaves the previous step',async()=>{
  const {view,button,changes}=await panel(status({active:'custom'}),{reply:(server,_,args)=>{server.dsp=status({active:args.preset,previous:server.dsp.tone.active,tone_only:true});return {changed:true,notes:[]};}});
  button(NIGHT.name).onclick();assert.match(view.question.textContent,/Switch brings it back one step/);await button('Replace').onclick();
  assert.equal(view.pair.textContent,'A: Your correction ⇄ B: Late Night (Reduced Bass)');assert.equal(changes().length,1);
  button(NIGHT.name).onclick();assert.equal(view.confirm.hidden,true);assert.equal(changes().length,1);  // already active: nothing is lost
  button(FLAT.name).onclick();assert.equal(view.confirm.hidden,false);assert.equal(changes().length,1);
  assert.equal(view.question.textContent,'Your correction will no longer be one step away: after this change, Switch cannot bring it back.');
  button('Keep my correction').onclick();assert.equal(view.confirm.hidden,true);assert.equal(changes().length,1);
  button(SAVED.name).onclick();assert.match(view.question.textContent,/Switch cannot bring it back\. This also changes levels, delays and crossover\.$/);
  button(FLAT.name).onclick();await button('Replace').onclick();assert.deepEqual(changes().at(-1),['audio_preset_apply',{preset:FLAT.id}]);assert.equal(changes().length,2);
  await button(NIGHT.name).onclick();assert.equal(view.confirm.hidden,true);assert.equal(changes().length,3);  // previous is not custom: no question
});
test('a preset list reply without presets leaves the panel usable',async()=>{
  const {view,host}=await panel(status({}));
  for(const reply of [{},null,{presets:'x'}]){
    view.api={operation:async operation=>operation==='dsp_status'?status({}):reply};await view.refresh();
    assert.deepEqual(view.presets,[]);assert.equal(view.pill.textContent,'Reference / Flat');assert.equal(host.hidden,false);
  }
});
test('a refusal is explained and nothing is claimed as set',async()=>{
  const {view,button,seen}=await panel(status({}),{reply:()=>{throw new ApiError({code:'audio_operation_rejected',message:'Rejected',details:{reason:'hardware_apply_disabled'}},409);}});
  await button(NIGHT.name).onclick();assert.equal(view.feedback.textContent,'Hardware apply is disabled by the root tuning policy.');
  assert.equal(view.pill.textContent,'Reference / Flat');assert.equal(seen.changed,0);assert.equal(button(NIGHT.name).disabled,false);
});
test('an expired session is renewed and the change is not repeated',async()=>{
  const {button,seen,changes}=await panel(status({}),{reply:()=>{throw new ApiError({code:'unauthorized',message:'x'},401);}});
  await button(NIGHT.name).onclick();assert.equal(seen.unauthorized,1);assert.equal(changes().length,1);
});
test('a new revision or trial rereads the sound; an unchanged poll does not',async()=>{
  const {view,calls}=await panel(status({})),reads=()=>calls.filter(([operation])=>operation==='dsp_status').length;
  await view.setState({revision:1,trial:null});const start=reads();
  await view.setState({revision:1,trial:null});await view.setState(null);assert.equal(reads(),start);
  await view.setState({revision:2,trial:null});assert.equal(reads(),start+1);
  await view.setState({revision:2,trial:{proposal_id:'x'}});assert.equal(reads(),start+2);
});
test('a viewer gets the read-only summary and sends nothing; a locked page shows nothing',async()=>{
  const {view,host,calls}=await panel(status({}),{canMutate:false});
  view.setState({revision:1,configuration:{correction:{left:[{}],right:[{}],sub:[]}}});
  assert.match(host.text(),/Correction: 2 filters\nUnlock with the access token to change settings\./);assert.deepEqual(host.buttons(),[]);assert.deepEqual(calls,[]);
  view.setAccess({authenticated:false,canMutate:false});assert.equal(host.text(),'');
});
test('locking forgets a read error, so it cannot show again after the next unlock',async()=>{
  const {view}=await panel(status({}));view.readError='Old error.';view.render();assert.match(view.feedback.textContent,/Old error/);
  view.setAccess({authenticated:false,canMutate:false});view.setAccess({authenticated:true,canMutate:true});
  assert.equal(view.feedback.textContent,'');  // before the new read has finished
});
test('the module writes text only and keeps no browser state',()=>{
  assert.doesNotMatch(readFileSync(new URL('../presets.js',import.meta.url),'utf8'),/innerHTML|insertAdjacentHTML|localStorage|sessionStorage/);
});
test('a failed read is repeated on the next poll, one at a time, until it succeeds',async()=>{
  for(const failing of ['dsp_status','audio_preset_list']){
    const {view,calls}=await panel(status({})),healthy=view.api,poll=()=>view.setState({revision:2,trial:null});
    const reads=()=>calls.filter(([operation])=>operation==='dsp_status').length,start=reads();
    const busy=()=>{throw new ApiError({message:'Audio worker busy.'},409);};
    const failWith=fail=>({operation:async operation=>{const reply=await healthy.operation(operation);return operation===failing?fail():reply;}});
    view.api=failWith(busy);await poll();assert.equal(reads(),start+1);assert.match(view.feedback.textContent,/busy/);
    await settle();assert.equal(reads(),start+1);  // only a poll repeats it
    let release;view.api=failWith(()=>new Promise((_,reject)=>{release=reject;}));
    const hanging=poll();await settle();assert.equal(reads(),start+2);
    poll();poll();await settle();assert.equal(reads(),start+2);  // no second read beside the hanging one
    release(new ApiError({message:'Audio worker busy.'},409));await hanging;assert.equal(reads(),start+2);
    view.api=healthy;await poll();assert.equal(reads(),start+3);
    assert.equal(view.feedback.textContent,'');assert.equal(view.pill.textContent,'Reference / Flat');assert.ok(view.row.children.every(el=>!el.disabled));
    await poll();await poll();assert.equal(reads(),start+3);
    // Locking during a hanging retry forgets it: its late failure asks for nothing after the next unlock.
    view.api=failWith(busy);await view.setState({revision:3,trial:null});
    view.api=failWith(()=>new Promise((_,reject)=>{release=reject;}));const old=view.setState({revision:3,trial:null});await settle();
    view.setAccess({authenticated:false,canMutate:false});assert.deepEqual([view.reading,view.retry],[false,false]);
    view.api=healthy;view.setAccess({authenticated:true,canMutate:true});await settle();await poll();const after=reads();
    release(new ApiError({message:'Audio worker busy.'},409));await old;await poll();
    assert.equal(reads(),after);assert.equal(view.feedback.textContent,'');
  }
});
