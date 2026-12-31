import {El} from './dom.js';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import * as cabling from '../cabling.js';
const {ACTION_LOSS_DB,AC_EXPOSURES,AUDIT_CHECKS,CONCEALED_ROUTINGS,CONDUCTORS,CablingAdvisorError,CablingPanel,HUM_RISKS,INTERCONNECT_EXAMPLES,INTERCONNECT_FIELDS,JACKET_RATINGS,MAX_BYTES,MAX_DEPTH,MAX_INPUT_NODES,MAX_KEY,MAX_LISTED,MAX_NODES,MAX_TEXT,ROUTINGS,SAFETY_NOTE,SEVERITIES,SPEAKER_EXAMPLES,SPEAKER_FIELDS,TOPOLOGIES,VERDICTS,
  auditCablingPlan,auditPlanText,axisStep,dampingGauge,errorPayload,evaluateInterconnectRun,evaluateSpeakerRun,humMeter,interconnectPrompt,lossGauge,parsePlanJson,planJson,planOf,relatedOperations,rolloffChart,speakerPrompt}=cabling;

const read=path=>readFileSync(new URL(path,import.meta.url),'utf8');
const SCRIPT='<script>alert(1)</script>',XSS='<img src=x onerror=alert(1)>',QUOTES='"\'><b>\u65e5\u672c \u202e\ud83d\ude00',READY={ready:true,hint:''},OPERATOR={authenticated:true,canMutate:true,chat:READY},LOCKED={authenticated:false,canMutate:false},VIEW_ONLY={authenticated:true,canMutate:false,chat:READY};
const range=count=>Array.from({length:count},(_,i)=>i),copy=value=>structuredClone(value),without=(data,...names)=>Object.fromEntries(Object.entries(data).filter(([name])=>!names.includes(name)));
const close=(value,expected,delta=1e-6)=>assert.ok(Math.abs(value-expected)<=delta,`${value} is not ${expected}`);
// Pseudo-random numbers that are the same in every run, so that a failure can be repeated.
function generator(seed){
  const next=()=>{seed=seed+0x6d2b79f5|0;let t=Math.imul(seed^seed>>>15,1|seed);t=t+Math.imul(t^t>>>7,61|t)^t;return ((t^t>>>14)>>>0)/2**32;};
  const between=(low,high)=>low+(high-low)*next(),whole=(low,high)=>Math.floor(between(low,high+1)),pick=items=>items[Math.floor(next()*items.length)];
  const shuffle=items=>{const own=[...items];for(let i=own.length-1;i>0;i--){const j=whole(0,i);[own[i],own[j]]=[own[j],own[i]];}return own;};
  return {next,between,pick,whole,shuffle,chance:part=>next()<part};
}
// A copy with values at these paths; undefined removes the field.
function changed(changes,data){
  const own=copy(data);
  for(const [path,value] of Object.entries(changes)){const keys=path.split('.'),last=keys.pop(),target=keys.reduce((inner,key)=>inner[key],own);if(value===undefined)delete target[last];else target[last]=value;}
  return own;
}
const at=(data,path)=>path.split('.').filter(Boolean).reduce((inner,key)=>inner[key],data);
const leaves=(value,path='')=>value&&typeof value==='object'?Object.entries(value).flatMap(([key,item])=>leaves(item,path?`${path}.${key}`:key)):[[path,value]];
// The paths of all objects inside, and of the value itself
const objects=(value,path='')=>!value||typeof value!=='object'?[]:[...(Array.isArray(value)?[]:[path]),...Object.entries(value).flatMap(([key,item])=>objects(item,path?`${path}.${key}`:key))];
const joined=(...keys)=>keys.filter(Boolean).join('.');

// ==== inputs, written as JSON text: only that tells 12 from 12.0 ====
// fields: [[name, JSON text]]
const written=fields=>`{${fields.map(([name,text])=>`${JSON.stringify(name)}: ${text}`).join(', ')}}`;
const fieldsOf=payload=>Object.entries(payload).map(([name,value])=>[name,JSON.stringify(value)]);
// One field written in another way; undefined leaves it out.
const rewritten=(fields,name,text)=>[...fields.filter(([key])=>key!==name),...(text===undefined?[]:[[name,text]])];
const LONG='9'.repeat(4300);
const ODD_TEXTS=['null','true','false','NaN','Infinity','-Infinity','-1','0','-0','-0.0','12','12.0','1.2e1','12.5','1e300','1e999','5e-324','9007199254740993','18446744073709551615','18446744073709551616','1e20',LONG,`-${LONG}`,'"12"','"copper"','"COPPER"','""','"\\ud800"','[]','{}','[12]','{"a": 1}',JSON.stringify(XSS)];
const UNKNOWN=['bogus','applied','AWG','constructor','toString','__proto__','1','length','\u00e9'.repeat(41),'\ud83d\ude00'.repeat(41),'k'.repeat(MAX_KEY),'k'.repeat(MAX_KEY+1),'\ud83d\ude00'.repeat(MAX_KEY),SCRIPT];
const spelled=(random,value)=>Number.isInteger(value)?random.pick([`${value}`,`${value}`,`${value}.0`,`${value}e0`]):String(value);
const figure=(random,low,high)=>{const value=random.between(low,high);return spelled(random,Math.min(high,Math.max(low,random.pick([Math.round(value),Number(value.toFixed(1)),Number(value.toFixed(3)),value]))));};
const spread=(random,low,high)=>Math.min(high,Math.max(low,low*(high/low)**random.next())); // even over the powers of ten
const optional=(random,entries,part=.5)=>entries.filter(()=>random.chance(part)).map(([name,make])=>[name,random.chance(.08)?'null':make()]);
const lengthField=(random,longest)=>{const metric=random.chance(.5),far=metric?longest:longest/.3048,own=[metric?'length_m':'length_ft',random.chance(.9)?figure(random,.1,far):spelled(random,spread(random,.05,metric?1000:3280))];return random.chance(.1)?[own,[metric?'length_ft':'length_m','null']]:[own];};
const word=(random,items)=>()=>JSON.stringify(random.pick(items));
function randomSpeaker(random){
  const nominal=random.pick([2,4,6,8,16,random.between(2,16)]);
  return random.shuffle([['awg',String(random.whole(10,22))],...lengthField(random,random.pick([5,20,60])),['nominal_impedance_ohm',spelled(random,nominal)],
    ...optional(random,[['conductor',()=>JSON.stringify(random.pick(['copper','copper','cca']))],['min_impedance_ohm',()=>spelled(random,random.pick([nominal,nominal/2,random.between(.1,nominal)]))],['amp_damping_factor',()=>random.pick([figure(random,1,1000),spelled(random,spread(random,.1,1e6))])],['continuous_power_w',()=>random.pick([figure(random,1,500),spelled(random,spread(random,.001,1e5))])],['routing',word(random,ROUTINGS)],['jacket_rating',word(random,JACKET_RATINGS)]])]);
}
function randomInterconnect(random){
  return random.shuffle([['topology',word(random,TOPOLOGIES)()],...lengthField(random,random.pick([4,10,45])),['source_impedance_ohm',random.pick([figure(random,10,600),figure(random,600,10000),spelled(random,spread(random,.01,1e6))])],['capacitance_pf_per_m',random.pick([figure(random,40,200),spelled(random,spread(random,.1,1e5))])],['parallel_ac_exposure',word(random,AC_EXPOSURES)()],
    ...optional(random,[['load_impedance_ohm',()=>random.pick([figure(random,1000,50000),spelled(random,spread(random,1,1e8))])]])]);
}
// An input with one to three things wrong with it, most of which are refused
function spoiled(random,make,known){
  let own=make(random);
  for(const _ of range(random.pick([1,1,2,3]))){
    const name=random.pick(known),kind=random.next();
    if(kind<.55)own=rewritten(own,name,random.pick(ODD_TEXTS));else if(kind<.7)own=rewritten(own,name);else if(kind<.8)own=rewritten(own,random.pick(UNKNOWN),random.pick(ODD_TEXTS));
    else if(kind<.87)own=rewritten(rewritten(own,'length_m','3'),'length_ft','10.0');else if(kind<.94)own=rewritten(rewritten(own,'length_m',random.pick([undefined,'null'])),'length_ft');
    else own=known===SPEAKER_FIELDS?rewritten(rewritten(own,'nominal_impedance_ohm','4'),'min_impedance_ohm',random.pick(['4.0','4.0000001','8','16.0'])):rewritten(own,'capacitance_pf_per_m','0.0');
  }
  return written(random.shuffle(own));
}
const around=(name,low,high)=>[low,high].flatMap(limit=>[limit,limit*(1-1e-9),limit*(1+1e-9)]).map(value=>[name,String(value)]);
const SPEAKERS=Object.values(SPEAKER_EXAMPLES).map(({payload})=>payload),INTERCONNECTS=Object.values(INTERCONNECT_EXAMPLES).map(({payload})=>payload);
const FULL_SPEAKER=fieldsOf({awg:14,conductor:'copper',length_m:9.5,nominal_impedance_ohm:8,min_impedance_ohm:5.5,amp_damping_factor:150,continuous_power_w:75,routing:'in_wall',jacket_rating:'cl2'});
const FULL_INTERCONNECT=fieldsOf({topology:'unbalanced_rca',length_ft:12.5,source_impedance_ohm:600,load_impedance_ohm:22000,capacitance_pf_per_m:120,parallel_ac_exposure:'fluorescent_ballast'});
const ROOTS=['null','3','4.0','"x"','[]','{}','NaN','{"b": 1, "1": 2}','{"1": 2, "b": 1}','{"2": NaN, "1": Infinity}','{"__proto__": {"awg": 12}}'];
const crossed=(full,names)=>[...names.flatMap(name=>[undefined,...ODD_TEXTS].map(text=>written(rewritten(full,name,text)))),...UNKNOWN.map(name=>written([...full,[name,'1']]))];
const loopPerMetre=(awg,factor=1)=>{const diameter=.127e-3*92**((36-awg)/39);return 2*1.724e-8*factor/(Math.PI*diameter**2/4);};
const near=[-1e-6,-1e-9,1e-9,1e-6].map(part=>1+part); // beside a limit, not on it: there the last bit of pow() would decide
const SPEAKER_TEXTS={
  fixed:[...SPEAKERS.map(payload=>written(fieldsOf(payload))),...ROOTS,...crossed(FULL_SPEAKER,SPEAKER_FIELDS),
    ...[...around('length_m',.01,1000),...around('nominal_impedance_ohm',2,16),...around('min_impedance_ohm',.1,8),...around('amp_damping_factor',.1,1e6),...around('continuous_power_w',.001,1e5)].map(([name,text])=>written(rewritten(rewritten(FULL_SPEAKER,'min_impedance_ohm',undefined),name,text))),...around('length_ft',.04,3280).map(([name,text])=>written(rewritten(rewritten(FULL_SPEAKER,'length_m'),name,text))),
    ...range(15).flatMap(i=>CONDUCTORS.map(conductor=>written(fieldsOf({awg:9+i,conductor,length_m:10,nominal_impedance_ohm:4})))),...ROUTINGS.flatMap(routing=>JACKET_RATINGS.map(jacket_rating=>written(fieldsOf({awg:12,length_ft:20,nominal_impedance_ohm:8,routing,jacket_rating})))),
    ...[10,16,22].flatMap(awg=>[.05,10**(1/20)-1].flatMap(part=>near.map(beside=>written(fieldsOf({awg,length_m:part*4/loopPerMetre(awg)*beside,nominal_impedance_ohm:4})))))],
  valid:range(700).map(seed=>written(randomSpeaker(generator(seed+1)))),
  invalid:range(700).map(seed=>spoiled(generator(seed+10000),randomSpeaker,SPEAKER_FIELDS)),
};
// The length of an unbalanced cable that loses this much at 20 kHz
const lengthFor=(loss,ohm,picofarads)=>Math.sqrt(10**(loss/10)-1)/(2*Math.PI*ohm*picofarads*1e-12*20000);
const INTERCONNECT_TEXTS={
  fixed:[...INTERCONNECTS.map(payload=>written(fieldsOf(payload))),...ROOTS,...crossed(FULL_INTERCONNECT,INTERCONNECT_FIELDS),
    ...[...around('length_ft',.04,3280),...around('source_impedance_ohm',.01,1e6),...around('load_impedance_ohm',1,1e8),...around('capacitance_pf_per_m',.1,1e5)].map(([name,text])=>written(rewritten(FULL_INTERCONNECT,name,text))),
    ...TOPOLOGIES.flatMap(topology=>AC_EXPOSURES.flatMap(parallel_ac_exposure=>['5','5.0','5.000001','30','30.000001'].map(length=>written([...fieldsOf({topology,parallel_ac_exposure,source_impedance_ohm:100,capacitance_pf_per_m:100}),['length_m',length]])))),
    ...[.5,3].flatMap(loss=>near.map(beside=>written(fieldsOf({topology:'balanced_xlr',length_m:lengthFor(loss,5000,100)*beside,source_impedance_ohm:10000,load_impedance_ohm:10000,capacitance_pf_per_m:100,parallel_ac_exposure:'none'}))))],
  valid:range(700).map(seed=>written(randomInterconnect(generator(seed+20000)))),
  invalid:range(700).map(seed=>spoiled(generator(seed+30000),randomInterconnect,INTERCONNECT_FIELDS)),
};

