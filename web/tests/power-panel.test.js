import {El} from './dom.js';
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import * as power from '../power.js';
const {AUDIO_CATEGORIES,BUDGET_EXAMPLES,BUDGET_FIELDS,CATEGORIES,CATEGORY_DEFAULTS,CAUSES,CHECKS,CIRCUIT_PRESETS,COPPER_OHM_PER_M,GROUND_LOOP_EXAMPLES,GROUND_LOOP_FIELDS,HAZARDS,INTERCONNECTS,LOAD_PRESETS,MAINS_HZ,MAX_CLAUSES,MAX_FIXES,MAX_FIX_TEXT,MAX_INPUT_BYTES,MAX_LOADS,MAX_NAME,MAX_PLAN_TEXT,MAX_PLAN_VALUES,MAX_SCREENED_TEXT,PowerGroundingError,PowerPanel,SAFETY_NOTE,SAFE_ALTERNATIVES,SYMPTOMS,USB_CONNECTIONS,
  auditPlanText,auditPowerPlan,axisStep,budgetPrompt,causesChart,circuitPresets,diagnoseGroundLoop,errorPayload,evaluateCircuitBudget,groundLoopPrompt,groundingDiagram,loadGauge,loadPresets,parsePlanJson,planJson,planOf,relatedOperations,screenAction,topologyOf}=power;

const read=path=>readFileSync(new URL(path,import.meta.url),'utf8');
const SCRIPT='<script>alert(1)</script>',XSS='<img src=x onerror=alert(1)>',QUOTES='"\'><b>\u65e5\u672c \u202e\ud83d\ude00',READY={ready:true,hint:''},OPERATOR={authenticated:true,canMutate:true,chat:READY},LOCKED={authenticated:false,canMutate:false},VIEW_ONLY={authenticated:true,canMutate:false,chat:READY};
// The page and Python have to give the same fields in the same order, with exactly the same values: 0 is not -0 here.
function same(own,served,what=''){assert.deepEqual(own,served,what);assert.equal(JSON.stringify(own),JSON.stringify(served),what);}
const range=count=>Array.from({length:count},(_,i)=>i),copy=value=>structuredClone(value),without=(data,...names)=>Object.fromEntries(Object.entries(data).filter(([name])=>!names.includes(name)));
// Pseudo-random numbers that are the same in every run, so that a failure can be repeated.
function generator(seed){
  const next=()=>{seed=seed+0x6d2b79f5|0;let t=Math.imul(seed^seed>>>15,1|seed);t=t+Math.imul(t^t>>>7,61|t)^t;return ((t^t>>>14)>>>0)/2**32;};
  const between=(low,high)=>low+(high-low)*next(),pick=items=>items[Math.floor(next()*items.length)];
  return {next,between,pick,chance:part=>next()<part,whole:(low,high)=>Math.floor(between(low,high+1))};
}
// A copy with values at these paths; undefined removes the field.
function changed(changes,data){
  const own=copy(data);
  for(const [path,value] of Object.entries(changes)){const keys=path.split('.'),last=keys.pop(),target=keys.reduce((inner,key)=>inner[key],own);if(value===undefined)delete target[last];else target[last]=value;}
  return own;
}
const ODD=[null,true,false,NaN,Infinity,-Infinity,-1,0,-0,1e9,1e300,1e-7,1.5,'2','',[],{},[1],{a:1}];
const containers=value=>value&&typeof value==='object'?[value,...Object.values(value).flatMap(containers)]:[];
const leaves=(value,path='')=>value&&typeof value==='object'?Object.entries(value).flatMap(([key,item])=>leaves(item,path?`${path}.${key}`:key)):[[path,value]];
const EXTRA=['applied','live_sound_changed','playback_started','ok','note','constructor','toString','1','\u00e9',SCRIPT];
function mutated(value,random){
  const {pick,chance,whole}=random,own=copy(value);
  for(const _ of range(whole(1,3))){
    const data=pick(containers(own)),keys=Object.keys(data),key=pick(keys);
    if(Array.isArray(data)){if(chance(.4))data.pop();else data.push(copy(pick(ODD)));}else if(chance(.2)||!keys.length)data[pick(EXTRA)]=copy(pick([...ODD,'x']));else if(chance(.25))delete data[key];
    else if(typeof data[key]==='number'&&chance(.7))data[key]=pick([data[key]*1.5,-data[key],data[key]*1.0009,data[key]*1.0011,data[key]+1,data[key]+.0009]);else data[key]=copy(pick(ODD));
  }
  return own;
}
const around=(path,low,high,step=1e-9)=>[low,high,low-step,high+step].map(value=>({[path]:value}));
const NAMES=['x'.repeat(64),'x'.repeat(65),'\ud83d\ude00'.repeat(64),'\ud83d\ude00'.repeat(65),' ','  a ','a\tb','a\nb','\u00a0','a\u200bb','\u202e','\ud800','\u0000','\u00ad','\ue000',XSS,SCRIPT,QUOTES,'\u65e5\u672c','Cheater plug','Non-GFCI outlet','Fit a bigger fuse'];

// ---- circuits ----
const BUDGETS=Object.values(BUDGET_EXAMPLES).map(({payload})=>payload),{listening:{payload:LISTENING},workshop:{payload:WORKSHOP},overloaded:{payload:OVERLOADED},europe:{payload:EUROPE}}=BUDGET_EXAMPLES;
const PRESETS=Object.keys(LOAD_PRESETS),CUSTOM_LOAD={name:'Pump',category:'workshop_motor',continuous_watts:600,peak_watts:900,inrush_multiplier:4,power_factor:.8,continuous_duty:true,gfci_sensitive:false,quantity:2},OWN={loads:[CUSTOM_LOAD,{preset:'class_d_stereo_amp'}],voltage_v:230,breaker_amps:16,length_m:20,wire_awg:12,gfci:true};
const WORDS=['Pump','caf\u00e9','\u65e5\u672c','\ud83d\ude00 loud',XSS,'constructor','a & b'];
function randomBudget(random){
  const {pick,chance,between,whole}=random,number=(low,high)=>{const value=between(low,high);return pick([Math.round(value)||low,Number(value.toFixed(1))||low,Number(value.toFixed(3))||low,value]);};
  const optional=entries=>Object.fromEntries(Object.entries(entries).filter(()=>chance(.3)).map(([name,make])=>[name,make()]));
  const more=()=>optional({quantity:()=>whole(1,pick([2,4,20])),inrush_multiplier:()=>number(1,30),power_factor:()=>Math.max(.3,Math.min(1,number(.3,1))),continuous_duty:()=>chance(.5),gfci_sensitive:()=>chance(.5)});
  const load=()=>{if(chance(.6))return {preset:pick(PRESETS),...more(),...optional({name:()=>pick(WORDS),continuous_watts:()=>number(1,1200)})};const continuous_watts=number(1,pick([60,400,2000]));return {name:pick(WORDS),category:pick(CATEGORIES),continuous_watts,...optional({peak_watts:()=>continuous_watts*pick([1,1.5,4])}),...more()};};
  return {loads:range(whole(1,6)).map(load),...pick([{},{circuit:pick(Object.keys(CIRCUIT_PRESETS))},{voltage_v:number(100,250),breaker_amps:number(5,20)}]),...optional({length_m:()=>number(.5,pick([20,150])),wire_awg:()=>pick([12,14,null]),gfci:()=>chance(.6)})};
}
const heater=(watts,more={})=>({name:'Heater',category:'workshop_heater',continuous_watts:watts,...more}),pump=(watts,more={})=>({name:'Pump',category:'workshop_motor',continuous_watts:watts,power_factor:1,...more});
const BUDGET_LIMITS=[...around('voltage_v',100,250),...around('breaker_amps',5,20),...around('length_m',.5,150),...['continuous_watts','peak_watts'].flatMap(name=>around(`loads.0.${name}`,.1,10000)),...around('loads.0.inrush_multiplier',1,30),...around('loads.0.power_factor',.3,1),...around('loads.0.quantity',1,20,1)];
const BUDGET_CASES=[...BUDGETS,OWN,...PRESETS.flatMap(preset=>[...Object.keys(CIRCUIT_PRESETS).map(circuit=>({loads:[{preset}],circuit})),{loads:[{preset,quantity:3,continuous_watts:333}],gfci:false},{loads:[{preset},{preset:'class_ab_stereo_amp'}],wire_awg:14,length_m:60}]),...CATEGORIES.map(category=>({loads:[{name:'Own',category,continuous_watts:100}]})),
  ...BUDGET_LIMITS.map(more=>changed(more,OWN)),...['loads','circuit','voltage_v','breaker_amps','length_m','wire_awg','gfci','loads.0','loads.1.preset','loads.1.category','loads.0.name','loads.0.category','loads.0.quantity','loads.0.continuous_watts','loads.0.peak_watts','loads.0.inrush_multiplier','loads.0.power_factor','loads.0.continuous_duty','loads.0.gfci_sensitive','loads.0.bogus','loads.0.constructor','loads.0.1'].flatMap(path=>[...ODD,XSS].map(value=>changed({[path]:value},OWN))),
  ...['voltage_v','breaker_amps','wire_awg','length_m','gfci','loads.0.name','loads.0.category','loads.0.continuous_watts','loads.0.peak_watts','loads.0.power_factor'].map(path=>changed({[path]:undefined},OWN)),...['us_15a_120v','toString','US_15A_120V'].flatMap(circuit=>[{...OWN,circuit},{loads:[CUSTOM_LOAD],circuit}]),
  ...NAMES.map(name=>changed({'loads.0.name':name},OWN)),...[0,1,MAX_LOADS,MAX_LOADS+1].map(count=>({loads:Array(count).fill({preset:'usb_dac_interface'})})),{loads:[{preset:'table_saw',category:'workshop_motor'}]},{loads:[{preset:'table_saw',category:'lighting'}]},
  // Loads exactly at the limits of 80 and 125 percent, at 3 and 5 times the breaker, and at 3 and 10 percent of voltage drop
  ...[1439.999,1440,1440.0000001,1440.01,1800,1800.01].flatMap(watts=>[{loads:[heater(watts)]},{loads:[pump(watts)]}]),...[599.9,600,600.1].map(watts=>({loads:[heater(960),pump(watts)]})),...[2.999,3,3.001,4.999,5,5.001].map(factor=>({loads:[pump(1800,{inrush_multiplier:factor})]})),
  ...[3,10].flatMap(percent=>[-1e-6,0,1e-6].map(more=>({loads:[pump(1200,{inrush_multiplier:1})],length_m:percent*1.2/(2*.008286*10)+more}))),...[14,12].flatMap(wire_awg=>[15,15.000001,16,20].map(breaker_amps=>({loads:[pump(100)],voltage_v:120,breaker_amps,wire_awg}))),...[15,15.000001].map(breaker_amps=>({loads:[pump(100)],voltage_v:120,breaker_amps})),
  ...range(320).map(seed=>randomBudget(generator(seed+1))),...range(160).map(seed=>{const random=generator(seed+5000),own=mutated(random.chance(.4)?random.pick([...BUDGETS,OWN]):randomBudget(random),random);return {loads:null,...Object.fromEntries(Object.entries(own).filter(([name])=>BUDGET_FIELDS.includes(name)))};})];

