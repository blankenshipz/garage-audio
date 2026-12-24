import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {El} from './dom.js';
import {RoomCrossoverPanel,SPEED_OF_SOUND_M_S,METERS_PER_FOOT,REPOSITION_ONLY,CUT_ONLY_CANDIDATE,SAFETY_RULE,BOUNDARIES,TOPOLOGIES,SLOPES,MODES_FRAME,MODES_FREQUENCY_TICKS,feetToMeters,metersToFeet,computeRoomModes,computeSbirNulls,recommendPlacement,
  renderRoomModesSvg,computeTweeterFloorHz,recommendPolarity,computeSubwooferDelayMs,validateCrossoverSummary,buildCrossoverPlan,placementPrompt,crossoverPrompt,servedRoom,servedSbir,featureAdvice} from '../room_crossover.js';

const read=path=>readFileSync(new URL(path,import.meta.url),'utf8');
const SCRIPT='<script>alert(1)</script>',XSS='<img src=x onerror=alert(1)>',READY={ready:true,hint:''},OPERATOR={authenticated:true,canMutate:true,chat:READY};
const near=(a,b,by=1e-9)=>assert.ok(Math.abs(a-b)<=by,`${a} is not ${b}`);
const failure=(code,status,message='Refused')=>Object.assign(new Error(message),{code,status,requirements:[]});
const mode=(room,label)=>room.modes.find(item=>item.label===label);
const codes=config=>validateCrossoverSummary(config).violations.map(({code})=>code);
const later=()=>{let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};};

// Runs an expression on the Python modules that the page has to agree with. null without python3.
const PYTHON=spawnSync('python3',['--version']).status===0;
function python(expression,input){
  const run=spawnSync('python3',['-B','-c',`import json,sys\nfrom garage_audio import room_acoustics as ra, crossover_advisor as ca\ndata=json.load(sys.stdin)\nprint(json.dumps(${expression}))`],{cwd:fileURLToPath(new URL('../../',import.meta.url)),input:JSON.stringify(input),encoding:'utf8',maxBuffer:64*1024*1024});
  assert.equal(run.status,0,run.stderr);return JSON.parse(run.stdout);
}
const parity={skip:PYTHON?false:'python3 is not installed'};

const op=(required=[],optional=[])=>({required,optional});
const ALL={'room.modes':op(['length_m','width_m','height_m'],['rt60_s','max_freq_hz']),'room.sbir':op(['front_wall_m'],['side_wall_m','floor_m','ceiling_m']),'room.classify':op(['measurement'],['length_m','width_m','height_m','front_wall_m','side_wall_m']),
  'crossover.topologies':op(),'crossover.design':op(['topology','slope'],['requested_tweeter_hz','tweeter_driver','requested_main_sub_hz']),'crossover.audit':op(['plan']),'acoustic.history':op([],['include_bands'])};
const SNAPSHOT={id:'a'.repeat(32),label:'Sofa',recorded_at:'2026-10-02T12:00:00Z',bands:[[50,80],[500,75],[5000,74]].map(([freq_hz,db])=>({freq_hz,db}))};
const FEATURES=[{kind:'peak',frequency_hz:28.6,relative_db:6,classification:'room_mode_peak',do_not_boost:false,guidance:'Cut it.'},{kind:'dip',frequency_hz:85.8,relative_db:-9,classification:'sbir_null',do_not_boost:true,guidance:'Move the speaker.'}];
const design=(extra={})=>({...buildCrossoverPlan({topology:'biamp-2way',slope:'LR4',tweeter_hpf_hz:2500,tweeter_fs_hz:500,trim_db:-3}),warnings:[],notes:['Ideal drivers.'],junctions:{tweeter:{polarity_band:'tweeter',recommended_polarity:'normal'}},...extra});
// answers: per operation a value, an Error to throw, or a function of the arguments.
function setup({answers={},access=OPERATOR,...options}={}){
  const calls=[],sent=[],host=new El('section'),all={'room.modes':({length_m,width_m,height_m,rt60_s})=>({ok:true,room:computeRoomModes(length_m,width_m,height_m,{rt60S:rt60_s})}),'room.sbir':args=>({ok:true,sbir:computeSbirNulls(args)}),'room.classify':{ok:true,classification:{features:FEATURES,notes:[]}},
    'crossover.topologies':{topologies:TOPOLOGIES},'crossover.design':{ok:true,plan:design()},'crossover.audit':{ok:true,safe:true,violations:[],warnings:[]},'acoustic.history':{snapshots:[SNAPSHOT]},...answers};
  const api={operation:async(name,args)=>{calls.push([name,args]);let answer=all[name];if(typeof answer==='function')answer=await answer(args);if(answer instanceof Error)throw answer;return answer;}};
  const panel=new RoomCrossoverPanel(api,{host,onHandoff:prompt=>{sent.push(prompt);return true;},...options});if(access)panel.setAccess(access);
  const set=values=>{for(const [id,value] of Object.entries(values)){const {input}=panel.fields[id];input.value=String(value);input.onchange();}};
  return {panel,host,calls,sent,answers:all,set,names:()=>calls.map(([name])=>name),press:text=>host.find('button').find(el=>el.textContent===text),badge:()=>host.withClass('room-crossover-badge')[0].textContent};
}
const ROOM={length:6,width:4,height:3,front_wall:1,side_wall:1.5};
const inert=host=>{for(const tag of ['script','img','iframe'])assert.equal(host.find(tag).length,0);assert.ok(host.all().every(el=>!('innerHTML' in el)&&!Object.keys(el.attributes).some(name=>/^on/i.test(name))));};