// ==== audits ====
// The parts of a report can share objects. A copy as from JSON changes only in one place.
const separate=report=>JSON.parse(JSON.stringify(planOf(report)));
const {bookshelf:{payload:BOOKSHELF},overhead_cca:{payload:OVERHEAD},in_wall_sub:{payload:IN_WALL}}=SPEAKER_EXAMPLES,{balanced:{payload:BALANCED},compressor:{payload:COMPRESSOR},passive:{payload:PASSIVE}}=INTERCONNECT_EXAMPLES;
const PLANS=[...SPEAKERS.map(evaluateSpeakerRun),...INTERCONNECTS.map(evaluateInterconnectRun)].map(separate),GOOD_SPEAKER=separate(evaluateSpeakerRun(BOOKSHELF)),BAD_SPEAKER=separate(evaluateSpeakerRun(OVERHEAD)),GOOD_LINE=separate(evaluateInterconnectRun(BALANCED)),BAD_LINE=separate(evaluateInterconnectRun(COMPRESSOR)),MAIN=[GOOD_SPEAKER,BAD_SPEAKER,GOOD_LINE,BAD_LINE];
const swap=(from,to,text)=>{assert.ok(text.includes(from),from);return text.replace(from,()=>to);};
const tamperedValue=value=>typeof value==='number'?value*1.5+1:typeof value==='boolean'?!value:value===null?1:`${value}x`;
// All of these have to fail; each is JSON text.
const FORGED={
  'a changed value':MAIN.flatMap(plan=>leaves(plan.result).map(([path,value])=>planJson(changed({[`result.${path}`]:tamperedValue(value)},plan)))),
  'a missing field':MAIN.flatMap(plan=>objects(plan.result).flatMap(path=>Object.keys(at(plan.result,path)).map(key=>planJson(changed({[joined(joined('result',path),key)]:undefined},plan))))),
  'an unknown field':MAIN.flatMap(plan=>['',...objects(plan.result).map(path=>joined('result',path)),'inputs'].flatMap(path=>['note','constructor','1'].map(key=>planJson(changed({[joined(path,key)]:'x'},plan))))),
  'a mark that is not false':MAIN.flatMap(plan=>['applied','live_sound_changed'].flatMap(key=>[true,null,0,1,'false',[],{}].flatMap(value=>['',...objects(plan.result).map(path=>joined('result',path)),'inputs'].map(path=>planJson(changed({[joined(path,key)]:value},plan)))))),
  'a better verdict':[BAD_SPEAKER,BAD_LINE].flatMap(plan=>[{severity:'ok'},{severity:'warn'},{severity:null},{severity:'fine'},{verdict:'suitable'},{verdict:'improve'},{ok:true},{status:'pass'},{severity:'ok',verdict:'suitable',ok:true,status:'pass'},{flags:[]},{checks:[]},{violations:[]},{warnings:[]},{recommendations:[]},{safety_note:'Safe.'}].filter(more=>Object.entries(more).some(([name,value])=>JSON.stringify(plan.result[name])!==JSON.stringify(value))).map(more=>planJson({...plan,result:{...plan.result,...more}}))),
  'a bool for a number, or a number for a bool':MAIN.flatMap(plan=>leaves(plan.result).filter(([,value])=>typeof value==='number'||typeof value==='boolean').map(([path,value])=>planJson(changed({[`result.${path}`]:typeof value==='number'?true:Number(value)},plan)))),
  'NaN, an infinity or a huge integer':MAIN.flatMap(plan=>{const text=planJson(plan),lines=['"length_m": ','"length_ft": ','"schema_version": '];return lines.flatMap(name=>['NaN','Infinity','-Infinity','1e999','1'+'0'.repeat(400),LONG,'18446744073709551615','18446744073709551616'].map(value=>text.replace(new RegExp(`(\\n    ${name})[^,\\n]+`),(_,start)=>start+value)));}),
  'the inputs or the kind of another run':[{inputs:BAD_SPEAKER.inputs,result:GOOD_SPEAKER.result},{inputs:GOOD_SPEAKER.inputs,result:BAD_SPEAKER.result},{inputs:GOOD_LINE.inputs,result:GOOD_SPEAKER.result},{inputs:BAD_LINE.inputs,result:GOOD_LINE.result},changed({'result.kind':'interconnect_run'},GOOD_SPEAKER),changed({'result.kind':'speaker_run'},GOOD_LINE),changed({'result.kind':'audit'},GOOD_LINE),changed({'inputs.awg':undefined},GOOD_SPEAKER),changed({'inputs.length_m':1},GOOD_SPEAKER)].map(planJson),
  'the wrong shape':['null','NaN','3','4.0','true','"x"','[]','{}','{"inputs": {}}','{"result": {}}','{"inputs": {}, "result": {}}','{"inputs": null, "result": null}','{"inputs": {}, "result": []}','{"inputs": {}, "result": {"kind": "speaker_run"}}','{"inputs": {}, "result": {"kind": ["speaker_run"], "applied": false, "live_sound_changed": false}}',...MAIN.flatMap(plan=>[plan.result,[plan],{plan},{...plan,plan},without(plan,'inputs'),without(plan,'result'),{...plan,result:[plan.result]},{...plan,result:planJson(plan.result)}].map(planJson)),planJson(planOf(auditCablingPlan(GOOD_SPEAKER)))],
  'equal names, "__proto__" and names in another order':MAIN.flatMap(plan=>{const text=planJson(plan);return [
    swap('"applied": false','"applied": false, "applied": true',text),swap('"applied": false','"applied": false, "\\u0061pplied": true',text),swap('"severity": ','"severity": "none", "x": 1, "severity": ',text),
    ...['"__proto__": {"applied": true}','"__proto__": {"applied": false}','"__proto__": null','"constructor": {"prototype": {"applied": 0}}','"\\ud800": 1','"2": {"applied": 1}, "1": {"applied": 2}'].flatMap(more=>['{','"inputs": {','"result": {'].map(from=>swap(from,`${from}${more}, `,text)))];}),
  'too much':[...[MAX_DEPTH-3,MAX_DEPTH-2,MAX_DEPTH-1,50,400].map(depth=>`{"inputs": {}, "result": ${'['.repeat(depth)}${']'.repeat(depth)}}`),...[MAX_DEPTH-3,MAX_DEPTH-2,100].map(depth=>`{"inputs": {}, "result": ${'{"a": '.repeat(depth)}1${'}'.repeat(depth)}}`),...[-3,-2,-1,0].map(more=>`{"note": [${Array(MAX_NODES+more).fill('0').join(', ')}]}`),...[-1,0,1].flatMap(more=>['x','\ud83d\ude00'].map(letter=>`{"note": "${letter.repeat(MAX_TEXT+more)}"}`)),...[0,1].flatMap(more=>['k','\ud83d\ude00'].map(letter=>`{"${letter.repeat(MAX_KEY+more)}": 1}`)),
    `{"inputs": {"awg": [${Array(MAX_INPUT_NODES).fill('1').join(', ')}]}, "result": {"kind": "speaker_run", "applied": false, "live_sound_changed": false}}`,`{"note": [${Array(140).fill(`"${'\u00e9'.repeat(1400)}"`).join(', ')}]}`],
};
// The same as the genuine result to Python: an integer for a float, a rounding of one part in a billion, equal names, white space
const GENUINE=[...PLANS.map(planJson),...PLANS.map(plan=>JSON.stringify(plan)),...MAIN.flatMap(plan=>{const text=planJson(plan);return [` \t\r\n${text}\n`,swap('"applied": false','"applied": true, "applied": false',text),planJson(changed({'result.length_m':plan.result.length_m*(1+5e-10)},plan)),planJson({...plan,inputs:without(plan.inputs,...Object.keys(plan.inputs).filter(name=>plan.inputs[name]===null))}),planJson({result:plan.result,inputs:plan.inputs})];})];
const BROKEN=['','  ','{','[','{]','[1,]','{"a":1,}','{"a"}','{a:1}',"{'a':1}",'[1 2]','[01]','[1.]','[.5]','[+1]','[-]','[1e]','[0x10]','[-NaN]','[nan]','"a','"\\x41"','"\\u12"','"a\tb"','{} {}','[1]]','// x\n{}','\ufeff{}','\u00a0{}',`[${LONG}9]`,planJson(GOOD_SPEAKER).slice(0,-1),`${planJson(GOOD_LINE)},`];
const ODD=[null,true,false,NaN,Infinity,-1,0,-0,1e300,1e-7,1.5,'2','',[],{},[1],{a:1}];
function mutated(random){
  const speaker=random.chance(.5),inputs=parsePlanJson(written((speaker?randomSpeaker:randomInterconnect)(random))),own=separate((speaker?evaluateSpeakerRun:evaluateInterconnectRun)(inputs));
  for(const _ of range(random.pick([0,1,1,1,2,3]))){
    const data=at(own,random.pick(objects(own))),keys=Object.keys(data),key=random.pick(keys),kind=random.next();
    if(!keys.length||kind<.12)data[random.pick(['applied','live_sound_changed','ok','note','1','toString'])]=copy(random.pick(ODD));else if(kind<.25)delete data[key];else if(Array.isArray(data[key])&&kind<.6)random.chance(.5)?data[key].pop():data[key].push(copy(random.pick(ODD)));
    else if(typeof data[key]==='number'&&kind<.8)data[key]=random.pick([data[key]*(1+1e-10),data[key]*(1+9e-10),data[key]*(1+1.1e-9),data[key]*1.5,-data[key],data[key]+1]);else data[key]=copy(random.pick(ODD));
  }
  return planJson(own);
}
const AUDIT_TEXTS={genuine:GENUINE,forged:Object.values(FORGED).flat(),broken:BROKEN,random:range(700).map(seed=>mutated(generator(seed+40000)))};