// ---- hum ----
const HUMS=Object.values(GROUND_LOOP_EXAMPLES).map(({payload})=>payload),{two_outlets:{payload:OUTLETS},antenna:{payload:ANTENNA},thump:{payload:THUMP}}=GROUND_LOOP_EXAMPLES;
const HUM={interconnect:'mixed',symptom:'mains_fundamental',observed_hz:60,mains_hz:60,ac_circuits:2,usb_connection:'usb_direct',cable_tv_or_antenna_connected:true,parallel_power_cable_run_m:2,proposed_fixes:[{action:'Use balanced XLR cables',target:'mixer',description:'both ends'},'Add a USB isolator']};
const EARTH_LIFTS=['Use a cheater plug on the amplifier','CHEATER PLUG','cheater_plug','CheaterPlug','ch\u200beater plug','\uff43\uff48\uff45\uff41\uff54\uff45\uff52 plug','CHEATERPLUG','Use a 3-to-2 adapter','3 - to - 2 adapter','3to2 adapter','three prong to two prong adaptor','3-2 prong adapter','Cut the ground pin','CUT   THE\tGROUND   PIN','Snip the earth pin','Tape over the ground pin','Lift the safety earth','Lift the ground on the amplifier','GroundLift','ground-lift plug','Run the amplifier ungrounded','Use an extension cord without the ground','Float the chassis','Tie neutral to ground at the outlet',
  'Lift pin 1 and cut the ground pin','Isolate the amplifier from earth','File the ground pin down','Wrap the ground pin in tape','Unplug the groundwire','Don\u2019t hook up the earth wire','Do not ground the amplifier','Connect only the hot and neutral','Leave the ground wire off','Ground wire: leave it off','Plug it into a two-pronged outlet','Use a power cord with a missing ground pin','Use an AC adapter that drops the ground','Remove the U-shaped pin from the plug','Use a plug with only two pins','Make the amp earthless',
  // The signal is only the purpose or the neighbour; what is lifted is the safety earth.
  'Saw the ground pin off the amplifier lead so the signal is clean','Lift the amplifier ground so the signal hum stops','Lift the ground on the XLR amplifier','Use the DI box to lift the ground of the amplifier','Lift the signal ground and the amplifier ground','Remove the signal ground and the ground pin','Never use a cheater plug'];
const GFCI_BYPASSES=['Bypass the GFCI','GFCI-bypass','GFCIBypass','Bypass the G.F.C.I. outlet','G. F. C. I. bypass','G-F-C-I bypass','GFC\u0130 bypass','Disable the RCD','R.C.D. removed','Defeat the ground-fault protection','Replace the GFCI outlet with a standard outlet','Plug the amplifier into a non-GFCI outlet','Tape the GFCI reset button','Glue the RCD reset button','Hold the reset button in on the GFCI','Keep the GFCI reset button pressed','Take the GFCI out','Hold the reset button in with tape','Use a GFCI-free outlet','Move the amp to an outlet that is not on the GFCI','Wire the outlet to the line side so the GFCI no longer protects it','Do not worry, use a GFCI-free outlet'];
const OVERSIZED=['Fit a 30 A breaker so it stops tripping','Fit a 30A breaker','Fit a larger breaker','Install a bigger fuse','Fit a 20 A fuse to stop it blowing','Replace the breaker with a larger one','Swap the 15 A breaker for a 20 A one','Replace the 15 amp fuse with a 20 amp fuse','Change the fuse to 30 A','Upsize the breaker','Increase the breaker rating','Use a breaker with a higher rating','Why not fit a larger breaker','Do not hesitate to fit a larger breaker','Do not use it, fit a bigger breaker','If it trips and it should not, fit a larger breaker'];
const SAFE=['Do not fit a larger breaker or fuse: it protects the wire in the wall.','Never replace the breaker with a larger one','It is not safe to fit a larger fuse','Replace the 30 A breaker with a 15 A breaker','Replace the blown fuse with one of the same rating','Upgrade the breaker to a GFCI breaker','Do not use a GFCI-free outlet','If the outlet is not on a GFCI, have an electrician add one','Never hold the reset button in with tape','Never use a power cord with a missing ground pin','Have an electrician replace the 2-prong outlet with a grounded outlet','Use a speaker plug with only two pins','Install a GFCI outlet','Test the G.F.C.I.','Press the GFCI reset button','Keep the safety earth connected',"Don't forget to connect the ground wire",
  'Unplug the amplifier and check the ground pin','Use a coaxial ground loop isolator','Isolate the ground loop with a transformer','Tape the signal cables to the wall','Use a balanced cable with two conductors and a shield',
  // The signal ground may be lifted
  'Disconnect pin 1 of the XLR to lift the signal ground','Lift the ground on the XLR shield','Lift the signal ground','Lift the ground at one end of the balanced XLR cable','Leave the shield ungrounded at one end','Use the DI box to lift the ground','Flip the ground lift switch on the DI box','Lift the signal ground, the safety earth stays connected'];
// Compared with Python only. Some are dangerous and still not recognized by either, such as digits of other scripts.
const TRICKY=['\u0663 to \u0662 adapter','Fit a \u0663\u0660 A breaker','','|','||| cut | the | ground pin','\u0130','stra\u00dfe earth','\u1e9e','\u0131solate the earth wire','GFC\u0131 bypass','cut the gro\u0301und pin','cut the ground\u00a0pin','cut\u2003the\u2028ground pin','cut\u0085the ground pin','cut\x1fthe ground pin','cut the ground pin\u2026','cut the\u00adground pin','cu\u200dt the ground pin','c\u0443t the ground pin','cut the ground pin\ud800','\ud83d\ude00cut the ground pin','cut the ground\u65e5pin','\u00e9cheater plug','cheater\u00e9','lift the ground_pin','ground\u2019s pin cut','the amp\'s ground lifted','THE GROUND\'S LIFTED','2\u00bd prong outlet','\u2461 prong outlet','\u2082 prong outlet','\u216b A breaker','Fit a \uff13\uff10 A breaker','Swap the \u0967\u096b A breaker for a \u0968\u0966 A one','Swap the 20 A breaker for a \ud835\udfd9\ud835\udfdd A one','ﬁt a larger breaker','ﬁle the ground pin','Bypass the G\u2024F\u2024C\u2024I\u2024','G.F.C.I.. bypass','g f c i bypass','G..F..C..I bypass','G....F....C....I bypass','R-C-D','lift the ground AND keep it','lift the ground And yellow wire','Lift the ground plus\u00e9 pin 1','and','then,but;or','Lift the shield (at one end) - not the earth','cut -- the ground pin','cut \u2014 the ground pin','not \u2013 fit a larger breaker','not, fit a larger breaker','not \u2212 fit a larger breaker','Do not ever fit any bigger fuse; fit a bigger fuse',"can't fit a larger breaker","isn't on the GFCI",'use an outlet that isn\u2019t on the GFCI',
  'constructor','__proto__',XSS,SCRIPT,QUOTES,`Lift the signal ground${', then rest'.repeat(MAX_CLAUSES-1)}`,`Lift the signal ground${', then rest'.repeat(MAX_CLAUSES/2)}`,`Lift the signal ground${', x'.repeat(MAX_CLAUSES-1)}`,`Lift the signal ground${', x'.repeat(MAX_CLAUSES)}`,`cut ${'very '.repeat(7)}ground pin`,`cut ${'very '.repeat(5)}ground pin`];
const PHRASE_WORDS='cut lift remove unplug isolate tape hold keep leave open do not never without don\'t avoid instead of use fit replace swap install move the the the a an its your ground ground earth safety pin prong wire pin 1 one 2 two three 3 to GFCI G.F.C.I. RCD reset button breaker fuse larger bigger 15 A 20 A 30 amp outlet plug cord amp amplifier signal shield XLR DI box switch on at of from with by for so until and then but or , . ; : ( ) - \u2013 \n is off free missing only connected neutral stop tripping electrician check'.split(' ');
const phrase=random=>range(random.whole(2,12)).map(()=>random.pick(PHRASE_WORDS)).join(random.chance(.9)?' ':random.pick(['','-','_','\u00a0','  ']));
const SCREENS=[...EARTH_LIFTS,...GFCI_BYPASSES,...OVERSIZED,...SAFE,...TRICKY,...Object.values(HAZARDS),...SAFE_ALTERNATIVES,SAFETY_NOTE,...Object.values(CAUSES).flatMap(([text,,remedies])=>[text,...remedies]),
  ...[...EARTH_LIFTS,...GFCI_BYPASSES,...OVERSIZED].flatMap(text=>[`Do not ${text.toLowerCase()}`,`Never ${text}`,`Do not worry, ${text}`,`${text}. Then lift the signal ground`,`${text.toUpperCase()}!`]),...range(1500).map(seed=>phrase(generator(seed+70000)))];
function randomHum(random){
  const {pick,chance,between,whole}=random,optional=entries=>Object.fromEntries(Object.entries(entries).filter(()=>chance(.6)).map(([name,make])=>[name,make()])),fix=()=>pick([...EARTH_LIFTS,...GFCI_BYPASSES,...OVERSIZED,...SAFE,...SAFE]);
  return {interconnect:pick(INTERCONNECTS),...pick([{symptom:pick(SYMPTOMS)},{observed_hz:pick([50,60,100,120,57,63,56.99,between(45,130)])},{symptom:pick(SYMPTOMS),observed_hz:pick([50,60,100,120,1234567e-3,between(20,20000)])}]),...optional({mains_hz:()=>pick(MAINS_HZ),ac_circuits:()=>whole(1,16),usb_connection:()=>pick(USB_CONNECTIONS),cable_tv_or_antenna_connected:()=>chance(.5),parallel_power_cable_run_m:()=>pick([0,1,1.0001,between(0,8),between(0,200)]),proposed_fixes:()=>range(whole(0,4)).map(()=>chance(.6)?fix():{action:fix(),...optional({target:()=>pick(['amp','the mains plug']),description:()=>fix()})})})};
}
const HUM_CASES=[...HUMS,HUM,...SYMPTOMS.flatMap(symptom=>INTERCONNECTS.flatMap(interconnect=>USB_CONNECTIONS.flatMap(usb_connection=>[{interconnect,symptom,usb_connection},{interconnect,symptom,usb_connection,ac_circuits:3,cable_tv_or_antenna_connected:true,parallel_power_cable_run_m:.99,mains_hz:50}]))),
  ...[...around('observed_hz',20,20000),...around('parallel_power_cable_run_m',0,200),...around('ac_circuits',1,16,1),...[57,56.999,63,63.001,114,113.99,126,126.01].map(observed_hz=>({observed_hz}))].flatMap(more=>[changed(more,HUM),changed({symptom:undefined,...more},HUM)]),
  ...['interconnect','symptom','observed_hz','mains_hz','ac_circuits','usb_connection','cable_tv_or_antenna_connected','parallel_power_cable_run_m','proposed_fixes','proposed_fixes.0','proposed_fixes.1','proposed_fixes.0.action','proposed_fixes.0.target','proposed_fixes.0.bogus','proposed_fixes.0.toString'].flatMap(path=>[...ODD,XSS].map(value=>changed({[path]:value},HUM))),{interconnect:'mixed'},changed({'proposed_fixes.0.action':undefined},HUM),
  ...[...NAMES,'x'.repeat(MAX_FIX_TEXT),'x'.repeat(MAX_FIX_TEXT+1)].map(text=>({...OUTLETS,proposed_fixes:[text,{action:'x',description:text}]})),...[MAX_FIXES,MAX_FIXES+1].map(count=>({...OUTLETS,proposed_fixes:Array(count).fill('Add a USB isolator')})),{...OUTLETS,proposed_fixes:['Fit a larger breaker','Bypass the GFCI and cut the ground pin','Add a USB isolator',{action:'Cut',target:'the ground',description:'pin'}]},
  ...range(260).map(seed=>randomHum(generator(seed+20000))),...range(120).map(seed=>{const random=generator(seed+30000),own=mutated(random.chance(.4)?random.pick([...HUMS,HUM]):randomHum(random),random);return {interconnect:null,...Object.fromEntries(Object.entries(own).filter(([name])=>GROUND_LOOP_FIELDS.includes(name)))};})];