// ---- room modes ----
test('modes are c/2 * sqrt((nx/L)^2 + (ny/W)^2 + (nz/H)^2) with c = 343 m/s',()=>{
  const room=computeRoomModes(6,4,3);assert.equal(SPEED_OF_SOUND_M_S,343);assert.equal(room.speed_of_sound_mps,343);
  for(const [label,hz,kind,axis] of [['(1,0,0)',28.58,'axial','length'],['(0,1,0)',42.88,'axial','width'],['(0,0,1)',57.17,'axial','height'],['(2,0,0)',57.17,'axial','length'],['(1,1,0)',51.53,'tangential',null],['(1,1,1)',76.96,'oblique',null]]){const found=mode(room,label);assert.deepEqual([found.frequency_hz,found.kind,found.axis],[hz,kind,axis],label);}
  for(const {indices:[x,y,z],frequency_hz} of room.modes)near(frequency_hz,343/2*Math.hypot(x/6,y/4,z/3),.0051);
  assert.equal(room.lowest_mode_hz,28.58);assert.ok(room.modes.every((item,i)=>!i||item.frequency_hz>=room.modes[i-1].frequency_hz));assert.ok(room.modes.at(-1).frequency_hz<=300);
  assert.equal(room.mode_count,room.modes.length);for(const kind of ['axial','tangential','oblique'])assert.equal(room.mode_counts[kind],room.modes.filter(item=>item.kind===kind).length);
});
test('the Schroeder frequency is 2000 * sqrt(RT60 / V), and an assumed RT60 says so',()=>{
  assert.deepEqual(computeRoomModes(6,4,3).schroeder,{frequency_hz:166.67,rt60_s:.5,rt60_source:'default_estimate'});assert.deepEqual(computeRoomModes(6,4,3,{rt60S:.4}).schroeder,{frequency_hz:149.07,rt60_s:.4,rt60_source:'given'});
});
test('feet are 0.3048 m, and a room in feet has the same modes',()=>{
  assert.equal(METERS_PER_FOOT,.3048);near(feetToMeters(10),3.048);near(metersToFeet(3.048),10);near(metersToFeet(feetToMeters(17.3)),17.3);
  assert.equal(mode(computeRoomModes(...[20,14,8].map(feetToMeters)),'(1,0,0)').frequency_hz,28.13);
});
test('coinciding axial modes and whole-number proportions are warnings',()=>{
  const cube=computeRoomModes(3,3,3);assert.equal(cube.ratios.in_bolt_area,false);assert.equal(cube.ratio_warnings.length,3);assert.ok(cube.axial_clusters.some(pair=>pair.coincident));assert.deepEqual(cube.degenerate_modes[0],{frequency_hz:57.17,modes:['(0,0,1)','(0,1,0)','(1,0,0)']});assert.match(cube.warnings.join('\n'),/coincide[^]*outside the approximate Bolt area/);
});
test('rooms that cannot be calculated are refused',()=>{
  for(const room of [[0,4,3],[-6,4,3],[6,4],[6,4,NaN],['6',4,3],[51,4,3],[6,4,Infinity]])assert.throws(()=>computeRoomModes(...room),RangeError);
  for(const options of [{rt60S:0},{maxFreqHz:5000},{speedOfSoundMps:0}])assert.throws(()=>computeRoomModes(6,4,3,options),RangeError);assert.throws(()=>computeRoomModes(50,50,50,{maxFreqHz:1000}),/too many modes/);
});

// ---- boundary nulls ----
test('a null is at c/(4d) and at its 3rd and 5th multiple',()=>{
  const {boundaries,nulls}=computeSbirNulls({front_wall:1.5});assert.deepEqual(boundaries,[{boundary:'front_wall',distance_m:1.5,null_hz:57.17,reinforcement_hz:114.33}]);
  assert.deepEqual(nulls.map(({harmonic,order,frequency_hz})=>[harmonic,order,frequency_hz]),[[1,1,57.17],[3,2,171.5],[5,3,285.83]]);
  assert.deepEqual(computeSbirNulls({front_wall:5}).nulls.slice(0,2).map(({harmonic,frequency_hz})=>[harmonic,frequency_hz]),[[3,51.45],[5,85.75]],'17.15 Hz is below the range, its multiples are not');
  assert.deepEqual(computeSbirNulls({frontWallM:1,side_wall_m:null}).boundaries,computeSbirNulls({front_wall:1}).boundaries);
});
test('every null is reposition only, whatever the boundary and the multiple',()=>{
  assert.equal(REPOSITION_ONLY,'reposition only — do not boost');
  const {nulls}=computeSbirNulls({front_wall:1,side_wall:1.5,floor:.9,ceiling:2.1});assert.deepEqual(new Set(nulls.map(item=>item.boundary)),new Set(BOUNDARIES));assert.ok(nulls.some(item=>item.harmonic===3)&&nulls.some(item=>item.harmonic===5));
  for(const item of nulls){assert.equal(item.guidance,REPOSITION_ONLY);assert.equal(item.do_not_boost,true);assert.equal(item.action,'reposition_only');assert.match(item.suggestion,/^(Move the speaker|Change the height)/);assert.ok(!Object.keys(item).some(key=>/gain|_db$/.test(key)));}
  assert.match(SAFETY_RULE,/Never boost a null/);
});
test('equal distances give a warning that asks for a move, not for a boost',()=>{
  const {coincidences,warnings}=computeSbirNulls({front_wall:1,side_wall:1.04});assert.deepEqual(coincidences[0].boundaries,['front_wall','side_wall']);assert.match(warnings[0],/asymmetric offsets[^]*Do not boost/);assert.deepEqual(computeSbirNulls({front_wall:1,side_wall:1.5}).warnings,[]);
});
test('bad distances and boundaries are refused',()=>{for(const value of [{},null,{front_wall:0},{front_wall:-1},{front_wall:NaN},{front_wall:'1'},{front_wall:51},{sofa:1}])assert.throws(()=>computeSbirNulls(value),RangeError);});
test('only a peak of a room mode may be cut; every dip is reposition only',()=>{
  assert.equal(CUT_ONLY_CANDIDATE,'cut-only EQ candidate');assert.equal(featureAdvice(FEATURES[0]).text,CUT_ONLY_CANDIDATE);assert.match(featureAdvice({kind:'peak',classification:'unexplained_peak'}).text,/do not boost/);
  for(const feature of [FEATURES[1],{...FEATURES[0],do_not_boost:true},{...FEATURES[0],kind:'dip'},{...FEATURES[0],relative_db:-3},{},null])assert.equal(featureAdvice(feature).text,REPOSITION_ONLY);
});

// ---- placement ----
test('placement names problems first and never suggests a boost',()=>{
  const bad=recommendPlacement(6,4,3,{frontWallM:1,sideWallM:1.02,listenerFromFrontM:3});assert.deepEqual(bad.map(item=>item.priority),[1,2,3]);assert.deepEqual(bad.map(item=>item.topic).sort(),['boundary_offsets','listening_position','speaker_spacing']);
  assert.match(bad.find(item=>item.topic==='listening_position').problem,/near the middle, a modal null/);assert.match(bad.find(item=>item.topic==='boundary_offsets').problem,/too alike/);
  const spread=recommendPlacement(6,4,3,{frontWallM:.6,sideWallM:1.1,listenerFromFrontM:2.28});assert.equal(spread.find(item=>item.topic==='listening_position').problem,null);assert.equal(spread.find(item=>item.topic==='boundary_offsets').title,'Keep the different wall distances');
  const plain=recommendPlacement(6,4,3);assert.ok(plain.every(item=>item.problem===null));assert.match(plain[0].detail,/38% of the room length from the front wall, 2\.28 m/);assert.doesNotMatch(JSON.stringify([bad,spread,plain]),/boost/i);
  for(const place of [{frontWallM:6},{sideWallM:4},{listenerFromFrontM:7},{frontWallM:2,listenerFromFrontM:1}])assert.throws(()=>recommendPlacement(6,4,3,place),RangeError);
});