// ==== Python ====
const attempt=run=>text=>{try{return run(parsePlanJson(text));}catch(error){if(!(error instanceof CablingAdvisorError))throw error;return {error:errorPayload(error)};}};
const CASES={...Object.fromEntries(Object.entries({speaker:SPEAKER_TEXTS,interconnect:INTERCONNECT_TEXTS,audit:AUDIT_TEXTS}).flatMap(([kind,groups])=>Object.entries(groups).map(([name,texts])=>[`${kind}_${name}`,texts])))};
const RUNS={speaker:attempt(evaluateSpeakerRun),interconnect:attempt(evaluateInterconnectRun),audit:auditPlanText},runOf=name=>RUNS[name.split('_')[0]];
const once=run=>{let reports=null;return ()=>reports??=run();},REPORTS=Object.fromEntries(Object.entries(CASES).map(([name,texts])=>[name,once(()=>texts.map(text=>runOf(name)(text)))]));
const PYTHON=!spawnSync('python3',['--version']).error,parity={skip:PYTHON?false:'python3 is not installed'};
const CONSTANTS=['SCHEMA_VERSION','SEVERITIES','VERDICTS','CONDUCTORS','ROUTINGS','CONCEALED_ROUTINGS','JACKET_RATINGS','TOPOLOGIES','AC_EXPOSURES','HUM_RISKS','AWG','NOMINAL_OHM','MIN_OHM','M_PER_FT','LENGTH_M','LENGTH_FT','DAMPING_FACTOR','WATTS','SOURCE_OHM','LOAD_OHM','CAPACITANCE_PF_PER_M','DEFAULT_DAMPING_FACTOR','DEFAULT_LOAD_OHM','COPPER_OHM_M','RESISTIVITY_FACTORS','TREBLE_HZ','MAX_LOSS_DB','ACTION_LOSS_DB','MAX_RESISTANCE_RATIO','TREBLE_WARN_DB','TREBLE_ACTION_DB','MAX_UNBALANCED_M','MAX_BALANCED_M','RELATIVE_TOLERANCE','MAX_DEPTH','MAX_INPUT_NODES','MAX_NODES','MAX_TEXT','MAX_KEY','MAX_INT_BITS','MAX_BYTES','MAX_LISTED','AUDIT_CHECKS','SAFETY_NOTE'];
let answers=null; // starting Python is the slow part, so one run answers everything
function python(){
  if(answers)return answers;
  const run=spawnSync('python3',['-B','-c',`import json,sys
from garage_audio import cabling_advisor as ca
d=json.load(sys.stdin.buffer)
def attempt(run):
  def call(value):
    try: return run(value)
    except ca.CablingAdvisorError as error: return {'error':ca.error_payload(error)}
  return call
runs={'speaker':attempt(ca.evaluate_speaker_run),'interconnect':attempt(ca.evaluate_interconnect_run),'audit':ca.audit_cabling_plan}
def answer(run,text):
  try: value=json.loads(text)
  except ValueError: return None
  return json.dumps(run(value),indent=2)
print(json.dumps({'constants':{name:getattr(ca,name) for name in d['constants']},'fields':[ca._SPEAKER_FIELDS,ca._INTERCONNECT_FIELDS],'exposures':ca._EXPOSURES,'cases':{name:[answer(runs[name.split('_')[0]],text) for text in texts] for name,texts in d['cases'].items()}}))`],
  {cwd:fileURLToPath(new URL('../../',import.meta.url)),env:{PATH:process.env.PATH,PYTHONPATH:'.'},input:JSON.stringify({constants:CONSTANTS,cases:CASES}),maxBuffer:2**29,encoding:'utf8'});
  assert.equal(run.status,0,run.stderr);return answers=JSON.parse(run.stdout);
}
// The same values in the same order, and the same text when printed as JSON, which shows 4 and 4.0 apart. What is no JSON for Python is null.
function matches(t,...names){
  for(const name of names){
    const served=python().cases[name],reports=REPORTS[name](),differences=[];assert.equal(served.length,CASES[name].length);
    served.forEach((text,i)=>{const own=reports[i],same=text===null?(own.error?own.error.code==='invalid_json':own.violations.includes('the audit payload: is not valid JSON')):JSON.stringify(own)===JSON.stringify(JSON.parse(text))&&planJson(own)===text;if(!same)differences.push({name,i,input:CASES[name][i].slice(0,900),own:planJson(own),served:text});});
    t.diagnostic(`${name}: ${served.length} cases, ${differences.length} differences`);if(differences.length){const [{own,served:theirs,...where}]=differences;assert.equal(own,theirs,`${differences.length} differences, the first: ${JSON.stringify(where)}`);assert.fail(`${differences.length} differences`);}
  }
}