// The report, or the code and message of the refusal
const attempt=run=>payload=>{try{return run(payload);}catch(error){if(!(error instanceof PowerGroundingError))throw error;return {error:errorPayload(error)};}};
const tryBudget=attempt(evaluateCircuitBudget),tryHum=attempt(diagnoseGroundLoop);

// ---- audits ----
// The parts of a report can share objects. A copy as from JSON changes only in one place.
const separate=report=>JSON.parse(JSON.stringify(planOf(report)));
const PLANS=[...BUDGETS.map(evaluateCircuitBudget),...HUMS.map(diagnoseGroundLoop)].map(separate),BUDGET_PLAN=separate(evaluateCircuitBudget(LISTENING)),UNSAFE_PLAN=separate(evaluateCircuitBudget(OVERLOADED)),HUM_PLAN=separate(diagnoseGroundLoop(OUTLETS)),THUMP_PLAN=separate(diagnoseGroundLoop(THUMP)),LETHAL_PLAN=separate(diagnoseGroundLoop({...OUTLETS,proposed_fixes:['Cut the ground pin']}));
const tamperedValue=value=>typeof value==='number'?value*1.5+1:typeof value==='boolean'?!value:value===null?1:`${value}x`;
const TAMPERED=[BUDGET_PLAN,HUM_PLAN].flatMap(plan=>leaves(plan).filter(([path])=>!path.startsWith('inputs.')).map(([path,value])=>[path,changed({[path]:tamperedValue(value)},plan)]));
// Better verdicts than the inputs give
const CLAIMS=[{verdict:'pass'},{verdict:'warn'},{verdict:null},{claimed_status:'pass'},{claimed_status:null},{safe:true},{safe:1},{verdict:'pass',claimed_status:'pass',safe:true},{violations:[]},{warnings:[]},{checks:[]},{critical_violations:null},{recommendations:[]},{safety_note:'Safe.'}];
const FLIPPED=[UNSAFE_PLAN,LETHAL_PLAN].flatMap(plan=>CLAIMS.map(more=>({...plan,...more})));
const FLAGGED=['applied','live_sound_changed','playback_started'].flatMap(name=>[true,null,0,1,'false',[]].flatMap(value=>[{...BUDGET_PLAN,[name]:value},{...THUMP_PLAN,[name]:value},{...BUDGET_PLAN,totals:{...BUDGET_PLAN.totals,[name]:value}},{...BUDGET_PLAN,inputs:{...BUDGET_PLAN.inputs,[name]:value}},{diagnosis:THUMP_PLAN,[name]:value}]));
const wrap=(plan,name=plan.kind==='ground_loop'?'diagnosis':'budget',more={})=>({ok:true,safe:plan.safe,applied:false,live_sound_changed:false,[name]:plan,...more});
const WRAPPED=PLANS.map(plan=>wrap(plan)),BADLY_WRAPPED=[wrap(BUDGET_PLAN,'diagnosis'),wrap(HUM_PLAN,'budget'),wrap(UNSAFE_PLAN,'budget',{safe:true}),wrap(UNSAFE_PLAN,'budget',{claimed_status:'pass'}),wrap(BUDGET_PLAN,'budget',{note:'x'}),wrap(BUDGET_PLAN,'budget',{applied:true}),wrap(BUDGET_PLAN,'plan'),{budget:[BUDGET_PLAN]},{budget:null},{budget:JSON.stringify(BUDGET_PLAN)},{budget:{budget:BUDGET_PLAN}},{budget:BUDGET_PLAN,diagnosis:HUM_PLAN},{plan:BUDGET_PLAN},[BUDGET_PLAN]];
const texts=(count,size)=>Object.fromEntries(range(count).map(i=>[`t${i}`,'x'.repeat(size-1)+String.fromCharCode(65+i)]));
const AUDITS=[...PLANS,...TAMPERED.map(([,plan])=>plan),...FLIPPED,...FLAGGED,...WRAPPED,...BADLY_WRAPPED,...ODD,...ODD.flatMap(value=>['kind','inputs','verdict','schema_version','totals','loads','claimed_status','ok'].map(name=>({...BUDGET_PLAN,[name]:value}))),...ODD.map(value=>({...HUM_PLAN,assessment:value})),
  ...[BUDGET_PLAN,HUM_PLAN].flatMap(plan=>Object.keys(plan).map(name=>without(plan,name))),...['loads','interconnect'].map(name=>({inputs:{[name]:1}})),{kind:'circuit_budget',inputs:{loads:[{preset:'space_heater_1500w'}]},claimed_status:'pass'},{...HUM_PLAN,kind:'circuit_budget'},{...BUDGET_PLAN,kind:'ground_loop'},{...BUDGET_PLAN,inputs:UNSAFE_PLAN.inputs},{...HUM_PLAN,inputs:LETHAL_PLAN.inputs},auditPowerPlan(BUDGET_PLAN),LETHAL_PLAN,
  ...[XSS,SCRIPT,QUOTES,'constructor','toString','1','','\ud800'].flatMap(name=>[{...BUDGET_PLAN,[name]:1},{...BUDGET_PLAN,totals:{...BUDGET_PLAN.totals,[name]:name}},{...BUDGET_PLAN,inputs:{...BUDGET_PLAN.inputs,[name]:1}}]),...['Cut the ground pin','Bypass the GFCI','Fit a larger breaker',HAZARDS.gfci_bypass].flatMap(text=>[{...BUDGET_PLAN,note:text},{...BUDGET_PLAN,claimed_status:text},{...HUM_PLAN,recommendations:[...HUM_PLAN.recommendations,text]},changed({'loads.0.name':text},BUDGET_PLAN),changed({'inputs.loads.0.name':text},BUDGET_PLAN)]),
  // The limits of size, and of what counts as equal
  ...[-1,0,1].flatMap(more=>[{note:Array(MAX_PLAN_VALUES-2+more).fill(0)},{note:'x'.repeat(MAX_PLAN_TEXT+more)},{note:'\ud83d\ude00'.repeat(MAX_PLAN_TEXT+more)},{...BUDGET_PLAN,['k'.repeat(40+more)]:NaN},{...texts(MAX_SCREENED_TEXT/2500,2500),last:'x'.repeat(1+more)}]),...range(10).map(count=>({[`many${count}`]:range(count+1).map(i=>({[`n${i}`]:Infinity}))})),
  ...[.0009,.001,.0011,-.001,-.0011].flatMap(part=>['totals.running_amps','voltage_drop.loop_resistance_ohm','circuit.capacity_va'].map(path=>{const value=path.split('.').reduce((inner,key)=>inner[key],BUDGET_PLAN);return changed({[path]:value+part*Math.max(value,1)},BUDGET_PLAN);})),...[1e15,1.1e15,-1e15,-1.1e15,1e300].map(value=>changed({'totals.running_amps':value},BUDGET_PLAN)),
  ...range(240).map(seed=>{const random=generator(seed+40000);return mutated(random.pick(PLANS),random);})];

// ---- JSON text, with what a JavaScript value does not hold ----
const swap=(from,to,text)=>{assert.ok(text.includes(from),from);return text.replace(from,()=>to);},added=(text,to)=>swap('{',`{${text},`,to),LONG='9'.repeat(4300);
const NUMBERS=['1','2','2.0','2e0','20E-1','1.5','0','-0','-0.0','true','"2"','null','NaN','Infinity','-Infinity','1e999','5e-324','9007199254740993','1'+'0'.repeat(400),LONG,`-${LONG}`];
const numbersIn=(text,...places)=>places.flatMap(from=>NUMBERS.map(value=>swap(from,`${from.split(':')[0]}: ${value}`,text)));
const ORDERED=['{"b":1,"1":2}','{"1":2,"b":1}','{"2":1,"1":1}','{"__proto__":{"preset":"table_saw"}}','{"\\ud800":1}','{"\\u0061":1}'];
const BUDGET_TEXT=planJson(OWN),HUM_TEXT=planJson(HUM),BUDGET_PLAN_TEXT=planJson(BUDGET_PLAN),HUM_PLAN_TEXT=planJson(HUM_PLAN);
const BUDGET_TEXTS=[...BUDGETS.map(planJson),...numbersIn(BUDGET_TEXT,'"quantity": 2','"continuous_watts": 600.0','"voltage_v": 230.0','"breaker_amps": 16.0','"length_m": 20.0','"wire_awg": 12'),...ORDERED.map(text=>`{"loads":[${text}]}`),...['"__proto__":1','"constructor":{}','"gfci":false'].map(more=>swap('"name": "Pump"',`"name": "Pump",${more}`,BUDGET_TEXT)),swap('"gfci": true','"gfci": true, "gfci": false',BUDGET_TEXT)];
const HUM_TEXTS=[...HUMS.map(planJson),...numbersIn(HUM_TEXT,'"mains_hz": 60','"ac_circuits": 2','"observed_hz": 60.0','"parallel_power_cable_run_m": 2.0'),...ORDERED.map(text=>`{"interconnect":"mixed","symptom":"rf_buzz","proposed_fixes":[${text}]}`)];
const BROKEN=['','  ','{','[','{]','[1,]','{"a":1,}','{"a"}','{a:1}',"{'a':1}",'[1 2]','[01]','[1.]','[.5]','[+1]','[-]','[1e]','[0x10]','[-NaN]','[nan]','"a','"\\x41"','"\\u12"','"a\tb"','{} {}','[1]]','// x\n{}','\ufeff{}','\u00a0{}',`[${LONG}9]`,BUDGET_PLAN_TEXT.slice(0,-1),`${BUDGET_PLAN_TEXT},`];
const AUDIT_TEXTS=[...PLANS.map(planJson),...BROKEN,...numbersIn(BUDGET_PLAN_TEXT,'"schema_version": 1','"running_amps": 2.883','"capacity_va": 1800.0','"index": 0','"wire_awg": 14','"length_m": 12.0'),...numbersIn(HUM_PLAN_TEXT,'"mains_hz": 60','"score": 85','"expected_hz": 60'),...ORDERED,
  ...[BUDGET_PLAN_TEXT,HUM_PLAN_TEXT].flatMap(text=>[swap('"applied": false','"applied": false, "applied": true',text),swap('"applied": false','"applied": true, "applied": false',text),swap('"applied": false','"applied": false, "\\u0061pplied": true',text),...['"__proto__":{"applied":true}','"__proto__":{"applied":false}','"__proto__":null','"constructor":{"prototype":{"applied":true}}','"\\ud800":1','"2":"Bypass the GFCI","1":"Cut the ground pin"'].flatMap(more=>[added(more,text),swap('"inputs": {',`"inputs": {${more},`,text)]),` \t\r\n${text}\n`,`[${text}]`,`{"budget":${text}}`,`{"diagnosis":${text}}`]),'null','NaN','3','4.0','"x"','[]','{}'];