// ---- the same numbers and rules as Python ----
test('modes, nulls and placement are those of garage_audio/room_acoustics.py, field by field',parity,()=>{
  const rooms=[[6,4,3],[3.2,3.2,3.2],[5.5,3.5,2.4],[7.32,4.27,2.44],[6.1,6,3.05],[12,8,4]],walls=[[1,1.5,.9,1.4],[.6,.61,.6,1.8],[2,.8,null,null],[.45,null,1,null]],places=[[1,1.02,3],[.6,1.1,2.28],[null,null,null],[null,.9,1.5],[.4,null,.6],[.9,.3,2.4]];
  const served=python("{'modes':[ra.analyze_room_modes(*r,rt60_s=t) for r in data['rooms'] for t in (None,0.35)],'sbir':[ra.analyze_sbir(*w) for w in data['walls']],'placement':[ra.recommend_placement(*r,front_wall_m=f,side_wall_m=s,listener_from_front_m=l)['suggestions'] for r in data['rooms'] for f,s,l in data['places']]}",{rooms,walls,places});
  assert.deepEqual(rooms.flatMap(room=>[null,.35].map(rt60S=>computeRoomModes(...room,{rt60S}))),served.modes);
  walls.forEach(([front_wall,side_wall,floor,ceiling],i)=>{const {nulls,...rest}=computeSbirNulls({front_wall,side_wall,floor,ceiling});assert.deepEqual(rest,served.sbir[i]);for(const item of rest.boundaries)if(item.null_hz>=20&&item.null_hz<=300)assert.ok(nulls.some(other=>other.boundary===item.boundary&&other.harmonic===1&&other.frequency_hz===item.null_hz));});
  // The page leaves out the subwoofer positions, and values_m, which repeats numbers of the text.
  const own=rooms.flatMap(room=>places.map(([frontWallM,sideWallM,listenerFromFrontM])=>recommendPlacement(...room,{frontWallM,sideWallM,listenerFromFrontM})));
  const known=served.placement.map(items=>items.filter(item=>own[0].some(({topic})=>topic===item.topic)).map(({values_m,...item},i)=>({...item,priority:i+1})));assert.ok(known.every(items=>items.length===3));assert.deepEqual(own,known);
});
test('polarity, delay and the audit agree with garage_audio/crossover_advisor.py',parity,()=>{
  const slopes=Object.keys(SLOPES),pairs=[[3,2],[2,3],[2.5,2.5],[1,4.37],[.5,12]];
  const plans=TOPOLOGIES.flatMap(topology=>slopes.flatMap(slope=>[[500,2500,-3],[1500,2500,0],[500,700,0],[500,2500,2]].map(([tweeter_fs_hz,tweeter_hpf_hz,trim_db])=>({topology,slope,tweeter_fs_hz,tweeter_hpf_hz,trim_db,main_sub_hz:80,total_delay_ms:{main:0,sub:2.5}})))).map(buildCrossoverPlan);
  const served=python("{'polarity':{s:ca.advise_crossover('biamp-2way',slope=s)['junctions'] for s in data['slopes']},'delay':[ca.advise_subwoofer_alignment(m,s,80) for m,s in data['pairs']],'safe':[ca.audit_crossover_plan(p)['safe'] for p in data['plans']]}",{slopes,pairs,plans});
  for(const slope of slopes)for(const junction of Object.values(served.polarity[slope]))assert.equal(junction.recommended_polarity,recommendPolarity(slope),slope);
  pairs.forEach(([main,sub],i)=>{const own=computeSubwooferDelayMs(main,sub);for(const key of Object.keys(own))assert.deepEqual(own[key],served.delay[i][key],key);});
  assert.deepEqual(plans.map(plan=>validateCrossoverSummary(plan).safe),served.safe);assert.ok(served.safe.includes(true)&&served.safe.includes(false));
});

// ---- chart ----
test('the chart is SVG only, with axial modes, nulls and the Schroeder frequency',()=>{
  const {createElement,createElementNS}=document,spaces=new Set();let svg;const room=computeRoomModes(6,4,3),sbir=computeSbirNulls({front_wall:1,side_wall:1.5});
  try{document.createElement=()=>assert.fail('an HTML element in the chart');document.createElementNS=(space,tag)=>{spaces.add(space);return createElementNS(space,tag);};svg=renderRoomModesSvg(room,sbir);}finally{Object.assign(document,{createElement,createElementNS});}
  assert.deepEqual([...spaces],['http://www.w3.org/2000/svg']);assert.equal(svg.tag,'svg');assert.equal(svg.attributes.role,'img');assert.match(svg.attributes['aria-label'],/20 to 300 Hz/);assert.match(svg.attributes.viewBox,/^0 0 520 /);
  assert.equal(svg.withClass('mode-axial').length,room.mode_counts.axial);assert.equal(svg.withClass('mode').length,room.mode_counts.axial);assert.equal(svg.withClass('sbir-null').length,sbir.nulls.length);assert.deepEqual(svg.withClass('row-label').map(el=>el.textContent),['Length','Width','Height','Side wall null','Front wall null'],'the boundary with the lowest null first');
  for(const mark of svg.withClass('mode-axial'))assert.match(mark.text(),/^Axial mode .*cut-only EQ candidate$/);for(const mark of svg.withClass('sbir-null'))assert.match(mark.text(),/quarter-wave null, .*: reposition only — do not boost$/);
  assert.equal(svg.withClass('schroeder-line').length,1);assert.equal(svg.withClass('schroeder-label')[0].textContent,'Schroeder 166.7 Hz');assert.equal(svg.withClass('grid-frequency').length,MODES_FREQUENCY_TICKS.length);
  for(const line of [...svg.withClass('mode'),...svg.withClass('schroeder-line')]){const x=Number(line.attributes.x1);assert.ok(x>=MODES_FRAME.left&&x<=MODES_FRAME.right);}
});
test('tangential and oblique modes on request; a Schroeder frequency off the chart points there',()=>{
  const room=computeRoomModes(6,4,3),all=renderRoomModesSvg(room,[],{showAll:true});for(const kind of ['axial','tangential','oblique'])assert.equal(all.withClass(`mode-${kind}`).length,room.mode_counts[kind]);
  for(const [schroederHz,text] of [[400,'Schroeder 400 Hz →'],[10,'Schroeder 10 Hz ←']]){const svg=renderRoomModesSvg(room,[],{schroederHz});assert.equal(svg.withClass('schroeder-line').length,0);assert.equal(svg.withClass('schroeder-label')[0].textContent,text);}
  for(const value of [null,undefined,[],'x',{modes:null},[null,{frequency_hz:'x'}]])assert.equal(renderRoomModesSvg(value,value).withClass('mode').length,0);
});
test('hostile text in the chart stays text',()=>{
  const svg=renderRoomModesSvg([{frequency_hz:50,kind:'axial',axis:'length',label:XSS}],[{frequency_hz:80,boundary:SCRIPT,harmonic:1}],{title:SCRIPT});inert(svg);assert.equal(svg.find('title')[0].textContent,SCRIPT);assert.ok(svg.withClass('mode')[0].text().includes(XSS));assert.ok(svg.withClass('sbir-null')[0].text().includes(SCRIPT));
});