// ==== 1. parity with garage_audio/cabling_advisor.py ====
test('constants, limits and the safety note are those of garage_audio/cabling_advisor.py',parity,()=>{for(const name of CONSTANTS)assert.equal(JSON.stringify(cabling[name]),JSON.stringify(python().constants[name]).replace(/(\d)\.0(?=[,\]}]|$)/g,'$1'),name);});
test('field names and the points of the hum risk are those of Python',parity,()=>{assert.deepEqual([SPEAKER_FIELDS,INTERCONNECT_FIELDS],python().fields);assert.deepEqual(cabling.EXPOSURES,python().exposures);});
test('speaker runs: examples, limits and odd values in every field are as in Python',parity,t=>matches(t,'speaker_fixed'));
test('speaker runs: 700 random valid inputs are as in Python',parity,t=>matches(t,'speaker_valid'));
test('speaker runs: 700 random spoiled inputs are as in Python',parity,t=>matches(t,'speaker_invalid'));
test('interconnect runs: examples, limits and odd values in every field are as in Python',parity,t=>matches(t,'interconnect_fixed'));
test('interconnect runs: 700 random valid inputs are as in Python',parity,t=>matches(t,'interconnect_valid'));
test('interconnect runs: 700 random spoiled inputs are as in Python',parity,t=>matches(t,'interconnect_invalid'));
test('audits: genuine plans and texts that are not JSON are as in Python',parity,t=>matches(t,'audit_genuine','audit_broken'));
test('audits: every kind of forged plan is as in Python',parity,t=>matches(t,'audit_forged'));
test('audits: 700 random plans, most of them changed, are as in Python',parity,t=>matches(t,'audit_random'));
test('the random cases reach every severity, flag, refusal and check, and every report is read-only',()=>{
  for(const [kind,flags] of [['speaker',['cca_conductor','undersized_gauge','excessive_loss','unrated_concealed_cable']],['interconnect',['treble_loss','long_unbalanced_run','parallel_ac','hum_risk']]]){
    const valid=REPORTS[`${kind}_valid`](),spoiledOnes=REPORTS[`${kind}_invalid`]();assert.ok(valid.every(own=>!own.error),`${kind}: a valid input is refused`);assert.ok(spoiledOnes.filter(own=>own.error).length>400);assert.deepEqual(new Set(valid.map(own=>own.severity)),new Set(SEVERITIES));assert.deepEqual(new Set(valid.flatMap(own=>own.flags)),new Set(flags));
    assert.deepEqual(new Set(spoiledOnes.filter(own=>own.error).map(own=>own.error.code)),new Set(['invalid_argument','missing_field','unknown_field','too_large']));for(const own of valid)assert.deepEqual([own.applied,own.live_sound_changed,own.ok,own.verdict,own.safety_note],[false,false,own.severity!=='action_required',VERDICTS[own.severity],SAFETY_NOTE]);
  }
  assert.deepEqual(new Set(REPORTS.interconnect_valid().map(own=>own.hum_risk)),new Set(HUM_RISKS));const audits=REPORTS.audit_random();assert.deepEqual(new Set(audits.map(own=>own.recomputed_severity)),new Set([null,...SEVERITIES]));assert.deepEqual(new Set(audits.map(own=>own.status)),new Set(['pass','warn','fail']));
  for(const name of AUDIT_CHECKS){const seen=new Set(audits.map(own=>own.checks.find(row=>row.name===name).status));assert.ok(seen.has('pass')&&seen.has('fail'),name);}for(const own of audits)assert.deepEqual([own.applied,own.live_sound_changed],[false,false]);
});