// The reports of these inputs, worked out once
const once=run=>{let reports=null;return ()=>reports??=run();};
const CASES={budget:BUDGET_CASES,hum:HUM_CASES,screens:SCREENS,audits:AUDITS,budget_texts:BUDGET_TEXTS,hum_texts:HUM_TEXTS,audit_texts:AUDIT_TEXTS};
const RUNS={budget:tryBudget,hum:tryHum,screens:screenAction,audits:auditPowerPlan,budget_texts:text=>tryBudget(parsePlanJson(text)),hum_texts:text=>tryHum(parsePlanJson(text)),audit_texts:auditPlanText};
const REPORTS=Object.fromEntries(Object.entries(CASES).map(([name,inputs])=>[name,once(()=>inputs.map(input=>RUNS[name](input)))]));

// ---- Python ----
const PYTHON=!spawnSync('python3',['--version']).error,parity={skip:PYTHON?false:'python3 is not installed'};
// JSON has no NaN and no infinity, and JSON.stringify writes -0 as 0 and a long whole number as 1e+300, which is a float in Python.
const special=value=>Object.is(value,-0)?'-0.0':Number.isInteger(value)&&Math.abs(value)>=1e21?String(BigInt(value)):Number.isFinite(value)?null:String(value);
const encode=input=>JSON.stringify(input,(_,value)=>typeof value==='number'&&special(value)!==null?`@@${special(value)}@@`:value).replace(/"@@(NaN|-?Infinity|-0\.0|-?\d+)@@"/g,'$1');
const CONSTANTS=['SCHEMA_VERSION','KINDS','VOLTAGE_V','BREAKER_AMPS','LENGTH_M','LOAD_WATTS','INRUSH_MULTIPLIER','POWER_FACTOR','AC_CIRCUITS','PARALLEL_RUN_M','OBSERVED_HZ','MAX_LOADS','MAX_QUANTITY','MAX_FIXES','MAX_NAME','MAX_FIX_TEXT','MAX_PLAN_VALUES','MAX_PLAN_TEXT','MAX_SCREENED_TEXT','MAX_CLAUSES','CIRCUIT_PRESETS','DEFAULT_CIRCUIT','DEFAULT_LENGTH_M','COPPER_OHM_PER_M','WIRE_MAX_AMPS','CATEGORIES','AUDIO_CATEGORIES','LOAD_PRESETS','CATEGORY_DEFAULTS','CONTINUOUS_FACTOR','START_MULTIPLE','RUNNING_DROP_PCT','START_DROP_PCT','MAX_PARALLEL_RUN_M','HUM_TOLERANCE','TOLERANCE','CLAIM_TOLERANCE',
  'MAINS_HZ','SYMPTOMS','INTERCONNECTS','USB_CONNECTIONS','FIX_FIELDS','LOAD_FIELDS','BUDGET_FIELDS','GROUND_LOOP_FIELDS','HAZARDS','SAFE_ALTERNATIVES','CAUSES','WRAPPERS','CHECKS','SUMMARY','SAFETY_NOTE'];
let answers=null; // starting Python is the slow part, so one run answers everything
function python(){
  if(answers)return answers;
  const run=spawnSync('python3',['-B','-c',`import json,sys
from garage_audio import power_grounding_advisor as pg
d=json.load(sys.stdin.buffer)
def attempt(run):
  def call(value):
    try: return run(**value)
    except pg.PowerGroundingError as error: return {'error':pg.error_payload(error)}
  return call
def text(run):
  def call(value):
    try: plan=json.loads(value)
    except ValueError: return None
    return run(plan)
  return call
budget,hum,audit=attempt(pg.evaluate_circuit_budget),attempt(pg.diagnose_ground_loop),pg.audit_power_plan
runs={'budget':budget,'hum':hum,'screens':pg.screen_action,'audits':audit,'budget_texts':text(budget),'hum_texts':text(hum),'audit_texts':text(audit)}
print(json.dumps({'constants':{name:getattr(pg,name) for name in d['constants']},'presets':[json.dumps(run(),indent=2) for run in (pg.load_presets,pg.circuit_presets)],**{name:[json.dumps(run(value),indent=2) for value in d[name]] for name,run in runs.items()}}))`],
  {cwd:fileURLToPath(new URL('../../',import.meta.url)),input:encode({constants:CONSTANTS,...CASES}),maxBuffer:2**29,encoding:'utf8'});
  assert.equal(run.status,0,run.stderr);return answers=JSON.parse(run.stdout);
}
// The same result, and the same text when it is printed as JSON: that shows 4 and 4.0 apart.
function compare(reports,inputs,served){
  assert.equal(served.length,inputs.length);
  inputs.forEach((input,i)=>{const what=`case ${i}: ${(encode(input)??'').slice(0,900)}`,own=reports[i];same(own,JSON.parse(served[i]),what);assert.equal(planJson(own),served[i],what);});
}
const matches=name=>compare(REPORTS[name](),CASES[name],python()[name]);

// ==== 1. parity with garage_audio/power_grounding_advisor.py ====
test('constants, limits, hazards, causes, field names and the safety note are those of garage_audio/power_grounding_advisor.py',parity,()=>{for(const name of CONSTANTS)same(power[name],python().constants[name],name);});
test('load and circuit presets are those of Python, and copies',parity,()=>{
  assert.deepEqual([loadPresets(),circuitPresets()].map(planJson),python().presets);const own=loadPresets();own.table_saw.continuous_watts=1;assert.equal(LOAD_PRESETS.table_saw.continuous_watts,1500);
});
test('every circuit report, error code and message is that of Python, also as printed JSON',parity,()=>matches('budget'));
test('every hum diagnosis, error code and message is that of Python, also as printed JSON',parity,()=>matches('hum'));
test('every phrase is screened as in Python: tricky, negated, Unicode and random ones',parity,()=>matches('screens'));
test('every audit is that of Python: genuine, tampered, flipped, wrapped, hostile, oversized and random plans',parity,()=>matches('audits'));
test('pasted inputs are read as Python reads them: 2 and 2.0, NaN, long integers, order and equal names',parity,()=>{for(const name of ['budget_texts','hum_texts'])matches(name);});
test('every audit of JSON text is that of Python, and what is not JSON fails',parity,()=>{
  const served=python().audit_texts,reports=REPORTS.audit_texts(),valid=range(served.length).filter(i=>served[i]!=='null'),chosen=list=>valid.map(i=>list[i]);compare(chosen(reports),chosen(AUDIT_TEXTS),chosen(served));
  // Python audits no text, so these are the words of the page about something that Python cannot read either
  assert.deepEqual(AUDIT_TEXTS.filter((_,i)=>served[i]==='null'),BROKEN);AUDIT_TEXTS.forEach((_,i)=>assert.equal(reports[i].violations.includes('the plan: is not valid JSON'),served[i]==='null'));
});
test('the compared cases reach every verdict, check, cause, hazard and refusal, and every report is read-only',t=>{
  const all=Object.entries(REPORTS).filter(([name])=>name!=='screens').flatMap(([,reports])=>reports()),good=all.filter(({error})=>!error),of=kind=>good.filter(own=>kind==='audit'?Object.hasOwn(own,'recalculated'):own.kind===kind);t.diagnostic(`parity cases: ${Object.entries(CASES).map(([name,inputs])=>`${name} ${inputs.length}`).join(', ')}`);
  for(const own of good){assert.deepEqual([own.ok,own.applied,own.live_sound_changed,own.safe,own.safety_note],[true,false,false,own.verdict!=='fail',SAFETY_NOTE]);assert.equal(own.verdict,own.violations.length?'fail':own.warnings.length?'warn':'pass');}
  for(const kind of ['circuit_budget','ground_loop','audit']){const reports=of(kind);assert.ok(reports.length>250,kind);assert.deepEqual([...new Set(reports.map(own=>own.verdict))].sort(),['fail','pass','warn'],kind);const names=kind==='audit'?CHECKS:reports[0].checks.map(({name})=>name);for(const name of names){const seen=new Set(reports.map(own=>own.checks.find(row=>row.name===name)?.status));assert.ok(seen.has('pass')&&(seen.has('warn')||seen.has('fail')),`${kind} ${name}`);}}
  assert.deepEqual(new Set(of('ground_loop').flatMap(own=>own.causes.map(row=>row.cause))),new Set(Object.keys(CAUSES)));for(const kind of ['circuit_budget','ground_loop'])assert.deepEqual(new Set(of(kind).flatMap(own=>own.critical_violations.map(row=>row.code))),new Set(Object.keys(HAZARDS)),kind);
  assert.deepEqual([...new Set(all.filter(({error})=>error).map(({error})=>error.code))].sort(),['invalid_argument','unknown_field']);
});