// ---- crossover rules ----
test('the tweeter floor is the higher of 800 Hz and twice the resonance',()=>{
  for(const [fs,floor] of [[300,800],[400,800],[401,802],[500,1000],[1000,2000],[0,800],[undefined,800],[null,800],[NaN,800],[-900,800],[Infinity,800],['1000',800]])assert.equal(computeTweeterFloorHz(fs),floor,String(fs));
  for(let fs=1;fs<5000;fs+=37)assert.ok(computeTweeterFloorHz(fs)>=Math.max(800,2*fs));
});
test('second-order slopes invert, the others do not, in any case',()=>{
  for(const [polarity,slopes] of [['inverted',['LR2','BW2']],['normal',['LR4','LR8','BW4']]])for(const slope of slopes)for(const text of [slope,slope.toLowerCase(),` ${slope[0]}${slope.slice(1).toLowerCase()} `])assert.equal(recommendPolarity(text),polarity,text);
  for(const slope of ['LR3','',null,undefined,2,'constructor'])assert.equal(recommendPolarity(slope),null);
});
test('the closer source is delayed, and no delay is negative',()=>{
  const closerSub=computeSubwooferDelayMs(3.43,1.715),closerMain=computeSubwooferDelayMs(1.715,3.43),same=computeSubwooferDelayMs(2,2);
  assert.deepEqual([closerSub.delay_source,closerSub.delay_ms,closerSub.total_delay_ms],['sub',5,{main:0,sub:5}]);assert.deepEqual([closerMain.delay_source,closerMain.delay_ms,closerMain.total_delay_ms],['main',5,{main:5,sub:0}]);assert.deepEqual([same.delay_source,same.delay_ms],['none',0]);
  for(const main of [.1,1,2.7,9,100])for(const sub of [.1,1,2.7,9,100]){const {delay_ms,total_delay_ms}=computeSubwooferDelayMs(main,sub);assert.ok([delay_ms,...Object.values(total_delay_ms)].every(value=>value>=0));}
  for(const pair of [[0,1],[1,-1],[NaN,1],['1',1],[1,101],[1]])assert.throws(()=>computeSubwooferDelayMs(...pair),RangeError);
});
const SAFE={topology:'biamp-2way-sub',slope:'LR4',tweeter_fs_hz:500,tweeter_hpf_hz:2500,main_sub_hz:80,trim_db:-3,total_delay_ms:{main:0,sub:2.5}};
test('valid cut-only settings pass, also at the limits, in camelCase and as a whole plan',()=>{
  for(const config of [SAFE,{...SAFE,tweeter_hpf_hz:1000,trim_db:0},{topology:'biamp-2way',slope:'LR2',tweeterFsHz:300,tweeterHpfHz:800,trimDb:-1},{topology:'2.1',slope:'bw4',main_sub_hz:80},{topology:'2.0',slope:'LR4'},...TOPOLOGIES.map(topology=>buildCrossoverPlan({...SAFE,topology}))]){const result=validateCrossoverSummary(config);assert.deepEqual([result.ok,result.safe,result.violations],[true,true,[]]);}
  const result=validateCrossoverSummary(SAFE);assert.equal(result.tweeterFloorHz,1000);assert.equal(result.recommendedPolarity,'normal');assert.equal(validateCrossoverSummary({...SAFE,slope:'LR2'}).recommendedPolarity,'inverted');
});
test('each unsafe setting is a violation of its own',()=>{
  for(const [change,code,message] of [[{tweeter_hpf_hz:undefined},'missing_tweeter_hpf',/no high-pass filter/],[{tweeter_hpf_hz:999},'tweeter_hpf_below_floor',/999 Hz is below the protection floor of 1000 Hz/],[{tweeter_fs_hz:undefined,tweeter_hpf_hz:799},'tweeter_hpf_below_floor',/floor of 800 Hz/],[{tweeter_hpf_hz:'2500'},'invalid_tweeter_hpf',/above 0/],
    [{tweeter_fs_hz:-1},'invalid_tweeter_fs',/resonance/],[{trim_db:.1},'positive_trim',/boost/],[{gain_db:3},'positive_trim',/gain_db of \+3\.00 dB is a boost/],[{bands_db:[{gainDb:1}]},'positive_trim',/boost/],[{trim_db:NaN},'invalid_trim',/number/],[{total_delay_ms:{sub:-.5}},'negative_delay',/-0\.5 ms is negative/],[{sub_delay_ms:-1},'negative_delay',/negative/],
    [{slope:'LR6'},'unsupported_slope',/LR2, LR4, LR8, BW2, BW4/],[{topology:'3way'},'unsupported_topology',/one of: 2\.0/],[{main_sub_hz:3000},'invalid_main_sub',/below the tweeter/]]){
    const result=validateCrossoverSummary({...SAFE,...change});assert.deepEqual([result.ok,result.safe,result.violations.map(item=>item.code)],[false,false,[code]],JSON.stringify(change));assert.match(result.violations[0].message,message);
  }
  assert.deepEqual(codes({topology:'biamp-2way',slope:'LR4',crossover_hz:2500}),['missing_tweeter_hpf'],'a crossover alone is not a high-pass');
  assert.deepEqual(codes({topology:'x',slope:'x',tweeter_hpf_hz:100,trim_db:6,delay_ms:-2}),['unsupported_topology','unsupported_slope','tweeter_hpf_below_floor','positive_trim','negative_delay'],'one problem does not hide another');
});
test('a plan is judged by its filters, and nothing unreadable passes or throws',()=>{
  const bare=design();delete bare.camilladsp_filters.tweeter_highpass;assert.deepEqual(codes(bare),['missing_tweeter_hpf']);const low=design();low.camilladsp_filters.tweeter_highpass.parameters.freq=500;assert.deepEqual(codes(low),['tweeter_hpf_below_floor']);
  const gentle=design();gentle.camilladsp_filters.tweeter_highpass={type:'Biquad',parameters:{type:'HighpassFO',freq:2500}};assert.deepEqual(codes(gentle),['tweeter_hpf_too_gentle']);assert.deepEqual(codes(design({safety_checks:{limiter_required:false}})),['safety_check_off']);
  const loop={...SAFE};loop.self=loop;for(const value of [undefined,null,'x',3,[],{},loop])assert.equal(validateCrossoverSummary(value).safe,false);
});