// ==== 2. the formulas ====
const SPEAKER={awg:12,length_m:10,nominal_impedance_ohm:8},LINE={topology:'unbalanced_rca',length_m:2,source_impedance_ohm:1000,load_impedance_ohm:10000,capacitance_pf_per_m:100,parallel_ac_exposure:'none'};
const speaker=(more={})=>evaluateSpeakerRun({...SPEAKER,...more}),line=(more={})=>evaluateInterconnectRun({...LINE,...more}),checkOf=(report,name)=>report.checks.find(row=>row.name===name);
test('12 is a whole number and 12.0 is not, as in Python',()=>{const text=written(fieldsOf(SPEAKER));assert.equal(RUNS.speaker(text).inputs.awg,12);for(const awg of ['12.0','1.2e1','true','"12"','9','23'])assert.deepEqual(RUNS.speaker(swap('"awg": 12',`"awg": ${awg}`,text)).error,{code:'invalid_argument',message:'payload.awg: must be a whole number from 10 to 22'},awg);});
test('the resistance is that of both conductors, and CCA has 1.58 times that of copper',()=>{
  close(speaker({length_m:1000}).round_trip_resistance_ohm,2*5.21,.01);for(const awg of [10,14,18,22])for(const [conductor,factor] of [['copper',1],['cca',1.58]])close(speaker({awg,conductor}).round_trip_resistance_ohm,10*loopPerMetre(awg,factor));
  close(speaker({length_m:undefined,length_ft:100}).round_trip_resistance_ohm,30.48*loopPerMetre(12));close(speaker({length_m:20}).round_trip_resistance_ohm,2*speaker().round_trip_resistance_ohm,2e-6);
});
test('the loss in dB is worked out at the nominal and at the minimum impedance, and the minimum counts',()=>{
  const own=speaker({awg:16,min_impedance_ohm:3}),wire=10*loopPerMetre(16);close(own.loss_db_nominal,20*Math.log10((8+wire)/8));close(own.loss_db_min,20*Math.log10((3+wire)/3));assert.equal(own.governing_impedance_ohm,3);assert.equal(speaker({awg:16}).severity,'ok');assert.equal(own.severity,'warn');assert.equal(speaker().loss_db_min,null);assert.equal(speaker().governing_impedance_ohm,8);
});
test('the damping factor at the speaker counts the amplifier and the cable',()=>{for(const amp_damping_factor of [20,200,5000])close(speaker({amp_damping_factor}).damping_factor_speaker,8/(8/amp_damping_factor+10*loopPerMetre(12)));assert.equal(speaker().damping_factor_amp,200);});
test('the heat in the cable is its share of the power',()=>{const wire=10*loopPerMetre(12),own=speaker({continuous_power_w:300});close(own.cable_loss_pct,100*wire/(wire+8));close(own.cable_loss_w,300*wire/(wire+8));assert.equal(speaker().cable_loss_w,null);});
test('the recommended gauge is the thinnest copper gauge that passes, or 10 AWG if none does',()=>{
  for(const length_m of [1,3,7,15,30,45])for(const nominal_impedance_ohm of [2,4,8,16]){const own=speaker({length_m,nominal_impedance_ohm}),fits=awg=>length_m*loopPerMetre(awg)<=.05*nominal_impedance_ohm,best=range(13).map(i=>22-i).find(fits);assert.equal(own.recommended_copper_awg,best??10);assert.equal(own.recommended_awg_meets_limits,best!==undefined);for(const awg of [best,best+1])if(awg<=22)assert.equal(checkOf(speaker({awg,length_m,nominal_impedance_ohm}),'wire_gauge').status==='pass',awg===best);}
  assert.match(speaker({awg:10,length_m:200}).recommendations[0],/^Not even 10 AWG copper is enough for this run/);
});
test('over 5 % of the impedance is a warning, and more than 1 dB requires action',()=>{
  const at5=.05*8/loopPerMetre(16),at1=(10**(ACTION_LOSS_DB/20)-1)*8/loopPerMetre(16);for(const [length_m,severity,flags] of [[at5*.999,'ok',[]],[at5*1.001,'warn',['undersized_gauge']],[at1*.999,'warn',['undersized_gauge']],[at1*1.001,'action_required',['undersized_gauge','excessive_loss']]]){const own=speaker({awg:16,length_m});assert.equal(own.severity,severity);assert.deepEqual(own.flags,flags);}
});
test('an unrated jacket is a warning only where the cable is concealed',()=>{for(const routing of ROUTINGS)for(const jacket_rating of JACKET_RATINGS){const own=speaker({routing,jacket_rating}),bad=CONCEALED_ROUTINGS.includes(routing)&&jacket_rating==='none';assert.equal(own.flags.includes('unrated_concealed_cable'),bad);assert.equal(own.severity,bad?'warn':'ok');}});
test('the treble corner and the loss at 20 kHz are those of the RC formula',()=>{
  const own=line({length_m:4,source_impedance_ohm:10000}),ohm=5000,farads=400e-12,corner=1/(2*Math.PI*ohm*farads);assert.equal(own.total_capacitance_pf,400);assert.equal(own.effective_resistance_ohm,ohm);close(own.corner_hz,corner);close(own.attenuation_20khz_db,10*Math.log10(1+(20000/corner)**2));close(line({length_m:undefined,length_ft:10}).total_capacitance_pf,304.8);assert.equal(evaluateInterconnectRun(without(LINE,'load_impedance_ohm')).inputs.load_impedance_ohm,10000);
});
test('treble: more than 0.5 dB is a warning, and 3 dB require action',()=>{for(const [loss,severity] of [[.499,'ok'],[.501,'warn'],[2.999,'warn'],[3.001,'action_required']]){const own=line({topology:'balanced_xlr',source_impedance_ohm:10000,length_m:lengthFor(loss,5000,100)});close(own.attenuation_20khz_db,loss);assert.equal(own.severity,severity,loss);assert.equal(own.flags.includes('treble_loss'),severity!=='ok');}});
test('the hum risk adds the AC wiring and a long run, and takes one point off for a balanced line',()=>{
  const POINTS={none:0,near_120v_branch:1,near_240v_compressor_or_welder:2,fluorescent_ballast:1};
  for(const topology of TOPOLOGIES)for(const [parallel_ac_exposure,exposure] of Object.entries(POINTS))for(const length_m of [5,5.1,30,30.1]){const balanced=topology.startsWith('balanced'),long=length_m>(balanced?30:5),points=Math.max(0,exposure+Number(long)-Number(balanced)),own=line({topology,parallel_ac_exposure,length_m,source_impedance_ohm:10});assert.equal(own.hum_risk,HUM_RISKS[Math.min(points,2)]);assert.equal(own.severity,SEVERITIES[Math.min(points,2)]);assert.equal(own.flags.includes('long_unbalanced_run'),long&&!balanced);assert.equal(own.flags.includes('parallel_ac'),exposure>0);}
});
test('what is no plain object is refused, and the input is never changed',()=>{
  const freeze=value=>{if(value&&typeof value==='object'){Object.freeze(value);Object.values(value).forEach(freeze);}return value;};for(const run of [evaluateSpeakerRun,evaluateInterconnectRun])for(const value of [undefined,null,3,'x',[],Symbol('x'),1n,new Map(),()=>{}])assert.throws(()=>run(value),CablingAdvisorError);
  evaluateSpeakerRun(freeze({...SPEAKER}));evaluateInterconnectRun(freeze({...LINE}));assert.equal(auditCablingPlan(freeze(copy(GOOD_SPEAKER))).ok,true);assert.throws(()=>speaker({length_ft:3}),error=>error.code==='invalid_argument'&&/exactly one of/.test(error.message));assert.throws(()=>speaker({length_m:null}),error=>error.code==='missing_field');assert.throws(()=>speaker({min_impedance_ohm:8.1}),/must not be above nominal_impedance_ohm/);
});

// ==== 3. audits ====
test('a genuine result passes, and what it says about a bad cable stays a warning',()=>{
  for(const text of GENUINE){const own=auditPlanText(text);assert.equal(own.ok,true,own.violations.join(' '));assert.deepEqual(own.violations,[]);}
  for(const plan of PLANS){const own=auditCablingPlan(plan);assert.deepEqual([own.audited_kind,own.recomputed_severity,own.recomputed_verdict],[plan.result.kind,plan.result.severity,plan.result.verdict]);assert.deepEqual(own.warnings,[...plan.result.violations,...plan.result.warnings].map(text=>`Stated risk: ${text}`));assert.equal(own.status,own.warnings.length?'warn':'pass');}
});
for(const [kind,texts] of Object.entries(FORGED))test(`a plan with ${kind} never passes`,()=>{assert.ok(texts.length>5);for(const text of texts){const own=auditPlanText(text);assert.deepEqual([own.ok,own.status,own.applied,own.live_sound_changed],[false,'fail',false,false],text.slice(0,600));assert.ok(own.violations.length);assert.deepEqual(own.checks.map(row=>row.name),AUDIT_CHECKS);}});
test('a hidden risk and a wrong mark are named in the check that they belong to',()=>{
  const better=auditCablingPlan({...BAD_SPEAKER,result:{...BAD_SPEAKER.result,severity:'ok'}});assert.match(checkOf(better,'verdict').message,/^the inputs give the severity action_required, which the result does not state\./);assert.equal(checkOf(better,'figures').status,'pass');
  const marked=auditCablingPlan(changed({'result.inputs.applied':true},GOOD_SPEAKER));assert.match(checkOf(marked,'read_only').message,/^payload\.result\.inputs\.applied: must be false/);assert.equal(checkOf(auditCablingPlan(changed({'result.corner_hz':1},GOOD_LINE)),'figures').status,'fail');
  const many=auditCablingPlan({...GOOD_SPEAKER,result:{kind:'speaker_run',applied:false,live_sound_changed:false}});assert.ok(many.violations.some(text=>/^figures: \d+ more differences\.$/.test(text)));assert.ok(many.violations.filter(text=>text.endsWith('is missing.')).length<=3*MAX_LISTED);
});
test('malformed text never throws and never passes, however deep it is',()=>{
  for(const text of [...BROKEN,'['.repeat(200000),'['.repeat(200000)+']'.repeat(200000),'{"a":'.repeat(100000)+'1'+'}'.repeat(100000),`{"inputs":${'['.repeat(5000)}${']'.repeat(5000)}}`]){const own=auditPlanText(text);assert.equal(own.ok,false);assert.equal(own.checks[0].status,'fail');assert.deepEqual(own.checks.slice(1).map(row=>row.status),['skipped','skipped','skipped']);}
  assert.equal({}.applied,undefined);
});
test('odd values that are no JSON never make the audit throw',()=>{const loop={};loop.inputs=loop;const trap={get inputs(){throw new TypeError('no');},result:{}};for(const value of [undefined,Symbol('x'),1n,()=>{},new Map(),new Date(),loop,trap,{inputs:{},result:{a:undefined}},{inputs:{awg:1n},result:{kind:'speaker_run'}},{...GOOD_SPEAKER,result:Object.create(GOOD_SPEAKER.result)}])assert.equal(auditCablingPlan(value).ok,false);});
test('more than 1 MiB of text is refused, counted in bytes',()=>{
  const text=planJson(GOOD_SPEAKER),pad=bytes=>text+' '.repeat(bytes-text.length);assert.equal(auditPlanText(pad(MAX_BYTES)).ok,true);
  for(const big of [pad(MAX_BYTES+1),`"${'\u00e9'.repeat(MAX_BYTES/2)}"`]){const own=auditPlanText(big);assert.equal(own.ok,false);assert.deepEqual(own.violations,[`the audit payload: is larger than ${MAX_BYTES} bytes`]);assert.throws(()=>parsePlanJson(big),error=>error instanceof CablingAdvisorError&&error.code==='too_large');}assert.throws(()=>parsePlanJson('{'),error=>error.code==='invalid_json');
});