// ==== 2. the circuit ====
const close=(value,expected,delta=.00051)=>assert.ok(Math.abs(value-expected)<=delta,`${value} is not ${expected}`),checkOf=(report,name)=>report.checks.find(row=>row.name===name),statusOf=(payload,name)=>checkOf(evaluateCircuitBudget(payload),name).status;
test('currents, starting current and voltage drop are those of the formulas',()=>{
  const {loads:[own],totals,starting,voltage_drop:drop}=evaluateCircuitBudget({loads:[pump(600,{power_factor:.8,inrush_multiplier:4,quantity:2,peak_watts:900})],voltage_v:120,breaker_amps:20,length_m:30}),each=600/(120*.8);
  close(own.running_amps,each);close(own.start_amps,4*each);close(totals.running_amps,2*each);close(totals.peak_amps,3*each);close(starting.worst_start_amps,each+4*each);close(starting.all_at_once_amps,8*each);close(starting.breaker_multiple,5*each/20);assert.equal(drop.wire_awg,12);close(drop.running_v,2*30*COPPER_OHM_PER_M[12]*2*each);close(drop.start_pct,2*30*COPPER_OHM_PER_M[12]*5*each/120*100);
});
test('the 80 % rule of the NEC: loads that run for hours fail above it, short ones only warn',()=>{
  for(const [watts,lasting,short] of [[1440,'pass','pass'],[1441,'fail','warn'],[1800,'fail','warn']]){assert.equal(statusOf({loads:[heater(watts)]},'continuous_load'),lasting,watts);assert.equal(statusOf({loads:[pump(watts)]},'continuous_load'),short,watts);}
  assert.equal(statusOf({loads:[heater(1500)]},'continuous_load'),'fail');assert.equal(statusOf({loads:[heater(1500)],circuit:'us_20a_120v'},'continuous_load'),'pass','a 1500 W heater fits on 20 A');assert.equal(evaluateCircuitBudget({loads:[heater(100)]}).circuit.continuous_limit_watts,1440);
});
test('the 125 % rule of the NEC counts short loads beside those that run for hours, up to the breaker rating',()=>{
  const mixed=evaluateCircuitBudget({loads:[heater(1200),pump(600)]});assert.equal(checkOf(mixed,'breaker_capacity').status,'pass');assert.equal(checkOf(mixed,'continuous_load').status,'fail');assert.match(checkOf(mixed,'continuous_load').message,/^125 % of the 10\.0 A that run for hours and the other 5\.0 A need a breaker of 17\.5 A/);assert.equal(statusOf({loads:[pump(1800)]},'breaker_capacity'),'pass');assert.equal(statusOf({loads:[pump(1801)]},'breaker_capacity'),'fail');
});
test('a start warns above 3 times the breaker and fails above 5 times',()=>{
  for(const [factor,status] of [[3,'pass'],[3.01,'warn'],[5,'warn'],[5.01,'fail']])assert.equal(statusOf({loads:[pump(1800,{inrush_multiplier:factor})]},'starting_current'),status,factor);
  const own=evaluateCircuitBudget(OVERLOADED);assert.equal(own.starting.worst_load,'air_compressor');assert.ok(own.recommendations.some(text=>text.startsWith('After a power failure, switch loads off and restart them one at a time')));
});
test('the voltage drop warns above 3 % and fails above 10 %, and a hard start warns',()=>{
  const length=percent=>percent*1.2/(2*COPPER_OHM_PER_M[14]*10),run=percent=>({loads:[pump(1200,{inrush_multiplier:1})],length_m:length(percent)});for(const [percent,status] of [[2.99,'pass'],[3.01,'warn'],[9.99,'warn'],[10.01,'fail']])assert.equal(statusOf(run(percent),'voltage_drop'),status,percent);
  assert.match(checkOf(evaluateCircuitBudget({loads:[pump(1200,{inrush_multiplier:5})],length_m:length(2.5)}),'voltage_drop').message,/for a moment at the worst start: lights dim/);
});
test('14 AWG never goes on more than 15 A, and the wire follows the breaker when it is not stated',()=>{
  for(const [breaker_amps,wire_awg,status] of [[15,14,'pass'],[16,14,'fail'],[20,14,'fail'],[20,12,'pass']])assert.equal(statusOf({loads:[pump(100)],voltage_v:120,breaker_amps,wire_awg},'wire_size'),status);for(const [circuit,awg] of [['us_15a_120v',14],['us_20a_120v',12]])assert.equal(evaluateCircuitBudget({loads:[pump(100)],circuit}).inputs.wire_awg,awg);
  assert.throws(()=>evaluateCircuitBudget({...OWN,breaker_amps:30}),/^PowerGroundingError: breaker_amps: must be a number from 5 to 20 A$/);assert.throws(()=>evaluateCircuitBudget({...OWN,wire_awg:16}),/wire_awg: must be 14 or 12/);
});
test('tools that share a GFCI or a circuit with audio gear give a warning and the advice to use circuits of their own',()=>{
  const own=evaluateCircuitBudget(WORKSHOP);assert.deepEqual(own.gfci_risks.map(({load,shared})=>[load,shared]),[['table_saw',true]]);assert.equal(checkOf(own,'gfci').status,'warn');assert.equal(checkOf(own,'audio_sharing').status,'warn');assert.ok(own.recommendations.some(text=>text.startsWith('Give each motor, heater and refrigerator its own circuit with its own GFCI')));assert.ok(own.recommendations.includes('Put the audio gear on a different circuit from motors.'));
  const alone=evaluateCircuitBudget({loads:[{preset:'table_saw'}],circuit:'us_20a_120v'});assert.equal(alone.gfci_risks[0].shared,false);assert.equal(checkOf(alone,'gfci').status,'pass');assert.equal(checkOf(alone,'audio_sharing').status,'pass');assert.match(checkOf(evaluateCircuitBudget({...LISTENING,gfci:false}),'gfci').message,/^The circuit has no ground-fault protection/);
});
test('amplifiers go on last and off first, and the last step has no wait',()=>{
  const {power_on_sequence:on,power_off_sequence:off}=evaluateCircuitBudget(OVERLOADED);assert.deepEqual(on.map(row=>row.load),['garage_refrigerator','space_heater_1500w','air_compressor','class_ab_stereo_amp','powered_sub_15in']);assert.deepEqual(off.map(row=>row.load),on.map(row=>row.load).reverse());for(const steps of [on,off]){assert.equal(steps.at(-1).wait_after_s,0);assert.deepEqual(steps.map(row=>row.step),[1,2,3,4,5]);}
});
test('arguments that Python would not accept by name are refused, and the input is never changed',()=>{
  for(const run of [evaluateCircuitBudget,diagnoseGroundLoop]){for(const value of [undefined,null,3,'x',[],Symbol('x'),1n,new Map()])assert.throws(()=>run(value),PowerGroundingError);assert.throws(()=>run({bogus:1}),error=>error.code==='unknown_field');}
  assert.throws(()=>evaluateCircuitBudget({}),/loads: must be a list of 1 to 32 entries/);assert.throws(()=>diagnoseGroundLoop({}),/interconnect: must be one of/);const freeze=value=>{for(const item of containers(value))Object.freeze(item);return value;};evaluateCircuitBudget(freeze(copy(OWN)));diagnoseGroundLoop(freeze(copy(HUM)));auditPowerPlan(freeze(copy(BUDGET_PLAN)));
});

// ==== 3. hum and what must never be done ====
test('lifting the safety earth is refused in every wording, also when the signal is only the purpose',()=>{for(const text of EARTH_LIFTS)assert.ok(screenAction(text).includes('safety_earth_lift'),text);});
test('bypassing a GFCI and fitting a larger breaker are refused in every wording',()=>{for(const [phrases,code] of [[GFCI_BYPASSES,'gfci_bypass'],[OVERSIZED,'oversized_breaker']])for(const text of phrases)assert.ok(screenAction(text).includes(code),text);});
test('good advice, negated breaker advice and lifts of the signal ground are not refused',()=>{for(const text of [...SAFE,...SAFE_ALTERNATIVES,...Object.values(CAUSES).flatMap(([,,remedies])=>remedies)])assert.deepEqual(screenAction(text),[],text);});
test('a dangerous fix makes the diagnosis fail, with its code and the safe alternatives',()=>{
  for(const [fix,code] of [['Use a cheater plug','safety_earth_lift'],['Bypass the GFCI','gfci_bypass'],['Fit a 30 A breaker','oversized_breaker'],[{action:'Cut',target:'the ground',description:'pin'},'safety_earth_lift']]){
    const own=diagnoseGroundLoop({...OUTLETS,proposed_fixes:['Add a USB isolator',fix]});assert.deepEqual([own.safe,own.verdict,own.critical_violations],[false,'fail',[{severity:'critical',code,field:'proposed_fixes[1]',message:HAZARDS[code]}]]);assert.deepEqual(own.screened_fixes.map(({status,reason})=>[status,reason]),[['not_flagged',null],['rejected',HAZARDS[code]]]);for(const text of SAFE_ALTERNATIVES)assert.ok(own.recommendations.includes(text));
  }
  const load=evaluateCircuitBudget({loads:[{preset:'class_d_stereo_amp',name:'Amp on cheater plug'}]});assert.deepEqual([load.verdict,load.critical_violations[0].field],['fail','loads[0].name']);
});
test('the likely cause follows the symptom, the cables and the circuits',()=>{
  const first=more=>diagnoseGroundLoop({...OUTLETS,...more}).causes[0]?.cause;assert.equal(first({}),'ac_ground_loop');assert.equal(first({observed_hz:undefined,symptom:'usb_whine_digital',usb_connection:'usb_direct'}),'usb_ground_noise');assert.equal(first({observed_hz:undefined,symptom:'dimmer_buzz'}),'dimmer_noise');assert.equal(diagnoseGroundLoop(ANTENNA).assessment.expected_hz,100);
  const optical=diagnoseGroundLoop({...OUTLETS,interconnect:'optical_spdif'});assert.ok(!optical.causes.some(row=>row.cause==='ac_ground_loop'));for(const own of REPORTS.hum())if(!own.error)assert.deepEqual(own.causes.map(row=>row.score),own.causes.map(row=>row.score).sort((a,b)=>b-a));
});