// ---- prompts and answers ----
test('prompts hold the numbers and the limits, and are not made from bad input',()=>{
  const place=placementPrompt({room:[6,4,3],distances:{front_wall:1},listenerM:2.3,rt60S:.4});for(const pattern of [/length 6\.00 m \(19\.7 ft\)/,/Speaker to front wall: 1\.00 m/,/Listener to front wall: 2\.30 m/,/RT60: 0\.4 s/,/reposition only\. Never boost/,/cut-only EQ/,/Do not apply anything and do not play any sound/])assert.match(place,pattern);
  const cross=crossoverPrompt({...SAFE,main_distance_m:3,sub_distance_m:2});for(const pattern of [/bi-amp crossover for the speaker topology biamp-2way-sub/,/at 1000 Hz or higher/,/Cut-only/,/0 ms or more/,/normal polarity for LR4/,/limiter/,/Do not apply anything/])assert.match(cross,pattern);
  assert.match(crossoverPrompt({topology:'biamp-2way',slope:'LR2'}),/not known yet; ask me[^]*at 800 Hz or higher[^]*inverted polarity/);assert.equal(placementPrompt({room:[6,4,0]}),null);for(const config of [{topology:SCRIPT,slope:'LR4'},{topology:'2.1',slope:SCRIPT}])assert.equal(crossoverPrompt(config),null);
});
test('a malformed or foreign server answer is not used, and labels are set by the page',()=>{
  const room=computeRoomModes(6,4,3),sbir=computeSbirNulls({front_wall:1});assert.deepEqual(servedRoom(room,room).modes,room.modes);
  for(const answer of [null,{},{modes:[]},{...room,modes:[{}]},{...room,schroeder:{}},{...room,modes:[{...room.modes[0],kind:XSS}]},computeRoomModes(5,4,3)])assert.equal(servedRoom(answer,room),null);
  for(const answer of [null,{},{boundaries:[]},{boundaries:[{boundary:'floor',null_hz:80}]},{boundaries:[{...sbir.boundaries[0],null_hz:'85'}]},computeSbirNulls({front_wall:2})])assert.equal(servedSbir(answer,sbir),null);
  const permissive={boundaries:[{...sbir.boundaries[0],do_not_boost:false,guidance:'Boost it'}]};assert.ok(servedSbir(permissive,sbir).nulls.every(item=>item.guidance===REPOSITION_ONLY&&item.do_not_boost));
});

// ---- panel: room ----
test('the room form asks for the size, then shows chart, facts, tables and suggestions',()=>{
  const {panel,host,set}=setup();assert.match(panel.roomView.text(),/Enter the length, width and height/);assert.equal(host.find('svg').length,0);set({length:6,width:4,height:3});assert.equal(host.withClass('room-modes-chart').length,1);assert.match(panel.roomView.text(),/Enter the distance to the front wall/);assert.equal(host.withClass('room-crossover-nulls').length,0);
  set(ROOM);const modes=host.withClass('room-crossover-modes')[0],nulls=host.withClass('room-crossover-nulls')[0],expected=computeSbirNulls({front_wall:1,side_wall:1.5}).nulls;
  assert.match(panel.roomView.text(),/Schroeder frequency\n166\.7 Hz\nRT60\n0\.5 s, assumed/);assert.match(modes.text(),/28\.6 Hz\n\(1,0,0\)\naxial, length\ncut-only EQ candidate/);const nullRows=nulls.find('tbody')[0].children;assert.equal(nullRows.length,expected.length);
  for(const row of nullRows)assert.ok(row.text().endsWith('\nreposition only — do not boost'));for(const row of modes.find('tbody')[0].children)assert.ok(row.text().endsWith('\ncut-only EQ candidate'));assert.match(nulls.text(),/85\.8 Hz\nFront wall, 1st quarter-wave\n1\.00 m/);assert.equal(host.withClass('sbir-null').length,expected.length);
  assert.ok(host.withClass('room-crossover-suggestions')[0].children.length>=3);assert.equal(host.withClass('room-crossover-rule')[0].textContent,SAFETY_RULE);
  const axial=modes.find('tbody')[0].children.length;panel.showAll.checked=true;panel.showAll.onchange();assert.ok(host.withClass('room-crossover-modes')[0].find('tbody')[0].children.length>axial);assert.ok(host.withClass('mode-oblique').length>0);
});
test('metres and feet are the same room, and the choice holds for both forms',()=>{
  const {panel,host,set}=setup();set(ROOM);const first=host.withClass('room-crossover-modes')[0].text();set({unit:'ft'});assert.equal(panel.fields.length.input.value,'19.685');assert.equal(panel.fields.length.caption.textContent,'Room length, ft');assert.equal(panel.fields.crossover_unit.input.value,'ft');assert.equal(host.withClass('room-crossover-modes')[0].text(),first);assert.match(host.withClass('room-crossover-nulls')[0].text(),/3\.28 ft/);
  set({length:20});near(panel.meters.length,6.096);set({crossover_unit:'m'});assert.equal(panel.fields.length.input.value,'6.096');assert.equal(panel.fields.width.input.value,'4');assert.equal(panel.fields.length.caption.textContent,'Room length, m');
});
test('a room that is not possible shows the reason and no chart',()=>{
  const {panel,host,set}=setup();for(const [change,reason] of [[{length:.2},/room length must be a number from 1 to 50 m/],[{front_wall:7},/front wall must be less than the room length/],[{floor:3.5},/floor must be less than the room height/],[{rt60:'x'},/RT60 must be/]]){
    set({...ROOM,floor:'',rt60:'',...change});assert.match(panel.roomView.text(),reason);assert.equal(host.find('svg').length,0);assert.equal(panel.askPlacement.disabled,true);
  }
});
test('the chart reads out the nearest mark under the pointer',()=>{
  const {host,set}=setup();set(ROOM);const svg=host.withClass('room-modes-chart')[0],readout=host.withClass('room-modes-readout')[0],idle=readout.textContent;svg.getBoundingClientRect=()=>({left:0,width:MODES_FRAME.width});
  svg.onpointermove({clientX:MODES_FRAME.left});assert.match(readout.textContent,/^Axial mode \(1,0,0\), 28\.6 Hz/);svg.onpointerleave();assert.equal(readout.textContent,idle);
});