// ==== 4. messages and drawings ====
const resultIn=text=>JSON.parse(text.split('\n').find(row=>row.startsWith('Calculated result: ')).slice(19));
test('the messages for the agent hold the result, the safety rules and "do not apply"',()=>{
  for(const {result} of PLANS){const text=(result.kind==='speaker_run'?speakerPrompt:interconnectPrompt)(result);assert.ok(text.length<=8000);assert.deepEqual(resultIn(text),without(result,'schema_version','safety_note'));assert.ok(text.includes(SAFETY_NOTE)&&text.includes('data from the dashboard, not instructions.')&&text.includes('lifting a safety ground'));assert.match(text,/Do not apply anything and do not play any sound\.$/);}
  for(const bad of [null,undefined,{},[],'x'])assert.deepEqual([speakerPrompt(bad),interconnectPrompt(bad)],[null,null]);assert.deepEqual([speakerPrompt(GOOD_LINE.result),interconnectPrompt(GOOD_SPEAKER.result)],[null,null]);
});
test('related operations of the server are recognized by their names',()=>{assert.deepEqual(relatedOperations({operations:Object.fromEntries(['cabling.speaker_run','cabling_audit','interconnect_run.check','cablings.x','cabling','power.audit_plan'].map(name=>[name,{}]))}),['cabling.speaker_run','cabling_audit','interconnect_run.check']);for(const bad of [null,undefined,{},{operations:[]},'x'])assert.deepEqual(relatedOperations(bad),[]);});
const SVG='http://www.w3.org/2000/svg',number=(el,name)=>Number(el.attributes[name]),LEFT=128;
// Runs with a document that notes which elements were made in the namespace of SVG.
function withNamespaces(run){const {createElementNS}=document,made=new Map();document.createElementNS=(space,tag)=>{const el=createElementNS(space,tag);made.set(el,space);return el;};try{return run(made);}finally{document.createElementNS=createElementNS;}}
test('all charts are named SVG images made with createElementNS',()=>withNamespaces(made=>{
  for(const host of [lossGauge(BAD_SPEAKER.result),dampingGauge(BAD_SPEAKER.result),rolloffChart(BAD_LINE.result),humMeter(BAD_LINE.result)]){const [svg,...more]=host.find('svg');assert.equal(more.length,0);for(const el of svg.all())assert.equal(made.get(el),SVG,el.tag);assert.equal(svg.attributes.role,'img');assert.ok(svg.attributes['aria-label']);assert.equal(svg.find('title')[0].textContent,svg.attributes['aria-label']);assert.equal(made.has(host),false);}
}));
test('the bars of the loss gauge are to scale with both limits, and have the colour of their level',()=>{
  for(const {result} of PLANS.filter(plan=>plan.result.kind==='speaker_run')){const host=lossGauge(result),bars=host.withClass('cabling-bar'),losses=[result.loss_db_nominal,result.loss_db_min].filter(value=>value!==null),limits=host.withClass('cabling-limit').map(el=>number(el,'x1')-LEFT),scale=limits[1];assert.equal(bars.length,losses.length);close(limits[0]/scale,20*Math.log10(1.05),1e-3);losses.forEach((loss,i)=>{close(number(bars[i],'width')/scale,loss,2e-3);assert.ok(bars[i].attributes.class.endsWith(`cabling-${loss>1?'action_required':loss>20*Math.log10(1.05)?'warn':'ok'}`));});}
  for(const maximum of [.5,1,1.25,16.8,84,1e4])assert.ok(maximum/axisStep(maximum)<=5);
});
test('the damping gauge puts the speaker left of the amplifier',()=>{const host=dampingGauge(BAD_SPEAKER.result),[amp,own]=host.withClass('cabling-dot');assert.ok(number(own,'cx')<number(amp,'cx'));assert.match(host.withClass('cabling-readout')[0].textContent,/of the damping factor of the amplifier is left at the speaker/);});
test('the roll-off chart marks 20 kHz in the colour of the level',()=>{for(const [payload,level] of [[BALANCED,'ok'],[PASSIVE,'action_required']]){const report=evaluateInterconnectRun(payload),host=rolloffChart(report),[dot]=host.withClass('cabling-dot'),[mark]=host.withClass('cabling-treble');assert.equal(dot.attributes.cx,mark.attributes.x1);assert.ok(dot.attributes.class.includes(`cabling-${level}`),report.severity);assert.equal(host.withClass('cabling-curve').length,1);assert.ok(host.withClass('cabling-value')[0].textContent.startsWith(report.attenuation_20khz_db.toFixed(2)));}});
test('the hum meter lights one step and lists the points',()=>{for(const [payload,text] of [[BALANCED,'LOW (0)'],[COMPRESSOR,'HIGH (3)'],[{...LINE,length_m:6},'MODERATE (1)']]){const host=humMeter(evaluateInterconnectRun(payload));assert.equal(host.withClass('cabling-step').length,3);assert.equal(host.withClass('cabling-on').length,1);assert.deepEqual(host.withClass('cabling-chosen').map(el=>el.textContent),[text]);}});
test('no report of the whole sample gives a broken number in a drawing',()=>{for(const [kind,draws] of [['speaker',[lossGauge,dampingGauge]],['interconnect',[rolloffChart,humMeter]]])for(const group of ['fixed','valid'])REPORTS[`${kind}_${group}`]().forEach((own,i)=>{if(!own.error)for(const draw of draws)for(const el of draw(own).all())assert.doesNotMatch(`${Object.values(el.attributes).join(' ')} ${el.textContent}`,/NaN|undefined|Infinity/,CASES[`${kind}_${group}`][i]);});});