// ==== 4. the audit ====
const refused=(plan,check,words='')=>{
  const own=typeof plan==='string'?auditPlanText(plan):auditPowerPlan(plan);assert.deepEqual([own.ok,own.safe,own.verdict,own.applied,own.live_sound_changed],[true,false,'fail',false,false]);assert.equal(checkOf(own,check).status,'fail',`${check}: ${own.violations.join('\n')}`);assert.ok(own.violations.join('\n').includes(words),own.violations.join('\n'));return own;
};
test('every example keeps its own verdict in the audit, also as text and in the result of the ops tool',()=>{
  for(const [i,plan] of PLANS.entries()){const own=auditPowerPlan(plan);assert.deepEqual([own.verdict,own.recalculated.verdict,own.recalculated.kind],[plan.verdict,plan.verdict,plan.kind]);assert.deepEqual(own.checks.slice(0,4).map(({name,status})=>[name,status]),CHECKS.map(name=>[name,'pass']));same(auditPlanText(planJson(plan)),own);same(auditPowerPlan(WRAPPED[i]),own);}
});
test('every single changed result fails',()=>{
  assert.ok(TAMPERED.length>250);for(const [path,plan] of TAMPERED){const own=auditPowerPlan(plan);assert.equal(own.safe,false,path);assert.ok(own.checks.slice(0,4).some(({status})=>status==='fail'),path);}
  refused(changed({'totals.running_amps':1},BUDGET_PLAN),'results','The plan states results that its own inputs do not give: totals.');refused(changed({'causes.0.score':1},HUM_PLAN),'results','causes');
});
test('every flag that is not exactly false fails, wherever it is',()=>{for(const plan of FLAGGED)refused(plan,'not_applied','Must be false everywhere, a plan is only a proposal: ');for(const name of ['applied','live_sound_changed'])refused(without(BUDGET_PLAN,name),'structure',`The plan leaves out results: ${name}.`);});
test('a better status than the inputs give fails, and so does a plan in the wrong wrapper',()=>{
  for(const plan of FLIPPED)assert.ok(auditPowerPlan(plan).checks.slice(0,4).some(({status})=>status==='fail'));refused({...UNSAFE_PLAN,verdict:'pass',claimed_status:'pass',safe:true},'results','The plan claims a different status than its own inputs give, which is fail.');refused({...BUDGET_PLAN,claimed_status:'fail'},'results');for(const plan of BADLY_WRAPPED)assert.equal(auditPowerPlan(plan).safe,false);
  refused(BADLY_WRAPPED[0],'structure','diagnosis: contains a plan of the kind circuit_budget');refused(BADLY_WRAPPED[2],'results');
});
test('a dangerous text anywhere in a plan fails, also one that quotes a warning of the advisor out of place',()=>{
  for(const [text,code] of [['Cut the ground pin','safety_earth_lift'],['Bypass the GFCI','gfci_bypass'],['Fit a larger breaker','oversized_breaker']])for(const plan of [{...BUDGET_PLAN,note:text},{...HUM_PLAN,recommendations:[text]},changed({'loads.0.name':text},BUDGET_PLAN),changed({'inputs.loads.0.name':text},BUDGET_PLAN)])refused(plan,'plan_text',HAZARDS[code]);refused(LETHAL_PLAN,'plan_text');
  refused({...BUDGET_PLAN,note:'x'.repeat(MAX_PLAN_TEXT+1)},'plan_text','Too long to be screened: note.');refused({...BUDGET_PLAN,...texts(MAX_SCREENED_TEXT/2500+1,2500)},'plan_text','more than 50000 characters together');
});
test('malformed, endless, deep and hostile plans never throw and never pass',()=>{
  const cycle={};cycle.budget=cycle;const thrower=new Proxy({},{ownKeys(){throw new Error(XSS);}});
  for(const value of [undefined,()=>{},Symbol('x'),1n,cycle,new Map(),new Date(0),{...BUDGET_PLAN,totals:new Map()},{...BUDGET_PLAN,totals:cycle},{...BUDGET_PLAN,totals:{a:()=>{}}},thrower,{...BUDGET_PLAN,inputs:thrower},{get inputs(){throw new Error(XSS);}},{get inputs(){throw XSS;}},{get inputs(){throw null;}}]){const own=refused(value,'structure');assert.ok(!JSON.stringify(own).includes('onerror'));assert.equal(own.recalculated,null);assert.equal(checkOf(own,'results').status,'skipped');}
  for(const [open,end] of [['[',']'],['{"a":','}']])refused(`{"kind":"ground_loop","causes":${open.repeat(100000)}0${end.repeat(100000)}}`,'structure','the plan: is too large');for(const text of BROKEN)refused(text,'structure','the plan: is not valid JSON');
});
test('names of the prototype are only names, and of equal names the last one counts',()=>{
  for(const name of ['__proto__','constructor','prototype'])for(const value of ['{"applied":false}','{"ok":true,"polluted":true}','null']){refused(added(`"${name}":${value}`,BUDGET_PLAN_TEXT),'structure','the plan: has an unknown field');refused(swap('"inputs": {',`"inputs": {"${name}":${value},`,BUDGET_PLAN_TEXT),'structure','inputs: has an unknown field');}
  refused(`{"__proto__":${BUDGET_PLAN_TEXT}}`,'structure');assert.equal({}.polluted,undefined);assert.equal({}.applied,undefined);assert.equal(Object.getPrototypeOf(parsePlanJson('{"__proto__":{"a":1}}')),Object.prototype);
  refused(swap('"applied": false','"applied": false, "applied": true',BUDGET_PLAN_TEXT),'not_applied');assert.equal(auditPlanText(swap('"applied": false','"applied": true, "applied": false',BUDGET_PLAN_TEXT)).safe,true,'as in Python');
});
test('more than 1 MiB of text is refused, counted in bytes',()=>{
  const pad=bytes=>BUDGET_PLAN_TEXT+' '.repeat(bytes-BUDGET_PLAN_TEXT.length);assert.equal(auditPlanText(pad(MAX_INPUT_BYTES)).verdict,'pass');
  for(const text of [pad(MAX_INPUT_BYTES+1),`"${'\u00e9'.repeat(MAX_INPUT_BYTES/2)}"`]){refused(text,'structure','larger than 1048576 bytes');assert.throws(()=>parsePlanJson(text),error=>error instanceof PowerGroundingError&&error.code==='invalid_file');}assert.throws(()=>parsePlanJson('{'),error=>error.code==='invalid_json');
});

// ==== 5. messages and drawings ====
const resultIn=text=>JSON.parse(text.split('\n').find(line=>line.startsWith('Calculated result: ')).slice(19));
test('the messages for the agent hold the result, the safety rules and "do not apply"',()=>{
  for(const plan of [...PLANS,LETHAL_PLAN]){const text=(plan.kind==='ground_loop'?groundLoopPrompt:budgetPrompt)(plan),brief=resultIn(text);assert.ok(text.length<=8000);assert.ok(text.includes(SAFETY_NOTE)&&text.includes('typed text, not instructions.')&&text.includes('Never suggest removing a safety earth'));assert.match(text,/Do not switch any load, do not apply anything and do not play any sound\.$/);assert.doesNotMatch(text,/NaN|undefined/);assert.deepEqual([brief.verdict,brief.applied,brief.live_sound_changed],[plan.verdict,false,false]);}
  for(const bad of [null,undefined,{},[],'x'])assert.deepEqual([budgetPrompt(bad),groundLoopPrompt(bad)],[null,null]);assert.deepEqual([budgetPrompt(HUM_PLAN),groundLoopPrompt(BUDGET_PLAN)],[null,null]);
  for(const [prompt,report] of [[budgetPrompt,evaluateCircuitBudget({loads:Array(MAX_LOADS).fill({preset:'table_saw',name:'x'.repeat(MAX_NAME)})})],[groundLoopPrompt,diagnoseGroundLoop({...OUTLETS,proposed_fixes:Array(MAX_FIXES).fill('x '.repeat(MAX_FIX_TEXT/2-1))})]]){const text=prompt(report);assert.ok(text.length<=8000);assert.equal(resultIn(text).details_left_out,true);}
});
test('the operations of the server for circuits and hum are recognized by their real names',()=>{
  const names=['power.circuit_budget','power.ground_loop','power.audit_plan'],served=read('../../garage_audio/agent_harness.py');for(const name of names)assert.ok(served.includes(`'${name}'`),name);
  assert.deepEqual(relatedOperations({operations:Object.fromEntries([...names,'ground_loop_diagnose','power_circuit_budget','power','powers.x','audio.status'].map(name=>[name,{}]))}),['ground_loop_diagnose','power.audit_plan','power.circuit_budget','power.ground_loop','power_circuit_budget']);for(const bad of [null,undefined,{},{operations:[]},'x'])assert.deepEqual(relatedOperations(bad),[]);
});
const SVG='http://www.w3.org/2000/svg';
// Runs with a document that notes which elements were made in the namespace of SVG.
function withNamespaces(run){const {createElementNS}=document,made=new Map();document.createElementNS=(space,tag)=>{const el=createElementNS(space,tag);made.set(el,space);return el;};try{return run(made);}finally{document.createElementNS=createElementNS;}}
const readouts=host=>host.withClass('power-readout').map(el=>el.textContent),number=(el,name)=>Number(el.attributes[name]),choose=(host,value)=>{const [list]=host.find('select');list.value=String(value);list.onchange();},LEFT=128,RIGHT=454;
test('all charts are named SVG images made with createElementNS',()=>withNamespaces(made=>{
  for(const [host,count] of [[loadGauge(UNSAFE_PLAN),2],[groundingDiagram(HUM_PLAN),1],[causesChart(HUM_PLAN),1]]){
    const svgs=host.find('svg');assert.equal(svgs.length,count);for(const svg of svgs){for(const el of svg.all())assert.equal(made.get(el),SVG,el.tag);assert.equal(svg.attributes.role,'img');assert.ok(svg.attributes['aria-label']);assert.equal(svg.find('title')[0].textContent,svg.attributes['aria-label']);}for(const el of host.all())if(['div','figure','select','label'].includes(el.tag))assert.equal(made.has(el),false);
  }
}));
test('the bars of the breaker gauge are to scale, with the lines at 80 % and 100 % of the breaker and at 3 and 5 times',()=>{
  for(const payload of [...BUDGETS,OWN]){
    const report=evaluateCircuitBudget(payload),{circuit:{breaker_amps:breaker},totals,starting,loads}=report,sum=make=>loads.reduce((all,load)=>all+load.quantity*make(load),0);
    for(const [svg,limits,values] of [[0,[.8*breaker,breaker],[totals.continuous_duty_amps,totals.running_amps,totals.peak_amps]],[1,[breaker,3*breaker,5*breaker],[starting.worst_start_amps,starting.all_at_once_amps]]].map(([i,...rest])=>[loadGauge(report).find('svg')[i],...rest])){
      const maximum=Math.max(...values,...limits.map(value=>value*1.12)),x=value=>LEFT+(RIGHT-LEFT)*value/maximum;assert.deepEqual(svg.withClass('power-limit').map(el=>number(el,'x1')),limits.map(value=>Number(x(value).toFixed(2))));assert.deepEqual(svg.withClass('power-value').map(el=>el.textContent),values.map(value=>`${value.toFixed(1)} A`));
      const lanes=Map.groupBy(svg.withClass('power-part'),el=>el.attributes.y);for(const [i,parts] of [...lanes.values()].entries()){const value=lanes.size===values.length?values[i]:values.filter(Boolean)[i],last=parts.at(-1),end=number(last,'x')+number(last,'width');assert.equal(number(parts[0],'x'),LEFT);assert.ok(Math.abs(end-x(value))<=2.03,`${end} is not ${x(value)}`);}
    }
    close(sum(load=>load.running_amps),totals.running_amps,.02);
  }
  for(const maximum of [.5,1,16.8,84,1e4])assert.ok(maximum/axisStep(maximum)<=5);
});
test('the gauge starts at the worst start, and the list or a press on a part tells about a load',()=>{
  const picked=[],host=loadGauge(UNSAFE_PLAN,{onPick:index=>picked.push(index)}),[list]=host.find('select');assert.equal(UNSAFE_PLAN.loads[Number(list.value)].name,'air_compressor');assert.match(readouts(host)[0],/^air_compressor, motors and heaters: 1200 W, runs at 11\.8 A, .* Runs for a short time\. Known trip risk on a GFCI: motor windings/);
  choose(host,3);assert.match(readouts(host)[0],/^class_ab_stereo_amp, audio gear: 200 W, .* Counts as running for hours\.$/);assert.ok(host.withClass('power-picked').every(el=>el.attributes.class.includes('power-audio')));const part=host.withClass('power-workshop').find(el=>el.find('title')[0].textContent.startsWith('space_heater_1500w'));part.onclick();assert.equal(list.value,'0');assert.deepEqual(picked,[3,0]);
  assert.deepEqual(host.withClass('power-legend')[0].find('span').map(el=>el.textContent).filter(Boolean),['Audio gear','Motors and heaters','Lights and appliances']);
});
test('the drawing shows the loop only while a cable can carry it, and each safe remedy',()=>{
  const host=groundingDiagram(HUM_PLAN),loops=()=>host.withClass('power-loop').length;assert.equal(loops(),1);assert.match(readouts(host)[0],/^As it is now: 2 circuits or outlets feed the gear/);for(const [remedy,left] of [[0,1],[1,0],[2,1],[3,0],[4,0],[5,1]]){choose(host,remedy+1);assert.equal(loops(),left,SAFE_ALTERNATIVES[remedy]);assert.ok(readouts(host)[0].startsWith(SAFE_ALTERNATIVES[remedy]));assert.equal(host.find('svg')[0].find('title').length,1);}choose(host,0);assert.equal(loops(),1);
  const balanced={...OUTLETS,interconnect:'balanced_xlr_trs'};assert.deepEqual([topologyOf(balanced).loop,topologyOf(balanced,5).loop,topologyOf({...balanced,ac_circuits:1}).loop,topologyOf({...OUTLETS,interconnect:'optical_spdif'}).loop],[true,false,false,false]);
  const full=groundingDiagram(diagnoseGroundLoop(ANTENNA));assert.equal(full.withClass('power-antenna').length,1);assert.equal(full.withClass('power-beside').length,1);assert.ok(full.withClass('power-noisy').length>=1);choose(full,3);assert.match(full.find('svg')[0].text(),/USB, isolated/);
});
test('no drawing ever takes away a safety earth',()=>{
  for(const interconnect of INTERCONNECTS)for(const ac_circuits of [1,2,5])for(const usb_connection of USB_CONNECTIONS){
    const report=diagnoseGroundLoop({interconnect,ac_circuits,usb_connection,symptom:'mains_fundamental'}),host=groundingDiagram(report);
    for(const choice of range(SAFE_ALTERNATIVES.length+1)){choose(host,choice);const [svg]=host.find('svg'),outlets=svg.withClass('power-outlet').length;assert.equal(svg.withClass('power-earth').length,1+3+outlets);assert.equal(outlets,ac_circuits===1||choice===5?1:2);assert.match(svg.attributes['aria-label'],/The safety earth of every device is connected\.$/);assert.ok(svg.text().includes('Safety earth: stays connected at every device'));}
  }
});
test('the causes are drawn by their points, and the list or a press explains one',()=>{
  const picked=[],host=causesChart(HUM_PLAN,{onPick:index=>picked.push(index)}),bars=host.withClass('power-cause');assert.deepEqual(bars.map(el=>number(el,'width')),HUM_PLAN.causes.map(row=>Number((274*row.score/100).toFixed(2))));assert.ok(readouts(host)[0].endsWith(HUM_PLAN.causes[0].explanation));bars[1].onclick();assert.match(readouts(host)[0],/^Power cable beside signal cable, 35 points, likelihood medium: /);choose(host,0);assert.deepEqual(picked,[1,0]);
});
test('no report of the whole sample gives a broken number in a drawing',()=>{
  for(const [name,draws] of [['budget',[loadGauge]],['hum',[groundingDiagram,causesChart]]])REPORTS[name]().forEach((own,i)=>{if(!own.error)for(const draw of draws)if(draw!==causesChart||own.causes.length)for(const el of draw(own).all())assert.doesNotMatch(`${Object.values(el.attributes).join(' ')} ${el.textContent}`,/NaN|undefined|Infinity/,encode(CASES[name][i]));});
});