// ---- panel: crossover ----
test('the workbench shows floor, polarity, cut-only trim and a delay of 0 ms or more',()=>{
  const {panel,host,set}=setup();set({topology:'biamp-2way-sub',tweeter_fs:500,tweeter_hz:2500,trim:-3,main_distance:3.43,sub_distance:1.715});const view=()=>panel.crossoverView.text();
  for(const pattern of [/Tweeter high-pass ≥ 1 kHz/,/Cut-only trim · −3\.0 dB/,/Delay ≥ 0 ms/,/Tweeter protection floor\n1 kHz/,/Normal tweeter and sub with LR4/,/Delay the subwoofer by 5\.00 ms/])assert.match(view(),pattern);assert.equal(host.withClass('room-crossover-warning').length,0);
  set({sub_distance:5.145});assert.match(view(),/Delay the main speakers by 5\.00 ms/);set({sub_distance:3.43});assert.match(view(),/No delay needed/);set({slope:'LR2'});assert.match(view(),/Inverted tweeter and sub with LR2/);set({slope:'BW4'});assert.match(view(),/Normal tweeter and sub/);
});
test('unsafe input raises an alert that names each violation',()=>{
  const {panel,host,set}=setup();const box=()=>host.withClass('room-crossover-warning')[0];
  for(const [change,badge,reason] of [[{tweeter_hz:900},/Violation: tweeter high-pass below 1 kHz/,/900 Hz is below the protection floor of 1000 Hz/],[{tweeter_hz:''},/Violation: no tweeter high-pass/,/no high-pass filter/],[{trim:2},/Violation: trim is a boost/,/\+2\.00 dB is a boost/]]){
    set({tweeter_fs:500,tweeter_hz:2500,trim:'',...change});assert.equal(box().attributes.role,'alert');assert.match(box().text(),/Safety violation: do not use these settings/);assert.match(box().text(),reason);assert.match(panel.crossoverView.text(),badge);
  }
  set({tweeter_hz:900});assert.equal(box().find('li').length,2);set({tweeter_hz:2500,trim:-1});assert.equal(box(),undefined);
  set({topology:'2.1',main_distance:-2,sub_distance:2});assert.match(panel.crossoverView.text(),/Delay not verified[^]*must be above 0/);assert.doesNotMatch(panel.crossoverView.text(),/Delay ≥ 0 ms/);
});
test('only the fields of the topology are shown, and a hidden one decides nothing',()=>{
  const {panel,set}=setup();const hidden=()=>['tweeter_fs','tweeter_hz','main_sub','main_distance','sub_distance'].map(id=>panel.fields[id].label.hidden);assert.deepEqual(hidden(),[false,false,true,true,true]);set({tweeter_hz:100});assert.match(panel.crossoverView.text(),/Violation/);
  set({topology:'2.1'});assert.deepEqual(hidden(),[true,true,false,false,false]);assert.doesNotMatch(panel.crossoverView.text(),/Violation/);set({topology:'2.0'});assert.deepEqual(hidden(),Array(5).fill(true));assert.match(panel.crossoverView.text(),/No active crossover/);
});

// ---- panel: live operations ----
test('listed operations calculate the room on the server, with the listed arguments',async()=>{
  const {panel,host,calls,set,press,badge}=setup();await panel.refresh({operations:ALL});assert.deepEqual(calls,[['crossover.topologies',{}],['acoustic.history',{include_bands:true}]]);assert.equal(badge(),'Server checks ready');set({...ROOM,rt60:.4});calls.length=0;
  await press('Calculate on the server').onclick();assert.deepEqual(calls,[['room.modes',{length_m:6,width_m:4,height_m:3,rt60_s:.4,max_freq_hz:300}],['room.sbir',{front_wall_m:1,side_wall_m:1.5}]]);assert.match(panel.roomView.text(),/Modes: calculated by server\. Nulls: calculated by server\./);
  assert.ok(host.withClass('room-crossover-nulls')[0].find('tbody')[0].children.every(row=>row.text().endsWith(REPOSITION_ONLY)));set({length:7});assert.match(panel.roomView.text(),/Modes: calculated by this page/,'an edit makes the answer stale');
});
test('a saved measurement is explained: cut a modal peak, move away from a null',async()=>{
  const {panel,host,calls,set,press}=setup();await panel.refresh({operations:ALL});set(ROOM);calls.length=0;await press('Explain peaks and dips').onclick();
  assert.deepEqual(calls,[['room.classify',{measurement:{freqs_hz:[50,500,5000],db:[80,75,74]},length_m:6,width_m:4,height_m:3,front_wall_m:1,side_wall_m:1.5}]]);
  const rows=host.withClass('room-crossover-features')[0].find('tbody')[0].children;assert.match(rows[0].text(),/Room mode peak\ncut-only EQ candidate\nCut it\./);assert.match(rows[1].text(),/SBIR null\nreposition only — do not boost/);
});
test('a design is requested, checked on the page and audited by the server',async()=>{
  const {panel,calls,set,press}=setup();await panel.refresh({operations:ALL});set({tweeter_fs:500,trim:-3});calls.length=0;await press('Design on the server').onclick();
  assert.deepEqual(calls.map(([name])=>name),['crossover.design','crossover.audit']);assert.deepEqual(calls[0][1],{topology:'biamp-2way',slope:'LR4',requested_tweeter_hz:2500,tweeter_driver:{fs_hz:500}});assert.deepEqual(calls[1][1].plan.crossovers,{tweeter_hz:2500});
  assert.match(panel.serverView.text(),/Within the limits checked on this page[^]*Tweeter crossover\n2\.5 kHz[^]*Tweeter trim\n−3\.0 dB[^]*Tweeter polarity\nNormal[^]*Nothing was applied[^]*The server found no violation/);
});
test('an unsafe design or audit is an alert, also when the server calls it safe',async()=>{
  const boost=design({trims_db:{main:0,tweeter:4}}),{panel,answers,set,press}=setup({answers:{'crossover.design':{plan:boost}}});await panel.refresh({operations:ALL});set({tweeter_fs:500});await press('Design on the server').onclick();
  assert.match(panel.serverView.text(),/Violation: do not use this design[^]*\+4\.00 dB is a boost/);assert.equal(panel.serverView.withClass('room-crossover-warning')[0].attributes.role,'alert');
  answers['crossover.design']={plan:design()};set({tweeter_fs:1500,tweeter_hz:3000});await press('Design on the server').onclick();assert.match(panel.serverView.text(),/below the protection floor of 3000 Hz/,'the resonance in the form counts');
  set({tweeter_fs:500,tweeter_hz:2500});for(const audit of [{safe:false,violations:['No limiter']},{safe:true,violations:['No limiter']}]){answers['crossover.audit']=audit;await press('Audit on the server').onclick();assert.match(panel.serverView.text(),/The server found a violation[^]*do not use this plan[^]*No limiter/);}
});
test('settings with a violation are never sent for a design, but can be audited',async()=>{
  const {panel,names,calls,set}=setup();await panel.refresh({operations:ALL});set({tweeter_hz:500});calls.length=0;await panel.design();assert.deepEqual(calls,[]);assert.match(panel.crossoverStatus.textContent,/Nothing was sent/);await panel.audit();assert.deepEqual(names(),['crossover.audit']);
});
test('the topologies of the server limit the choice to known names',async()=>{
  const {panel}=setup({answers:{'crossover.topologies':{topologies:[{id:'2.1'},{topology:'biamp-2way'},XSS,null]}}});await panel.refresh({operations:ALL});assert.deepEqual(panel.topology.input.children.map(el=>el.value),['2.1','biamp-2way']);
  for(const answer of [null,{},[XSS],failure('x',500)]){const other=setup({answers:{'crossover.topologies':answer}});await other.panel.refresh({operations:ALL});assert.equal(other.panel.topology.input.children.length,TOPOLOGIES.length);}
});