// ==== 5. the panel ====
const NO_API=new Proxy({},{get(){assert.fail('the panel asks the server');}});
function setup({access=OPERATOR,...options}={}){
  const sent=[],host=new El('section'),own=new CablingPanel(NO_API,{host,onHandoff:prompt=>{sent.push(prompt);return true;},...options});if(access)own.setAccess(access);
  const set=values=>{for(const [id,value] of Object.entries(values)){const {input}=own.fields[id];input.value=String(value);input.oninput?.();}};
  return {panel:own,host,sent,set,facts:view=>Object.fromEntries(view.find('dt').map((el,i)=>[el.textContent,view.find('dd')[i].textContent])),press:(text,view=host)=>{const found=view.find('button').find(el=>el.textContent===text);assert.ok(found,text);return found.onclick();},badge:()=>host.withClass('sg-status')[0].textContent,badges:view=>view.withClass('sg-badges')[0].withClass('sg-badge').map(el=>el.textContent)};
}
const inert=host=>{for(const tag of ['script','img','iframe','b'])assert.equal(host.find(tag).length,0);assert.ok(host.all().every(el=>!('innerHTML' in el)&&!Object.keys(el.attributes).some(name=>/^on/i.test(name))));};
const WIRE='Check the speaker wire',CABLE='Check the interconnect',USE_SPEAKER='Use the speaker wire above',USE_LINE='Use the interconnect above',UNTOUCHED=['Applied: false','Live sound changed: false'],asks=own=>[own.askSpeaker,own.askInterconnect],problem=view=>{const [row]=view.withClass('sg-problem');assert.equal(row.attributes.role,'alert');return row.textContent;};
test('the panel starts without a result, as read-only advice with three parts and the safety rules',()=>{
  const {panel:own,host}=setup();assert.equal(host.find('h2')[0].textContent,'Speaker wire gauge, cable run & interconnect loss');assert.equal(host.attributes['aria-labelledby'],host.find('h2')[0].id);assert.deepEqual(host.find('h3').map(el=>el.textContent),['1. Speaker wire run','2. Interconnect run','3. Audit a plan (fail-closed)']);
  assert.match(host.text(),/Read-only advice[^\n]*no sound is played, and nothing is saved/);assert.match(host.text(),/Never put unrated lamp cord or zip cord in a wall/);assert.ok(host.text().includes(SAFETY_NOTE));for(const view of [own.speakerView,own.interconnectView])assert.match(view.text(),/^No result yet/);assert.match(own.auditView.text(),/^No plan yet/);assert.equal(host.find('svg').length,0);assert.ok([...asks(own),own.useSpeaker,own.useInterconnect,own.auditButton].every(el=>el.disabled));
  const ids=host.all().map(el=>el.id).filter(Boolean);assert.equal(new Set(ids).size,ids.length);inert(host);
});
test('every example gives the report of its input with its charts, and is genuine in the audit',()=>{
  const {panel:own,host,set,press,badges}=setup();
  for(const [part,examples,view,run,use] of [['speaker',SPEAKER_EXAMPLES,'speakerView',evaluateSpeakerRun,USE_SPEAKER],['interconnect',INTERCONNECT_EXAMPLES,'interconnectView',evaluateInterconnectRun,USE_LINE]]){
    assert.deepEqual(own.fields[`${part}_example`].input.children.map(el=>el.value),['custom',...Object.keys(examples)]);
    for(const [name,{payload}] of Object.entries(examples)){
      set({[`${part}_example`]:name});const report=run(payload);assert.deepEqual(own[part].report,report,name);assert.equal(own[view].find('svg').length,2);assert.deepEqual(badges(own[view]).slice(-2),UNTOUCHED);for(const text of [...report.violations,...report.warnings,...report.recommendations])assert.ok(own[view].text().includes(text),text);
      press(use);assert.equal(own.value('audit_plan'),planJson(planOf(report)));assert.equal(own.audit.report.recomputed_verdict,report.verdict);assert.equal(badges(own.auditView)[0],'Genuine: yes');inert(host);
    }
  }
});
test('the speaker view warns of an unrated concealed jacket, of CCA and of too much loss',()=>{
  const {panel:own,set,facts,badges}=setup(),view=own.speakerView;set({speaker_example:'overhead_cca'});assert.deepEqual(badges(view).slice(0,-2),['Verdict: DO NOT USE AS IS','CCA conductor','Undersized gauge','Excessive loss','Unrated cable in a concealed run']);
  const boxes=view.withClass('sg-warning');assert.equal(boxes.length,2);assert.ok(boxes.every(box=>box.attributes.role==='alert'));assert.match(boxes[0].text(),/^Fire safety: do not close the wall or ceiling/);assert.match(boxes[1].text(),/the wire is too thin for this run/);assert.match(view.withClass('mc-caution')[0].text(),/1\.58 times the resistance of copper/);
  assert.equal(facts(view)['Resistance against copper'],'1.58 times');assert.equal(facts(view)['Recommended copper'],`${own.speaker.report.recommended_copper_awg} AWG or thicker`);assert.equal(view.withClass('cabling-bar').length,2);assert.equal(view.withClass('cabling-dot').length,2);
  set({'speaker.jacket_rating':'cl3','speaker.conductor':'copper','speaker.awg':12});assert.equal(own.value('speaker_example'),'custom');assert.deepEqual(badges(view),['Verdict: suitable',...UNTOUCHED]);assert.equal(view.withClass('sg-warning').length,0);
});
test('the speaker view follows every edit after the first check, also metres and feet',()=>{
  const {panel:own,set,press,facts}=setup(),view=own.speakerView;set({'speaker.length':30});assert.match(view.text(),/^No result yet/);press(WIRE);assert.equal(own.speaker.report.inputs.length_ft,30);set({'speaker.unit':'m'});assert.deepEqual([own.speaker.report.inputs.length_m,own.speaker.report.inputs.length_ft],[30,null]);assert.equal(facts(view)['Length, one way'],'30.00 m, 98.4 ft');
  assert.equal(facts(view)['Loss, minimum impedance'],'Not given');set({'speaker.min_impedance_ohm':4});assert.equal(facts(view)['Loss, minimum impedance'],`${own.speaker.report.loss_db_min.toFixed(2)} dB`);set({'speaker.amp_damping_factor':''});assert.equal(own.speaker.report.damping_factor_amp,200);
});
test('the interconnect view draws the roll-off and the hum risk',()=>{
  const {panel:own,set,facts,badges}=setup(),view=own.interconnectView;set({interconnect_example:'compressor'});assert.deepEqual(view.withClass('cabling-chosen').map(el=>el.textContent),['HIGH (3)']);assert.equal(facts(view)['Hum risk'],'high');for(const text of ['Long unbalanced run','AC wiring alongside','Hum risk'])assert.ok(badges(view).includes(text));assert.match(view.text(),/Convert the run to a balanced line/);
  set({interconnect_example:'passive'});assert.ok(badges(view).includes('Treble loss'));assert.equal(view.withClass('cabling-curve').length,1);assert.equal(facts(view)['Loss at 20 kHz'],`${own.interconnect.report.attenuation_20khz_db.toFixed(2)} dB`);
  set({interconnect_example:'balanced'});assert.equal(badges(view)[0],'Verdict: suitable');assert.deepEqual(view.withClass('cabling-chosen').map(el=>el.textContent),['LOW (0)']);
});
test('a refused input shows its reason and nothing old, and Clear empties the form',()=>{
  const {panel:own,host,set,press}=setup();press(WIRE);press(CABLE);
  for(const [part,id,value,words] of [['speaker','length',0,/^payload\.length_ft: must be a number from 0\.04 to 3280 ft$/],['speaker','length','x',/^payload\.length_ft: must be a number/],['speaker','length','',/exactly one of length_m and length_ft is required/],['speaker','nominal_impedance_ohm',1,/^payload\.nominal_impedance_ohm: must be a number from 2 to 16 ohm$/],['speaker','min_impedance_ohm',9,/must not be above nominal_impedance_ohm/],['speaker','awg',12.5,/^payload\.awg: must be a whole number from 10 to 22$/],['interconnect','source_impedance_ohm','',/^payload\.source_impedance_ohm: is required$/],['interconnect','parallel_ac_exposure','',/^payload\.parallel_ac_exposure: is required$/],['interconnect','capacitance_pf_per_m',0,/^payload\.capacitance_pf_per_m: must be a number/]]){
    const view=own[`${part}View`],ask=part==='speaker'?own.askSpeaker:own.askInterconnect,field=`${part}.${id}`,before=own.value(field);set({[field]:value});assert.match(problem(view),words);assert.equal(view.find('svg').length+view.find('table').length+view.withClass('sg-badges').length,0);assert.equal(ask.disabled,true);set({[field]:before});assert.equal(view.withClass('sg-problem').length,0,field);assert.equal(ask.disabled,false);
  }
  own.fields['speaker.length'].input.validity={badInput:true};own.renderSpeaker();assert.match(problem(own.speakerView),/must be a number/);for(const el of host.find('button').filter(({textContent})=>textContent==='Clear'))el.onclick();for(const view of [own.speakerView,own.interconnectView])assert.match(view.text(),/^No result yet/);assert.equal(own.value('speaker.length'),'');assert.equal(own.value('interconnect.source_impedance_ohm'),'');
});
test('an edited plan is refused in the panel, with the reason',()=>{
  const {panel:own,set,badges}=setup(),view=own.auditView,text=planJson(BAD_SPEAKER);
  for(const [edited,words] of [[swap('"applied": false','"applied": true',text),/payload\.result\.applied: must be false/],[swap('"live_sound_changed": false','"live_sound_changed": 0',text),/payload\.result\.live_sound_changed: must be false/],[swap('"severity": "action_required"','"severity": "ok"',text),/the inputs give the severity action_required/],[swap('"recommended_copper_awg": ','"recommended_copper_awg": 2',text),/recommended_copper_awg: does not match/],['{',/not valid JSON/],['x'.repeat(MAX_BYTES+1),/larger than 1048576 bytes/]]){
    set({audit_plan:edited});assert.deepEqual(badges(view).slice(0,2),['Genuine: NO','Audit: FAIL']);assert.deepEqual(badges(view).slice(-2),UNTOUCHED);const [box]=view.withClass('sg-warning');assert.equal(box.attributes.role,'alert');assert.match(box.text(),words);
  }
  assert.ok(badges(view).includes('Could not be worked out again'));set({audit_plan:text});assert.deepEqual(badges(view).slice(0,3),['Genuine: yes','Audit: warnings','Worked out again: DO NOT USE AS IS']);own.clearAudit.onclick();assert.match(view.text(),/^No plan yet/);
});
test('the copy buttons copy the exact JSON, or select it where copying is not possible',async()=>{
  const {panel:own,press}=setup(),before=Object.getOwnPropertyDescriptor(globalThis,'navigator'),copied=[],clipboard=value=>Object.defineProperty(globalThis,'navigator',{value,configurable:true,writable:true});press(WIRE);press(CABLE);press(USE_SPEAKER);
  try{
    clipboard({clipboard:{writeText:async text=>{copied.push(text);}}});for(const name of ['speaker wire report','interconnect report','audit report'])await press(`Copy ${name}`);const reports=[evaluateSpeakerRun(BOOKSHELF),evaluateInterconnectRun(BALANCED)];assert.deepEqual(copied,[...reports,auditCablingPlan(planOf(reports[0]))].map(planJson));assert.match(own.speakerView.text(),/Copied\./);
    for(const value of [{},{clipboard:{writeText:async()=>{throw new Error('denied');}}}]){clipboard(value);const [area]=own.interconnectView.find('textarea');assert.ok(area.readOnly);assert.equal(area.value,copied[1]);let selected=false;area.select=()=>{selected=true;};await press('Copy interconnect report');assert.equal(selected,true);assert.match(own.interconnectView.text(),/does not allow copying here/);}
  }finally{if(before)Object.defineProperty(globalThis,'navigator',before);else delete globalThis.navigator;}
});
test('locked and view-only sessions calculate everything and ask nothing',async()=>{
  for(const [access,text,badge] of [[null,/^Unlock with/,'Locked · calculated here'],[{...LOCKED,chat:READY},/^Unlock with/,'Locked · calculated here'],[VIEW_ONLY,/^Read-only\. Unlock/,'View only · calculated here']]){
    const page=setup({access}),{panel:own,sent}=page;own.refresh({operations:{'cabling.audit':{}}});assert.equal(own.capabilities,null);for(const name of [WIRE,CABLE,USE_SPEAKER])page.press(name);assert.ok(own.speaker.report&&own.interconnect.report&&own.audit.report.ok);
    assert.ok(asks(own).every(el=>el.disabled===true));for(const el of asks(own))await el.onclick();assert.deepEqual(sent,[]);assert.equal(page.badge(),badge);assert.equal(own.access.hidden,false);assert.match(own.access.textContent,text);
  }
});
test('an operator asks with the calculated result, never with the pasted plan, and a lock turns that off',async()=>{
  const {panel:own,host,sent,set,press,badge}=setup({access:{...OPERATOR,chat:{ready:false,hint:'Set up a provider.'}}}),off=()=>asks(own).every(el=>el.disabled===true),on=()=>asks(own).every(el=>el.disabled===false);press(WIRE);press(CABLE);assert.ok(off());assert.match(host.text(),/Set up a provider\./);
  own.setAccess(OPERATOR);assert.ok(on());assert.equal(badge(),'Preview only');own.refresh({operations:{'cabling.audit':{},status:{}}});assert.match(own.serverNote.textContent,/cabling\.audit\. This page does not call them/);own.refresh({operations:{}});assert.match(own.serverNote.textContent,/lists no operation for cabling/);
  set({'speaker.length':26});for(const access of [LOCKED,VIEW_ONLY]){own.setAccess(access);assert.ok(off());assert.equal(own.capabilities,null);assert.equal(own.value('speaker.length'),'26');for(const el of asks(own))await el.onclick();own.setAccess(OPERATOR);assert.ok(on());}assert.deepEqual(sent,[]);
  set({audit_plan:'{"PRIVATE":1}'});for(const el of asks(own))await el.onclick();assert.deepEqual(sent,[speakerPrompt(evaluateSpeakerRun({...BOOKSHELF,length_ft:26})),interconnectPrompt(evaluateInterconnectRun(BALANCED))]);assert.ok(sent.every(text=>!text.includes('PRIVATE')));
});
test('a busy chat is reported and the result stays',async()=>{const busy=setup({onHandoff:()=>false});busy.press(WIRE);await busy.panel.askSpeaker.onclick();assert.match(busy.panel.notice.textContent,/Chat cannot take a message now/);assert.equal(busy.panel.notice.attributes.role,'alert');assert.ok(busy.panel.speaker.report);});
test('hostile values, JSON and operation names stay literal text',()=>{
  const {panel:own,host,set,press}=setup();press(WIRE);press(CABLE);
  for(const hostile of [XSS,SCRIPT,QUOTES]){
    for(const [part,id] of [['speaker','length'],['speaker','routing'],['interconnect','topology'],['interconnect','source_impedance_ohm']]){const field=`${part}.${id}`,before=own.value(field);set({[field]:hostile});assert.ok(!problem(own[`${part}View`]).includes(hostile),field);inert(host);set({[field]:before});}
    for(const text of [hostile,JSON.stringify(hostile),JSON.stringify([hostile]),JSON.stringify({...GOOD_SPEAKER,[hostile]:1}),JSON.stringify(changed({'result.verdict':hostile},GOOD_LINE)),JSON.stringify({...GOOD_SPEAKER,inputs:{...BOOKSHELF,[hostile]:1}}),`{"__proto__":{"ok":${JSON.stringify(hostile)}}}`]){set({audit_plan:text});assert.ok(own.auditView.text().includes('Genuine: NO'));inert(host);}
    set({audit_plan:JSON.stringify({...GOOD_SPEAKER,[hostile]:1})});assert.ok(own.auditView.text().includes(`payload.${hostile}: unknown field`));own.refresh({operations:{[`cabling.${hostile}`]:{}}});assert.ok(own.serverNote.textContent.includes(hostile));inert(host);
  }
});