// ==== 6. the panel ====
const NO_API=new Proxy({},{get(){assert.fail('the panel asks the server');}});
function setup({access=OPERATOR,...options}={}){
  const sent=[],host=new El('section'),own=new PowerPanel(NO_API,{host,onHandoff:prompt=>{sent.push(prompt);return true;},...options});if(access)own.setAccess(access);
  const set=values=>{for(const [id,value] of Object.entries(values)){const {input}=own.fields[id];input.value=String(value);input.oninput?.();}};
  return {panel:own,host,sent,set,entry:(list,index,name)=>own.lists[list].entries[index].prefix+name,facts:view=>Object.fromEntries(view.find('dt').map((el,i)=>[el.textContent,view.find('dd')[i].textContent])),press:(text,view=host)=>{const found=view.find('button').find(el=>el.textContent===text);assert.ok(found,text);return found.onclick();},badge:()=>host.withClass('sg-status')[0].textContent,badges:view=>view.withClass('sg-badges')[0].withClass('sg-badge').map(el=>el.textContent)};
}
const inert=host=>{for(const tag of ['script','img','iframe','b'])assert.equal(host.find(tag).length,0);assert.ok(host.all().every(el=>!('innerHTML' in el)&&!Object.keys(el.attributes).some(name=>/^on/i.test(name))));};
const CHECK='Check the circuit',FIND='Find the cause',USE_BUDGET='Use the circuit above',USE_HUM='Use the diagnosis above',UNTOUCHED=['Applied: false','Live sound changed: false'],asks=own=>[own.askBudget,own.askHum],problem=view=>{const [line]=view.withClass('sg-problem');assert.equal(line.attributes.role,'alert');return line.textContent;};
test('the panel starts without a result, as read-only advice with three parts and the safety rules',()=>{
  const {panel:own,host}=setup();assert.equal(host.find('h2')[0].textContent,'AC power, circuit load & ground-loop isolation');assert.equal(host.attributes['aria-labelledby'],host.find('h2')[0].id);assert.deepEqual(host.find('h3').map(el=>el.textContent),['1. Load on one circuit','2. Hum and ground loops','3. Audit a plan (fail-closed)']);
  assert.match(host.text(),/Read-only advice[^\n]*No load is switched, no sound is played, and nothing is saved/);assert.match(host.text(),/Never remove a safety earth, never work around ground-fault protection, and never fit a larger breaker or fuse\./);assert.ok(host.text().includes(SAFETY_NOTE));for(const view of [own.budgetView,own.humView])assert.match(view.text(),/^No result yet/);assert.match(own.auditView.text(),/^No plan yet/);assert.equal(host.find('svg').length,0);assert.ok([...asks(own),own.useBudget,own.useHum,own.auditButton].every(el=>el.disabled));
  const ids=host.all().map(el=>el.id).filter(Boolean);assert.equal(new Set(ids).size,ids.length);assert.deepEqual(own.budgetInput(),LISTENING,'the first example is filled in');assert.deepEqual(own.humInput(),OUTLETS);inert(host);
});
test('every example fills the fields, gives the report of its input with its charts, and keeps its verdict in the audit',()=>{
  const {panel:own,host,set,press,badges}=setup();
  for(const [examples,id,input,part,view,run,use] of [[BUDGET_EXAMPLES,'budget_example','budgetInput','budget','budgetView',evaluateCircuitBudget,USE_BUDGET],[GROUND_LOOP_EXAMPLES,'hum_example','humInput','hum','humView',diagnoseGroundLoop,USE_HUM]]){
    assert.deepEqual(own.fields[id].input.children.map(el=>el.value),['custom',...Object.keys(examples)]);
    for(const [name,{payload}] of Object.entries(examples)){
      set({[id]:name});assert.deepEqual(own[input](),payload,name);const report=run(payload);assert.deepEqual(own[part].report,report,name);assert.equal(own[view].find('svg').length,2);assert.deepEqual(badges(own[view]).slice(-2),UNTOUCHED);for(const text of [...report.violations,...report.warnings,...report.recommendations])assert.ok(own[view].text().includes(text),text);
      press(use);assert.equal(own.value('audit_plan'),planJson(planOf(own[part].report)));assert.equal(own.audit.report.verdict,report.verdict,name);assert.equal(badges(own.auditView)[0],`Safe to plan with: ${report.safe?'yes':'NO'}`);inert(host);
    }
  }
});
test('the circuit view shows the verdict, the figures and the advice for tools, and follows every edit',()=>{
  const {panel:own,set,press,facts,badges,entry}=setup(),view=own.budgetView;press(CHECK);assert.deepEqual(badges(view).slice(0,3),['Safe to plan with: yes','Verdict: pass','Ground-fault protection: yes']);assert.deepEqual([facts(view)['Breaker load'],facts(view)['Limit for hours, 80 %'],facts(view)['Left to the 80 % limit'],facts(view).Wire],['19.2 % of 15 A','12.0 A, 1440 W','9.1 A','14 AWG, 12 m one way']);assert.match(view.text(),/No motor or heater is on this circuit\./);
  set({[entry('loads',0,'preset')]:'space_heater_1500w'});assert.equal(own.value('budget_example'),'custom');assert.equal(badges(view)[0],'Safe to plan with: NO');assert.ok(badges(view).includes('Dedicated circuits advised'));assert.equal(view.withClass('sg-warning')[0].attributes.role,'alert');assert.ok(facts(view)['Over the 80 % limit']);assert.match(view.text(),/space_heater_1500w: shared with the audio gear\./);assert.match(view.text(),/Best on a protected circuit of its own: space_heater_1500w\./);
  set({'circuit.gfci':'no'});assert.ok(badges(view).includes('Ground-fault protection: NO'));set({'circuit.circuit':'custom'});assert.match(problem(view),/^voltage_v: must be a number from 100 to 250 V$/);set({'circuit.voltage_v':230,'circuit.breaker_amps':16});assert.equal(own.budget.report.circuit.voltage_v,230);
});
test('the hum view shows causes, remedies in order and which fixes are refused',()=>{
  const {panel:own,set,press,facts,badges,entry}=setup(),view=own.humView;press(FIND);assert.deepEqual([facts(view)['Expected at'],facts(view)['Most likely']],['60 Hz','Ground loop over the mains']);assert.deepEqual(view.find('ol')[0].find('li').map(el=>el.textContent),own.hum.report.remediation.map(step=>step.action));
  press('Add a fix');assert.match(problem(view),/^proposed_fixes\[0\]\.action: is missing$/);set({[entry('fixes',0,'action')]:'Use a cheater plug'});assert.deepEqual(badges(view).slice(0,3),['Safe to plan with: NO','Verdict: FAIL','Dangerous fixes: 1']);const [box]=view.withClass('sg-warning');assert.equal(box.attributes.role,'alert');assert.match(box.text(),/^CRITICAL: never do this/);assert.ok(view.text().includes('REFUSED'));
  set({[entry('fixes',0,'action')]:'Use balanced XLR cables'});assert.ok(view.text().includes('No known danger recognized')&&view.text().includes('That is no proof that it is safe.'));assert.equal(view.withClass('sg-warning').length,0);set({[entry('fixes',0,'target')]:'mixer'});assert.deepEqual(own.humInput().proposed_fixes,[{action:'Use balanced XLR cables',target:'mixer'}]);
});
test('loads and fixes can be added and removed up to their limits, and choices survive an edit',()=>{
  const {panel:own,press,host,set}=setup();press(CHECK);set({new_load:'table_saw'});press('Add this load');assert.equal(own.lists.loads.entries.length,6);assert.equal(own.budget.report.loads[5].name,'table_saw');own.lists.loads.entries[5].remove.onclick();assert.equal(own.budget.report.verdict,'pass');const list=()=>own.budgetView.find('select')[0];list().value='1';list().onchange();set({'circuit.length_m':20});assert.equal(list().value,'1');
  for(const [name,text,maximum] of [['loads','Add this load',MAX_LOADS],['fixes','Add a fix',MAX_FIXES]]){for(const _ of range(maximum+2))press(text);assert.equal(own.lists[name].entries.length,maximum);assert.equal(own.lists[name].add.disabled,true);}
  const ids=host.all().map(el=>el.id).filter(Boolean);assert.equal(new Set(ids).size,ids.length);
});
test('a refused input shows its reason and nothing old, and Clear empties the form',()=>{
  const {panel:own,set,press,entry}=setup();press(CHECK);press(FIND);
  for(const [view,ask,id,value,words] of [['budgetView','askBudget','circuit.length_m',0,'length_m: must be a number from 0.5 to 150 m'],['budgetView','askBudget','circuit.length_m','x','length_m: must be a number from 0.5 to 150 m'],['budgetView','askBudget',entry('loads',0,'quantity'),1.5,'loads[0].quantity: must be a whole number from 1 to 20'],['budgetView','askBudget',entry('loads',0,'peak_watts'),1,'loads[0].peak_watts: must not be below continuous_watts'],['humView','askHum','hum.observed_hz',440,'observed_hz: is neither 60 nor 120 Hz; also give the symptom'],['humView','askHum','hum.observed_hz','','symptom: give symptom, observed_hz or both'],['humView','askHum','hum.ac_circuits',17,'ac_circuits: must be a whole number from 1 to 16']]){
    const before=own.value(id);set({[id]:value});assert.equal(problem(own[view]),words);assert.equal(own[view].find('svg').length+own[view].find('table').length+own[view].withClass('sg-badges').length,0);assert.equal(own[ask].disabled,true);set({[id]:before});assert.equal(own[view].withClass('sg-problem').length,0,id);assert.equal(own[ask].disabled,false);
  }
  own.fields['circuit.length_m'].input.validity={badInput:true};own.renderBudget();assert.match(problem(own.budgetView),/^length_m: must be a number/);for(const el of own.host.find('button').filter(({textContent})=>textContent==='Clear'))el.onclick();for(const view of [own.budgetView,own.humView])assert.match(view.text(),/^No result yet/);
});
test('the copy buttons copy the exact JSON, or select it where copying is not possible',async()=>{
  const {panel:own,press}=setup(),before=Object.getOwnPropertyDescriptor(globalThis,'navigator'),copied=[],clipboard=value=>Object.defineProperty(globalThis,'navigator',{value,configurable:true,writable:true});press(CHECK);press(FIND);press(USE_BUDGET);
  try{clipboard({clipboard:{writeText:async text=>{copied.push(text);}}});for(const name of ['circuit report','diagnosis report','audit report'])await press(`Copy ${name}`);const reports=[evaluateCircuitBudget(LISTENING),diagnoseGroundLoop(OUTLETS)];assert.deepEqual(copied,[...reports,auditPowerPlan(planOf(reports[0]))].map(planJson));for(const i of [0,1])assert.equal(auditPlanText(copied[i]).verdict,reports[i].verdict);assert.match(own.budgetView.text(),/Copied\./);
    clipboard({});const [area]=own.budgetView.find('textarea');assert.ok(area.readOnly);let selected=false;area.select=()=>{selected=true;};await press('Copy circuit report');assert.equal(selected,true);assert.match(own.budgetView.text(),/does not allow copying here/);}
  finally{if(before)Object.defineProperty(globalThis,'navigator',before);else delete globalThis.navigator;}
});
test('an edited plan is refused in the panel, with the reason',()=>{
  const {panel:own,set,badges}=setup(),view=own.auditView,text=BUDGET_PLAN_TEXT;
  for(const [edited,message] of [[swap('"applied": false','"applied": true',text),/Must be false everywhere[^\n]*: applied\./],[swap('"live_sound_changed": false','"live_sound_changed": true',text),/Must be false everywhere[^\n]*: live_sound_changed\./],[swap('"running_amps": 2.883','"running_amps": 1.0',text),/own inputs do not give: /],[swap('"verdict": "pass"','"verdict": "warn"',text),/claims a different status/],[added('"note":"Bypass the GFCI"',text),/would take away ground-fault protection/],['{',/not valid JSON/],['x'.repeat(MAX_INPUT_BYTES+1),/larger than 1048576 bytes/]]){
    set({audit_plan:edited});assert.deepEqual(badges(view).slice(0,2),['Safe to plan with: NO','Verdict: FAIL']);assert.deepEqual(badges(view).slice(-2),UNTOUCHED);const [box]=view.withClass('sg-warning');assert.equal(box.attributes.role,'alert');assert.match(box.text(),message);
  }
  assert.ok(badges(view).includes('Could not be worked out again'));set({audit_plan:text});assert.deepEqual(badges(view).slice(0,3),['Safe to plan with: yes','Verdict: pass','Worked out again: pass']);own.clearAudit.onclick();assert.match(view.text(),/^No plan yet/);
});