// ---- fallback ----
test('a server without the operations is never asked, and the page calculates by itself',async()=>{
  for(const operations of [{},{status:op(),'acoustic.history':op()}]){
    const {panel,host,calls,set,badge}=setup();await panel.refresh({operations});set({...ROOM,tweeter_fs:500,trim:-2});for(const method of ['calculateRoom','classify','design','audit'])await panel[method]();assert.deepEqual(calls,[]);assert.equal(badge(),'Calculated on this page');
    assert.match(host.text(),/does not offer room calculations yet[^]*does not offer crossover design yet/);for(const el of [panel.serverRoomButton,panel.classifyBox,panel.designButton,panel.auditButton])assert.equal(el.hidden,true);
    assert.equal(host.withClass('room-modes-chart').length,1);assert.match(panel.roomView.text(),/Modes: calculated by this page\. Nulls: calculated by this page/);assert.match(panel.crossoverView.text(),/Tweeter high-pass ≥ 1 kHz/);
  }
  const {panel,calls,badge}=setup();await panel.refresh(null);assert.deepEqual(calls,[]);assert.equal(badge(),'Calculated on this page');
});
test('one listed operation is enough for its own button',async()=>{
  const {panel,calls,set}=setup();await panel.refresh({operations:{'room.sbir':ALL['room.sbir'],'crossover.audit':ALL['crossover.audit']}});set(ROOM);await panel.calculateRoom();assert.deepEqual(calls,[['room.sbir',{front_wall_m:1,side_wall_m:1.5}]]);assert.match(panel.roomView.text(),/Modes: calculated by this page\. Nulls: calculated by server/);assert.deepEqual([panel.designButton.hidden,panel.auditButton.hidden],[true,false]);
});
test('a failed, malformed or unknown answer leaves the results of the page and says why',async()=>{
  for(const answer of [failure('unknown_operation',404,'No such operation'),failure('connection_unavailable',0),null,undefined,'x',3,[],{}]){
    const {panel,host,set}=setup({answers:Object.fromEntries(['room.modes','room.sbir','room.classify','crossover.design','crossover.audit'].map(name=>[name,answer]))});await panel.refresh({operations:ALL});set({...ROOM,tweeter_fs:500});await panel.calculateRoom();
    assert.match(panel.roomStatus.textContent,/could not calculate this, so the page did/);assert.match(panel.roomView.text(),/Modes: calculated by this page/);assert.equal(host.withClass('room-modes-chart').length,1);
    await panel.classify();assert.match(panel.classifyView.text(),/could not be explained/);await panel.design();assert.match(panel.crossoverStatus.textContent,/made no design; the check above is from this page/);await panel.audit();assert.match(panel.crossoverStatus.textContent,/did not check the plan/);
    assert.deepEqual([panel.calculating,panel.classifying,panel.designing,panel.auditing],[false,false,false,false]);assert.equal(panel.serverRoomButton.disabled,false);
  }
});
test('an operation with other required arguments is not called',async()=>{
  const {panel,calls,set}=setup(),odd=op(['blueprint']);await panel.refresh({operations:{'room.modes':odd,'crossover.design':odd,'crossover.audit':odd}});set({...ROOM,tweeter_fs:500});await panel.calculateRoom();assert.match(panel.roomStatus.textContent,/other arguments/);await panel.design();assert.match(panel.crossoverStatus.textContent,/other arguments/);await panel.audit();assert.deepEqual(calls,[]);
});

// ---- chat ----
test('the agent buttons send a prompt with the numbers of the form',async()=>{
  const {panel,sent,set,press}=setup(),place=press('Ask agent to optimize speaker placement'),cross=press('Ask agent to design bi-amp crossover');assert.equal(place.disabled,true,'no room yet');assert.equal(cross.disabled,false);set({...ROOM,tweeter_fs:600,tweeter_hz:2200});assert.equal(place.disabled,false);
  await place.onclick();await cross.onclick();assert.equal(sent.length,2);assert.match(sent[0],/optimize the speaker placement[^]*length 6\.00 m[^]*Speaker to side wall: 1\.50 m[^]*Never boost it/);assert.match(sent[1],/design a bi-amp crossover[^]*fs\): 600 Hz[^]*crossover: 2200 Hz[^]*at 1200 Hz or higher/);assert.equal(panel.notice.hidden,true);
});
test('a chat that is busy or not set up is reported',async()=>{
  const {panel,host,sent}=setup({onHandoff:()=>false});await panel.askCrossover.onclick();assert.match(panel.notice.textContent,/Chat cannot take a message now/);panel.setAccess({...OPERATOR,chat:{ready:false,hint:'Set up a provider.'}});assert.equal(panel.askCrossover.disabled,true);assert.match(host.text(),/Set up a provider\./);await panel.handoff('x');assert.deepEqual(sent,[]);
});