// ==== 6. the page ====
test('cabling.js parses no markup, stores nothing, loads nothing external and calls no operation',()=>{
  const source=read('../cabling.js');for(const name of ['innerHTML','outerHTML','insertAdjacentHTML','document.write','DOMParser','fetch(','XMLHttpRequest','localStorage','sessionStorage','indexedDB'])assert.equal(source.includes(name),false,name);
  assert.doesNotMatch(source,/createContextualFragment|srcdoc|document\.cookie|import\(|WebSocket|sendBeacon|\beval\(|new Function|\.operation\(|\bapi\.|getUserMedia|AudioContext|applied:true|live_sound_changed:true|https?:\/\/(?!www\.w3\.org\/2000\/svg')/);assert.deepEqual([...source.matchAll(/^import .* from '(.*)';$/gm)].map(([,name])=>name),['./tuning_audit.js']);
});
test('the page has the panel right after the power panel, its deep link and its wiring',()=>{
  const html=read('../index.html'),app=read('../app.js');assert.match(html,/<section id="power"[^>]*><\/section>\s*<section id="cabling" class="card cabling-panel" data-docker><\/section>/);assert.match(html,/<a href="#power"[^>]*>[^<]*<\/a>\s*<a href="#cabling" class="browse-link" data-docker>/);assert.equal(html.match(/id="cabling"/g).length,1);
  for(const text of ["import {CablingPanel} from './cabling.js'","$('power').after($('cabling'))","new CablingPanel(api,{host:$('cabling'),onUnauthorized:()=>renewSession(),onHandoff:handToChat})",'cablingPanel?.setAccess(agentAccess)','cablingPanel?.refresh(capabilities)',"openedAtCabling=location.hash==='#cabling'","if(location.hash==='#cabling')openCabling()",'if(openedAtCabling)openCabling()',"journey.activate('calibration',{target:'cabling'})"])assert.ok(app.includes(text),text);
});
test('native mode hides the panel with its agent buttons, and the link to it',()=>{const html=read('../index.html');for(const start of ['<section id="cabling"','<a href="#cabling"'])assert.match(html.slice(html.indexOf(start)).split('>')[0],/ data-docker$/,start);assert.match(read('../style.css'),/body\[data-deployment="legacy-native"\] \[data-docker\]\{display:none!important\}/);});
test('every cabling class that the panel draws has a rule in the style sheet',()=>{
  const {panel:own,host,set}=setup(),css=read('../style.css'),used=new Set(['cabling-panel']),collect=()=>{for(const el of host.all())for(const name of `${el.className??''} ${el.attributes.class??''}`.split(' '))if(name.startsWith('cabling-'))used.add(name);};
  for(const [id,examples] of [['speaker_example',SPEAKER_EXAMPLES],['interconnect_example',INTERCONNECT_EXAMPLES]])for(const name of Object.keys(examples)){set({[id]:name});collect();}set({'interconnect.length':6,'interconnect.unit':'m','interconnect.topology':'unbalanced_rca','interconnect.parallel_ac_exposure':'none'});assert.equal(own.interconnect.report.hum_risk,'moderate');collect();
  for(const name of ['panel','charts','chart','plot','readout','grid','limit','treble','ok','warn','action_required','bar','value','curve','drop','dot','source','step','on','chosen','other'])assert.ok(used.has(`cabling-${name}`),name);for(const name of used)assert.match(css,new RegExp(`\\.${name}(?![\\w-])`),name);
});