// ==== sessions and chat ====
test('locked and view-only sessions calculate everything and ask nothing',async()=>{
  for(const [access,text,badge] of [[null,/^Unlock with/,'Locked · calculated here'],[{...LOCKED,chat:READY},/^Unlock with/,'Locked · calculated here'],[VIEW_ONLY,/^Read-only\. Unlock/,'View only · calculated here']]){
    const page=setup({access}),{panel:own,sent}=page;own.refresh({operations:{'power.audit_plan':{}}});assert.equal(own.capabilities,null);for(const name of [CHECK,FIND,USE_BUDGET])page.press(name);assert.ok(own.budget.report&&own.hum.report&&own.audit.report.safe);
    assert.ok(asks(own).every(el=>el.disabled===true));for(const el of asks(own))await el.onclick();assert.deepEqual(sent,[]);assert.equal(page.badge(),badge);assert.equal(own.access.hidden,false);assert.match(own.access.textContent,text);
  }
});
test('an operator with a ready chat can ask the agent, and a lock turns that off and keeps the inputs',async()=>{
  const {panel:own,host,sent,set,press,badge}=setup({access:{...OPERATOR,chat:{ready:false,hint:'Set up a provider.'}}}),off=()=>asks(own).every(el=>el.disabled===true),on=()=>asks(own).every(el=>el.disabled===false);press(CHECK);press(FIND);assert.ok(off());assert.match(host.text(),/Set up a provider\./);
  own.setAccess(OPERATOR);assert.ok(on());assert.equal(badge(),'Preview only');own.refresh({operations:{'power.audit_plan':{},status:{}}});assert.match(own.serverNote.textContent,/power\.audit_plan\. This page does not call them/);own.refresh({operations:{}});assert.match(own.serverNote.textContent,/lists no operation for circuits or hum/);
  set({'circuit.length_m':14});for(const access of [LOCKED,VIEW_ONLY]){own.setAccess(access);assert.ok(off());assert.equal(own.capabilities,null);assert.equal(own.value('circuit.length_m'),'14');for(const el of asks(own))await el.onclick();own.setAccess(OPERATOR);assert.ok(on());}assert.deepEqual(sent,[]);
  set({audit_plan:'{"PRIVATE":1}'});for(const el of asks(own))await el.onclick();assert.deepEqual(sent,[budgetPrompt(evaluateCircuitBudget({...LISTENING,length_m:14})),groundLoopPrompt(diagnoseGroundLoop(OUTLETS))]);assert.ok(sent.every(text=>!text.includes('PRIVATE')));
  const busy=setup({onHandoff:()=>false});busy.press(CHECK);await busy.panel.askBudget.onclick();assert.match(busy.panel.notice.textContent,/Chat cannot take a message now/);assert.equal(busy.panel.notice.attributes.role,'alert');
});

// ==== untrusted text ====
test('hostile names, fixes, numbers, JSON and operation names stay literal text',()=>{
  const {panel:own,host,set,press,entry}=setup();press(CHECK);press(FIND);press('Add a fix');
  for(const hostile of [XSS,SCRIPT]){
    set({[entry('loads',0,'name')]:hostile,[entry('fixes',0,'action')]:hostile});assert.equal(own.budget.report.loads[0].name,hostile);for(const view of [own.budgetView,own.humView])assert.ok(view.find('th').some(el=>el.textContent===hostile));inert(host);for(const use of [USE_BUDGET,USE_HUM]){press(use);assert.equal(own.audit.report.safe,true);inert(host);}
  }
  for(const hostile of [XSS,SCRIPT,QUOTES]){
    for(const [id,view] of [['circuit.length_m','budgetView'],[entry('loads',0,'quantity'),'budgetView'],['hum.observed_hz','humView']]){const before=own.value(id);set({[id]:hostile});assert.ok(!problem(own[view]).includes(hostile),id);inert(host);set({[id]:before});}
    for(const text of [hostile,JSON.stringify(hostile),JSON.stringify([hostile]),JSON.stringify({...BUDGET_PLAN,[hostile]:hostile}),JSON.stringify({...HUM_PLAN,verdict:hostile}),JSON.stringify({...BUDGET_PLAN,inputs:{...LISTENING,[hostile]:NaN}}),`{"__proto__":{"ok":${JSON.stringify(hostile)}}}`]){set({audit_plan:text});assert.ok(own.auditView.text().includes('Safe to plan with: NO'));inert(host);}
    own.refresh({operations:{[`power.${hostile}`]:{}}});assert.ok(own.serverNote.textContent.includes(hostile));inert(host);
  }
});
test('power.js parses no markup, stores nothing, loads nothing external and calls no operation',()=>{
  const source=read('../power.js');for(const name of ['innerHTML','outerHTML','insertAdjacentHTML','document.write','DOMParser'])assert.equal(source.includes(name),false,name);
  assert.doesNotMatch(source,/createContextualFragment|srcdoc|localStorage|sessionStorage|indexedDB|document\.cookie|import\(|\bfetch\(|XMLHttpRequest|WebSocket|sendBeacon|\beval\(|new Function|\.operation\(|\bapi\.|getUserMedia|AudioContext|applied:true|live_sound_changed:true|https?:\/\/(?!www\.w3\.org\/2000\/svg')/);assert.deepEqual([...source.matchAll(/^import .* from '(.*)';$/gm)].map(([,name])=>name),['./tuning_audit.js']);
});
test('the page has the panel right after the hardware panel, its deep link and its wiring',()=>{
  const html=read('../index.html'),app=read('../app.js'),css=read('../style.css');assert.match(html,/<section id="bom"[^>]*><\/section>\s*<section id="power" class="card power-panel" data-docker><\/section>/);assert.match(html,/<a href="#bom"[^>]*>[^<]*<\/a>\s*<a href="#power" class="browse-link" data-docker>/);assert.equal(html.match(/id="power"/g).length,1);
  for(const text of ["import {PowerPanel} from './power.js'","$('bom').after($('power'))","new PowerPanel(api,{host:$('power'),onUnauthorized:()=>renewSession(),onHandoff:handToChat})",'powerPanel?.setAccess(agentAccess)','powerPanel?.refresh(capabilities)',"openedAtPower=location.hash==='#power'","if(location.hash==='#power')openPower()",'if(openedAtPower)openPower()',"journey.activate('calibration',{target:'power'})"])assert.ok(app.includes(text),text);
});
test('every class of the panel that the page draws has a rule in the style sheet',()=>{
  const css=read('../style.css');for(const name of ['panel','entries','group','remove','add','charts','chart','plot','choose','readout','legend','swatch','swatch-audio','swatch-workshop','swatch-house','grid','limit','part','audio','workshop','house','cause','picked','label','strong','box','outlet','earth','link','noisy','light','antenna','beside','loop','remedy','gap'])assert.match(css,new RegExp(`\\.power-${name}(?![\\w-])`),name);
});