// ---- sessions ----
test('locked and view-only sessions send nothing and still calculate here',async()=>{
  for(const access of [null,{authenticated:false,canMutate:false},{authenticated:true,canMutate:false}]){
    const {panel,host,calls,sent,set,badge}=setup({access});await panel.refresh({operations:ALL});panel.capabilities={operations:ALL};set({...ROOM,tweeter_fs:500});for(const method of ['calculateRoom','classify','design','audit'])await panel[method]();await panel.handoff('x');
    assert.deepEqual([calls,sent],[[],[]]);assert.equal(badge(),'Locked · calculated here');assert.equal(panel.access.hidden,false);assert.match(panel.access.textContent,/nlock with the access token/);assert.ok([panel.askPlacement,panel.askCrossover].every(el=>el.disabled));assert.ok([panel.serverRoomButton,panel.classifyBox,panel.designButton,panel.auditButton].every(el=>el.hidden));
    assert.equal(host.withClass('room-modes-chart').length,1);assert.match(panel.crossoverView.text(),/Tweeter protection floor/);
  }
});
test('locking drops server data and late answers, and keeps what was typed',async()=>{
  const room=later(),plan=later(),classes=later(),{panel,calls,answers,set}=setup();await panel.refresh({operations:ALL});set({...ROOM,tweeter_fs:500});await panel.design();assert.ok(panel.plan&&panel.auditResult);
  Object.assign(answers,{'room.modes':()=>room.promise,'crossover.design':()=>plan.promise,'room.classify':()=>classes.promise});const pending=[panel.calculateRoom(),panel.design(),panel.classify()];assert.ok(panel.serverRoomButton.disabled&&panel.designButton.disabled&&panel.classifyButton.disabled);
  panel.setAccess({authenticated:false,canMutate:false});const count=calls.length;room.resolve({room:computeRoomModes(6,4,3)});plan.resolve({plan:design()});classes.resolve({features:FEATURES});await Promise.all(pending);
  assert.deepEqual([panel.plan,panel.auditResult,panel.servedRoom,panel.servedSbir,panel.classification,panel.capabilities],[null,null,null,null,null,null]);assert.deepEqual(panel.snapshots,[]);assert.equal(calls.length,count,'no audit after the lock');assert.equal(panel.fields.length.input.value,'6');assert.equal(panel.meters.front_wall,1);assert.deepEqual([panel.calculating,panel.designing,panel.classifying],[false,false,false]);
});
test('an ended session is handed back and nothing keeps waiting',async()=>{
  let ended=0;const {panel,answers,set}=setup({onUnauthorized:()=>{ended++;}});await panel.refresh({operations:ALL});set({...ROOM,tweeter_fs:500});for(const name of Object.keys(answers))answers[name]=failure('unauthorized',401);
  await panel.calculateRoom();assert.ok(ended>=1);for(const method of ['classify','design','audit','refresh']){const before=ended;await panel[method]();assert.equal(ended,before+1,method);}assert.deepEqual([panel.calculating,panel.classifying,panel.designing,panel.auditing],[false,false,false,false]);
});

// ---- untrusted text ----
test('hostile answers and messages stay literal text',async()=>{
  const room=computeRoomModes(6,4,3);room.modes=[{...room.modes[0],label:SCRIPT},...room.modes.slice(1)];const {panel,host,answers,set}=setup({answers:{'room.modes':{room:{...room,warnings:[XSS,SCRIPT]}},'room.sbir':args=>({...computeSbirNulls(args),warnings:[XSS]}),'acoustic.history':{snapshots:[{...SNAPSHOT,label:XSS}]},
    'room.classify':{features:[{...FEATURES[0],classification:XSS,guidance:SCRIPT},{kind:SCRIPT,frequency_hz:XSS,relative_db:XSS}],notes:[XSS]},'crossover.design':{plan:design({trims_db:{[SCRIPT]:3},notes:[XSS],warnings:[SCRIPT],junctions:{x:{polarity_band:XSS,recommended_polarity:'normal'}}})},'crossover.audit':{safe:false,violations:[SCRIPT],warnings:[XSS]}}});
  await panel.refresh({operations:ALL});set({...ROOM,tweeter_fs:500});await panel.calculateRoom();await panel.classify();await panel.design();inert(host);
  for(const view of [panel.roomView,panel.classifyView,panel.serverView])for(const text of [SCRIPT,XSS])assert.ok(view.all().some(el=>String(el.textContent).includes(text)));assert.ok(panel.measurement.input.children[0].textContent.includes(XSS));
  for(const name of ['room.modes','room.sbir','room.classify','crossover.design','crossover.audit'])answers[name]=failure('x',409,XSS);await panel.calculateRoom();await panel.classify();await panel.design();for(const el of [panel.roomStatus,panel.crossoverStatus])assert.ok(el.textContent.includes(XSS));assert.ok(panel.classifyView.text().includes(XSS));inert(host);
});
test('room_crossover.js parses no markup, stores nothing, loads nothing external and only calls its operations',()=>{
  const source=read('../room_crossover.js');for(const name of ['innerHTML','outerHTML','insertAdjacentHTML'])assert.equal(source.includes(name),false,name);assert.doesNotMatch(source.replace("'http://www.w3.org/2000/svg'",''),/document\.write|DOMParser|localStorage|sessionStorage|https?:\/\/|import\(|\bfetch\(|\beval\(/);
  assert.deepEqual([...new Set([...source.matchAll(/'((?:room|crossover|target|audit|acoustic|audio|scene|playback)\.[a-z_]+)'/g)].map(match=>match[1]))].sort(),['acoustic.history','crossover.audit','crossover.design','crossover.topologies','room.classify','room.modes','room.sbir']);
});
test('the page has the panel, its deep link and its wiring',()=>{
  const html=read('../index.html'),app=read('../app.js');assert.match(html,/<section id="room-crossover" class="card room-crossover-panel" data-docker><\/section>/);assert.match(html,/href="#room-crossover"/);
  for(const text of ["new RoomCrossoverPanel(api,{host:$('room-crossover'),onUnauthorized:()=>renewSession(),onHandoff:handToChat})",'roomCrossoverPanel?.setAccess(agentAccess)','roomCrossoverPanel?.refresh(capabilities)',"location.hash==='#room-crossover'"])assert.ok(app.includes(text),text);
});
