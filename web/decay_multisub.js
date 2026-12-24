// RT60 room decay with a treatment plan, and a multi-subwoofer alignment workbench. Everything is calculated on this page
// with the rules of garage_audio/room_decay.py and garage_audio/multisub_optimizer.py; a server that offers the same
// operations can calculate it too. Nothing here plays sound or applies a filter, and no gain above 0 dB is ever suggested.
// Server messages and results are untrusted, so every text goes into the page as textContent, never as markup.
import {signed,frequencyText,logPosition} from './acoustic.js';
import {operationArguments,maskSecrets} from './tuning_audit.js';
import {SPEED_OF_SOUND_M_S,METERS_PER_FOOT,feetToMeters,metersToFeet,computeRoomModes} from './room_crossover.js';
const NS='http://www.w3.org/2000/svg';
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const record=value=>!!value&&typeof value==='object'&&!Array.isArray(value);
const list=value=>Array.isArray(value)?value:[];
const words=value=>typeof value==='string'?value.trim():'';
const texts=value=>list(value).map(words).filter(Boolean);
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el;};
const svgNode=(tag,attrs={},text)=>{const el=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));if(text!==undefined)el.textContent=text;return el;};
const button=(text,onclick,className='')=>{const el=node('button',className,text);el.type='button';el.onclick=onclick;return el;};

// ---- numbers ----
// Rounds as Python does: an exact tie goes to the even digit. A tie at d decimals is an odd multiple of 2**-(d+1).
function tidy(value,digits=3){
  const size=Math.abs(value);let text=size.toFixed(digits);
  if(size*2**(digits+1)%2===1&&Number(text.at(-1))%2)text=(size*(1-2**-50)).toFixed(digits);
  return Number(text)*(value<0?-1:1)+0;
}
const tidyOr=(value,digits)=>value===null?null:tidy(value,digits);
const fixed=(value,digits)=>tidy(value,digits).toFixed(digits);
const short=value=>String(Number(value.toPrecision(6)));
// With a compensated sum, like statistics.fmean, so that a tie rounds the same way.
function mean(values){
  let sum=0,lost=0;for(const value of values){const next=sum+value;lost+=Math.abs(sum)>=Math.abs(value)?sum-next+value:value-next+sum;sum=next;}
  return (sum+lost)/values.length;
}
const deviation=values=>{const middle=mean(values);return Math.sqrt(mean(values.map(value=>(value-middle)**2)));};
const clamp=(value,low,high)=>Math.min(Math.max(value,low),high);
const inside=(value,[low,high])=>finite(value)&&value>=low&&value<=high;
const both=meters=>`${fixed(meters,2)} m (${fixed(metersToFeet(meters),1)} ft)`;
const plain=name=>String(name).replaceAll('_',' ');
const capital=text=>text.charAt(0).toUpperCase()+text.slice(1);
function within(value,name,limits,unit=''){
  if(!inside(value,limits))throw new RangeError(`${name} must be a number from ${limits[0]} to ${limits[1]}${unit}.`);
  return value;
}
const distance=(value,name,[low,high])=>within(value,name,[low,high],` m (${short(tidy(metersToFeet(low),2))} to ${short(tidy(metersToFeet(high),1))} ft)`);
const DIMENSIONS=['length','width','height'];

// ==== room decay ====
export const OCTAVE_BANDS_HZ=[63,125,250,500,1000,2000,4000,8000];
const LOW=[63,125,250],MID=[500,1000],HIGH=[2000,4000,8000];
export const SABINE=24*Math.log(10)/SPEED_OF_SOUND_M_S; // 0.161 s/m
export const DECAY_LIMITS={room_m:[1,50],rt60_s:[.02,30],uniform_absorption:[.001,.99]};
export const BASS_RATIO_MAX=1.35,TREBLE_RATIO_MIN=.7,MAX_RECOMMENDED_EQ_GAIN_DB=0,DEEPEST_SUGGESTED_CUT_DB=-6;
export const DECAY_SAFETY_RULE='Never boost to make up for decay, overhang, echo or a null: treat the room or move something. EQ gain stays at or below 0 dB; only a narrow ringing bass peak may be cut.';
// Broadband RT60 limits in seconds, lowest C50 and C80 in dB, and the surface assumed for an estimate.
export const ROOM_TYPES={
  garage:{rt60_s:[.3,.7],c50_min_db:2,c80_min_db:5,surface:'drywall'},
  living_room:{rt60_s:[.3,.6],c50_min_db:3,c80_min_db:6,surface:'furnished'},
  studio_control:{rt60_s:[.2,.35],c50_min_db:7,c80_min_db:12,surface:'treated'},
  home_theater:{rt60_s:[.2,.4],c50_min_db:6,c80_min_db:10,surface:'furnished'},
  workshop:{rt60_s:[.4,.9],c50_min_db:0,c80_min_db:3,surface:'drywall'}};
// What the page calls a target, and the room type of room_decay.py whose limits it has.
export const TARGET_ENVELOPES={garage:'garage',music:'living_room',voice:'home_theater'};
const TARGET_LABELS={garage:'Garage',music:'Music listening',voice:'Voice & film dialogue'};
const BAND_LIMITS={63:[1,1.5],125:[1,1.3],250:[1,1.1],500:[1,1],1000:[1,1],2000:[.9,1],4000:[.8,1],8000:[.65,1]};
// Absorption per octave band of (floor, walls, ceiling). Rounded textbook values.
const CONCRETE=[.01,.01,.01,.02,.02,.02,.03,.03],DRYWALL=[.2,.25,.1,.06,.05,.07,.09,.09],CARPET=[.02,.05,.15,.3,.45,.55,.6,.6],FURNISHED_WALL=[.22,.28,.22,.22,.25,.28,.3,.3],TREATED=[.25,.4,.45,.5,.5,.5,.5,.5];
export const SURFACES={concrete:[CONCRETE,CONCRETE,CONCRETE],drywall:[CONCRETE,DRYWALL,DRYWALL],furnished:[CARPET,FURNISHED_WALL,DRYWALL],treated:[CARPET,TREATED,TREATED]};
export const SURFACE_PRESETS={concrete_garage:'concrete',drywall_living:'drywall',furnished_living:'furnished',treated_studio:'treated'};
const SURFACE_LABELS={concrete_garage:'Bare concrete garage',drywall_living:'Drywall, hard floor',furnished_living:'Furnished, carpet and drywall',treated_studio:'Treated studio'};
const AIR_PER_M=[0,.0001,.0003,.0006,.001,.0019,.0058,.0203],REFLECTIVE=.2;
const SLAP_MS=25,FLUTTER_MS=[4,70];
const TRAP=[.35,.75,1,1,1,1,1,1],FACED_TRAP=[.4,.8,.9,.5,.25,.15,.1,.1],PANEL=[.15,.45,.9,1,1,1,1,1],DIFFUSER=[.1,.15,.2,.2,.15,.15,.15,.15];
const SEVERITIES={high:0,medium:1,low:2};
const known=(table,name)=>typeof name==='string'&&Object.hasOwn(table,name);
function roomTypeOf(name){
  const type=known(TARGET_ENVELOPES,name)?TARGET_ENVELOPES[name]:name;
  if(!known(ROOM_TYPES,type))throw new RangeError(`The target must be one of: ${[...new Set([...Object.keys(TARGET_ENVELOPES),...Object.keys(ROOM_TYPES)])].join(', ')}.`);
  return type;
}
// {name, parts: absorption of floor, walls and ceiling}. surface: a preset of this page or of the server, or one coefficient.
function surfaceOf(surface,roomType){
  const chosen=surface??ROOM_TYPES[roomType].surface;
  if(typeof chosen==='number'){within(chosen,'The absorption',DECAY_LIMITS.uniform_absorption);const same=OCTAVE_BANDS_HZ.map(()=>chosen);return {name:'uniform',parts:[same,same,same]};}
  const name=known(SURFACE_PRESETS,chosen)?SURFACE_PRESETS[chosen]:chosen;
  if(!known(SURFACES,name))throw new RangeError(`The surface must be one of: ${[...Object.keys(SURFACE_PRESETS),...Object.keys(SURFACES)].join(', ')}.`);
  return {name,parts:SURFACES[name]};
}
const checkedRoom=room=>room.map((value,i)=>distance(value,`The room ${DIMENSIONS[i]}`,DECAY_LIMITS.room_m));
const roomFacts=([length,width,height])=>({volume:length*width*height,area:2*(length*width+length*height+width*height)});
// RT60 = 0.161 V / (S alpha + 4 m V)
export const sabineRt60=(volume,area,absorption,air=0)=>SABINE*volume/(area*absorption+air);
// RT60 = 0.161 V / (-S ln(1 - alpha) + 4 m V)
export const eyringRt60=(volume,area,absorption,air=0)=>SABINE*volume/(-area*Math.log1p(-absorption)+air);
// C50, C80 and D50 of a perfectly even decay. null when so little sound is late that the ratio has no meaning.
export function theoreticalClarity(rt60S){
  within(rt60S,'RT60',DECAY_LIMITS.rt60_s,' s');
  const clarity=split=>split/rt60S<40?tidy(10*Math.log10(Math.expm1(6*Math.log(10)*split/rt60S))):null;
  return {c50_db:clarity(.05),c80_db:clarity(.08),d50_pct:tidy(100*(1-10**(-6*.05/rt60S)))};
}
export function targetEnvelope(target='garage'){
  const room_type=roomTypeOf(target),{rt60_s:[low,high],c50_min_db,c80_min_db}=ROOM_TYPES[room_type];
  return {room_type,rt60_min_s:low,rt60_max_s:high,c50_min_db,c80_min_db,d50_min_pct:tidy(100/(1+10**(-c50_min_db/10)),1),
    bands:OCTAVE_BANDS_HZ.map(center_hz=>({center_hz,rt60_min_s:tidy(low*BAND_LIMITS[center_hz][0]),rt60_max_s:tidy(high*BAND_LIMITS[center_hz][1])}))};
}
function judge(rt60,low,high){
  const value=tidy(rt60);
  return value>high?['too_live',high/value]:value<low?['too_dead',value/low]:['within_target',1];
}
function evaluate(broadband,bands,roomType){
  const target=targetEnvelope(roomType);
  const judged=bands.map(({center_hz,rt60_s})=>{const limit=target.bands.find(item=>item.center_hz===center_hz),[status,credit]=judge(rt60_s,limit.rt60_min_s,limit.rt60_max_s);return {...limit,rt60_s,status,credit:tidy(credit)};});
  const [broadband_status]=judge(broadband.rt60_s,target.rt60_min_s,target.rt60_max_s);
  const clarity_met=Object.fromEntries([['c50_db','c50_min_db'],['c80_db','c80_min_db'],['d50_pct','d50_min_pct']].map(([name,limit])=>[name,broadband[name]===null?null:broadband[name]>=target[limit]]));
  return {...target,bands:judged,broadband_status,clarity_met,compliance_score:tidy(100*mean(judged.map(item=>item.credit)),1),
    compliant:broadband_status==='within_target'&&!Object.values(clarity_met).includes(false)&&judged.every(item=>item.status==='within_target')};
}
function summarize(bands){
  const [low,mid,high]=[LOW,MID,HIGH].map(group=>{const found=bands.filter(band=>group.includes(band.center_hz)).map(band=>band.rt60_s);return found.length?mean(found):null;});
  return {low_rt60_s:tidyOr(low,4),mid_rt60_s:tidyOr(mid,4),high_rt60_s:tidyOr(high,4),bass_ratio:low&&mid?tidy(low/mid):null,treble_ratio:high&&mid?tidy(high/mid):null};
}
const decayValues=rt60=>{const rt60_s=tidy(rt60,4);return {rt60_s,...theoreticalClarity(rt60_s),clarity_source:'estimated_from_rt60'};};
function decayProfile(entries,roomType,{source,metric,room=null,notes=[]}){
  const bands=entries.map(([center_hz,rt60])=>({center_hz,...decayValues(rt60),rt60_metric:metric})),summary=summarize(bands);
  const broadband={...decayValues(summary.mid_rt60_s??tidy(mean(bands.map(band=>band.rt60_s)),4)),rt60_metric:'mid_band_mean'};
  return {source,room_type:roomType,broadband,bands,summary,target:evaluate(broadband,bands,roomType),echoes:null,room,
    notes:['Clarity was not measured. It is calculated from the RT60 for a perfectly even decay.',...notes],safety_rule:DECAY_SAFETY_RULE};
}
// The decay profile of given values {125: 0.6, ...}. A band that is null or undefined is left out.
export function analyzeBandRt60(bands,{target='garage'}={}){
  const roomType=roomTypeOf(target),entries=[];
  for(const [key,value] of Object.entries(record(bands)?bands:{})){
    if(value===null||value===undefined)continue;
    if(!OCTAVE_BANDS_HZ.includes(Number(key)))throw new RangeError(`The octave bands are ${OCTAVE_BANDS_HZ.join(', ')} Hz.`);
    entries.push([Number(key),within(value,`The RT60 at ${key} Hz`,DECAY_LIMITS.rt60_s,' s')]);
  }
  if(!entries.length)throw new RangeError('Enter the RT60 of at least one octave band.');
  return decayProfile(entries.sort((a,b)=>a[0]-b[0]),roomType,{source:'octave_band_map',metric:'given'});
}
// The estimate from the dimensions and surfaces, with the Sabine and Eyring RT60 of every band. Eyring is used as the RT60.
export function estimateRoomDecay(lengthM,widthM,heightM,{surface=null,target='garage'}={}){
  const roomType=roomTypeOf(target),room=checkedRoom([lengthM,widthM,heightM]),[length,width,height]=room,{volume,area}=roomFacts(room),{name,parts:[floor,walls,ceiling]}=surfaceOf(surface,roomType);
  const base=length*width,wallArea=2*(length+width)*height,entries=[],bands=[];
  OCTAVE_BANDS_HZ.forEach((center_hz,i)=>{
    const absorption=(base*(floor[i]+ceiling[i])+wallArea*walls[i])/area,air=name==='uniform'?0:4*AIR_PER_M[i]*volume,eyring=eyringRt60(volume,area,absorption,air);
    entries.push([center_hz,clamp(eyring,...DECAY_LIMITS.rt60_s)]);
    bands.push({center_hz,mean_absorption:tidy(absorption,4),sabine_rt60_s:tidy(sabineRt60(volume,area,absorption,air),4),eyring_rt60_s:tidy(eyring,4)});
  });
  return decayProfile(entries,roomType,{source:'room_estimate',metric:'eyring',
    room:{dimensions_m:Object.fromEntries(DIMENSIONS.map((key,i)=>[key,tidy(room[i],4)])),volume_m3:tidy(volume),surface_area_m2:tidy(area),surface:name,bands},
    notes:['This is an estimate from typical surfaces, without furniture, openings or resonances. Below the Schroeder frequency it is only a rough guide. Measure before you buy.']});
}

// Echo risk from the spacing of facing surfaces that both absorb little at 1 kHz. A prediction: only an impulse response
// or a hand clap shows an echo. live: the room is above its target, which makes an echo easier to hear.
export function assessEchoRisk(room,surface=null,{target='garage',live=false}={}){
  const [length,width,height]=checkedRoom([...room]),{parts:[floor,walls,ceiling]}=surfaceOf(surface,roomTypeOf(target)),at=OCTAVE_BANDS_HZ.indexOf(1000),risk=live?'medium':'low';
  const pairs=[['front and rear wall',length,walls,walls],['side walls',width,walls,walls],['floor and ceiling',height,floor,ceiling]].filter(([,,a,b])=>a[at]<REFLECTIVE&&b[at]<REFLECTIVE)
    .map(([surfaces,size])=>({surfaces,distance_m:tidy(size,2),frequency_hz:tidy(SPEED_OF_SOUND_M_S/2/size,1),round_trip_ms:tidy(2000*size/SPEED_OF_SOUND_M_S,2)}));
  return {flutter_echo_risk:pairs.some(pair=>inside(pair.round_trip_ms,FLUTTER_MS))?risk:'none',slap_echo_risk:pairs.some(pair=>pair.round_trip_ms>=SLAP_MS)?risk:'none',measured:false,pairs};
}

const above=(value,limit)=>value>1.5*limit?'high':'medium';
function groupLimits(target,group){
  const rows=target.bands.filter(band=>group.includes(band.center_hz));
  return rows.length?[mean(rows.map(row=>row.rt60_min_s)),mean(rows.map(row=>row.rt60_max_s))]:null;
}
function diagnose(profile,room,surface){
  const {summary,target,broadband}=profile,{low_rt60_s:low,mid_rt60_s:mid,high_rt60_s:high,bass_ratio:ratio,treble_ratio:treble}=summary,limits={low:groupLimits(target,LOW),mid:groupLimits(target,MID),high:groupLimits(target,HIGH)},found=[];
  const add=(id,severity,message)=>found.push({id,severity,message}),two=value=>fixed(value,2);
  let live=[['mid',mid],['high',high]].filter(([name,value])=>value!==null&&value>limits[name][1]+.0005).map(([name,value])=>({name,value,limit:limits[name][1]}));
  if(!live.length&&mid===null&&high===null&&target.broadband_status==='too_live')live=[{name:'broadband',value:broadband.rt60_s,limit:target.rt60_max_s}];
  if(live.length){
    const {name,value,limit}=live.reduce((a,b)=>b.value/b.limit>a.value/a.limit?b:a);
    add('reflective_liveliness',above(value,limit),`The ${name} RT60 is ${two(value)} s, above ${two(limit)} s. Bare concrete, drywall and metal reflect nearly everything here.`);
  }
  if(room&&(live.length||profile.source==='room_estimate')){
    const {pairs}=assessEchoRisk(room,surface,{target:profile.room_type});
    if(pairs.length)add('flutter_echo_risk',live.length?'medium':'low',`The ${pairs.map(pair=>pair.surfaces).join(', the ')} are parallel and probably reflective, so a flutter echo is likely. Clap once and listen for a metallic zing.`);
  }
  const bassLive=low!==null&&low>1.1*limits.low[1];
  if(bassLive||ratio!==null&&ratio>BASS_RATIO_MAX)add('bass_overhang',bassLive?above(low,limits.low[1]):'low',`The bass rings on: its RT60 is ${two(low)} s${ratio?`, ${two(ratio)} times the mid RT60`:''}.`);
  if(high!==null&&high<=limits.high[1]&&(high<limits.high[0]-.0005||treble!==null&&treble<TREBLE_RATIO_MIN))
    add('over_damped_highs',high<limits.high[0]?'medium':'low',`The treble dies away quickly: its RT60 is ${two(high)} s${treble?`, ${two(treble)} times the mid RT60`:''}. Thin foam, carpet or curtains absorb only the highs.`);
  if(target.broadband_status==='too_dead')add('over_damped_room','low',`The RT60 is ${two(broadband.rt60_s)} s, below ${two(target.rt60_min_s)} s: the room absorbs more than this kind of room needs.`);
  if(target.clarity_met.c50_db===false||target.clarity_met.d50_pct===false)add('poor_speech_clarity','medium','Too much sound arrives after 50 ms, so speech and vocals blur.');
  if(target.clarity_met.c80_db===false)add('muddy_music_clarity','medium','Too much sound arrives after 80 ms, so fast music sounds muddy.');
  return found.sort((a,b)=>SEVERITIES[a.severity]-SEVERITIES[b.severity]);
}

// Absorption per band, inferred from the RT60, to which treatments are added.
class AbsorptionModel{
  constructor(room,bands){
    Object.assign(this,roomFacts(room));this.sabine=new Map();this.eyring=new Map();
    for(const {center_hz,rt60_s} of bands){const needed=SABINE*this.volume/rt60_s;this.sabine.set(center_hz,needed);this.eyring.set(center_hz,-Math.expm1(-needed/this.area));}
    this.bare=new Map(this.eyring);
  }
  // What the treatment absorbs more than the surface it covers.
  added(center,area,absorption){return area*Math.max(0,absorption[OCTAVE_BANDS_HZ.indexOf(center)]-Math.min(this.bare.get(center),1));}
  add(area,absorption){for(const center of this.sabine.keys()){const more=this.added(center,area,absorption);this.sabine.set(center,this.sabine.get(center)+more);this.eyring.set(center,Math.min(.99,this.eyring.get(center)+more/this.area));}}
  times(){return [...this.sabine.keys()].map(center_hz=>({center_hz,sabine_rt60_s:tidy(SABINE*this.volume/this.sabine.get(center_hz),4),eyring_rt60_s:tidy(eyringRt60(this.volume,this.area,this.eyring.get(center_hz)),4)}));}
}
const means=times=>Object.fromEntries(['sabine','eyring'].map(formula=>{
  const rows=times.map(row=>({center_hz:row.center_hz,rt60_s:row[`${formula}_rt60_s`]})),{low_rt60_s,mid_rt60_s,high_rt60_s}=summarize(rows);
  return [formula,{low_rt60_s,mid_rt60_s,high_rt60_s,broadband_rt60_s:mid_rt60_s||tidy(mean(rows.map(row=>row.rt60_s)),4)}];
}));
// Panel area that brings the bands from 500 Hz up to 85% of their upper limit, within practical coverage.
function panelArea(model,[length,width,height],target,trapArea,trap){
  const all=[...model.sabine.keys()],upper=all.filter(hz=>hz>=500),areas=[3];
  for(const center of upper.length?upper:all){
    const limit=target.bands.find(band=>band.center_hz===center).rt60_max_s,missing=SABINE*model.volume/(.85*limit)-model.sabine.get(center)-model.added(center,trapArea,trap),gain=model.added(center,1,PANEL);
    if(missing>0&&gain>0)areas.push(missing/gain);
  }
  return Math.min(Math.max(...areas),.3*(2*(length+width)*height+length*width));
}
function planTreatments(diagnoses,profile,room){
  const severity=new Map(diagnoses.map(item=>[item.id,item.severity])),gravest=names=>names.reduce((a,b)=>a===null||b!==null&&SEVERITIES[b]<SEVERITIES[a]?b:a,null),worst=(...ids)=>gravest(ids.map(id=>severity.get(id)??null));
  const bass=worst('bass_overhang'),echo=worst('flutter_echo_risk'),dead=worst('over_damped_highs','over_damped_room');let live=worst('reflective_liveliness','poor_speech_clarity','muddy_music_clarity');
  if(!severity.has('reflective_liveliness')&&dead)live=null; // more absorption would make a dead room worse
  const model=room?new AbsorptionModel(room,profile.bands):null,trap=dead?FACED_TRAP:TRAP,trapArea=room&&bass?4*.85*room[2]:0;
  let panels=room&&(live||echo)?panelArea(model,room,profile.target,trapArea,trap):0;const cloud=room&&live?Math.min(.35*panels,.4*room[0]*room[1]):0;if(room&&!live)panels=Math.min(panels,6);
  const chosen=[],add=(type,title,need,addresses,thickness_mm,placement,detail,area,absorption)=>chosen.push({area,absorption,item:{type,title,severity:need,addresses:addresses.filter(id=>severity.has(id)),thickness_mm,placement,detail,area_m2:room?tidy(area,1):null}});
  if(bass)add('bass_trap',`Corner bass traps${dead?' with a reflective face':''}`,bass,['bass_overhang'],[150,300],'Floor to ceiling in the vertical corners, front corners first; then the wall-ceiling edges.',
    `Porous mineral wool or fibreglass, at least 150 mm deep and better 300 mm, with an air gap behind. ${dead?'Cover the front with kraft paper or thin foil, so that the treble is not absorbed too. ':''}Thin foam does nothing in the bass. Below about 80 Hz only very deep or tuned (membrane) traps work.`,trapArea,trap);
  if(live||echo)add('broadband_absorption','Broadband panels at the first reflection points',gravest([live,echo]),['reflective_liveliness','flutter_echo_risk','poor_speech_clarity','muddy_music_clarity'],[100,150],
    'Side walls where a mirror shows the speaker from the listening seat; for an echo, on one of the two facing surfaces, so that no bare spot faces another.','Panels of 100 mm or more with an air gap of 50 to 100 mm. Several spread-out panels work better than one large one.',panels-cloud,PANEL);
  if(live)add('ceiling_cloud','Ceiling cloud',live,['reflective_liveliness','poor_speech_clarity','muddy_music_clarity','flutter_echo_risk'],[100,150],'Above the area between the speakers and the listener, 100 mm or more below the ceiling.',
    'Also stops the echo between a hard floor and the ceiling. Fix it to the structure and keep it clear of lamps, heaters and the garage door.',cloud,PANEL);
  if(dead)add('restore_reflections','Swap some thin absorption for wood slats or scatterers',dead,['over_damped_highs','over_damped_room'],null,'Where thin foam, carpet or curtains cover most of a wall, away from the first reflection points.',
    'Uncover or cover part of the absorption with slats, plywood strips or shelves. Do not raise the treble instead: the direct sound would become too bright.',0,DIFFUSER);
  if((echo||live)&&!(room&&room[0]<3))add('diffusion','Scatter the rear wall',(echo||'low')==='low'?'low':'medium',['flutter_echo_risk','reflective_liveliness'],[100,200],'Rear wall, at ear height, at least 1 m behind the listener. Closer than that, absorb instead.',
    'Diffusers, or filled shelves of uneven depth. They break up an echo without making the room dull; they hardly shorten the RT60.',room?.15*2*(room[0]+room[1])*room[2]/4:0,DIFFUSER);
  chosen.sort((a,b)=>SEVERITIES[a.item.severity]-SEVERITIES[b.item.severity]);
  const start=model?.times(),before=model?means(start):null;let now=before;
  const treatments=chosen.map(({item,area,absorption},i)=>{
    let estimated_impact=null;
    if(model){
      model.add(area,absorption);const after=means(model.times()),old=now;now=after;
      estimated_impact=Object.fromEntries(Object.keys(after).map(formula=>[formula,Object.fromEntries(Object.keys(after[formula]).map(name=>[name,{before_s:old[formula][name],after_s:after[formula][name],change_s:difference(old[formula][name],after[formula][name])}]))]));
    }
    return {priority:i+1,...item,estimated_impact};
  });
  if(!model||!treatments.length)return {treatments,estimate:null};
  const bands=model.times().map((row,i)=>({center_hz:row.center_hz,before_rt60_s:start[i].eyring_rt60_s,sabine_rt60_s:row.sabine_rt60_s,eyring_rt60_s:row.eyring_rt60_s}));
  return {treatments,estimate:{before,after:now,bands,bands_still_above_target_hz:bands.filter(row=>row.eyring_rt60_s>profile.target.bands.find(band=>band.center_hz===row.center_hz).rt60_max_s+.0005).map(row=>row.center_hz),
    note:'Statistical estimates for evenly spread sound; in the bass of a small room they are only a rough guide. Treat in steps and measure after each.'}};
}
const difference=(before,after,digits=4)=>before===null||after===null?null:tidy(after-before,digits);
const LONG_DECAY='A long decay comes from the surfaces. EQ would change the direct sound with it.',ECHO='An echo is a matter of time, not of level at a frequency.',RATIO='EQ changes early and late sound alike, so their ratio stays the same.';
const NOT_WITH_EQ={reflective_liveliness:LONG_DECAY,flutter_echo_risk:ECHO,bass_overhang:'Bass traps and placement shorten the decay. A cut only makes a single peak quieter.',over_damped_highs:'A treble boost brightens the direct sound but does not bring reflections back.',
  over_damped_room:'Only less absorption makes the decay longer.',poor_speech_clarity:RATIO,muddy_music_clarity:RATIO};
function cutCandidates(profile,room){
  const ringing=profile.target.bands.filter(band=>LOW.includes(band.center_hz)&&band.status==='too_live');let modes=[];
  if(ringing.length&&room){
    const report=computeRoomModes(...room,{maxFreqHz:250*Math.SQRT2,rt60S:clamp(profile.broadband.rt60_s,.05,10)});
    modes=report.modes.filter(mode=>mode.kind==='axial'&&mode.frequency_hz<=report.schroeder.frequency_hz).map(mode=>mode.frequency_hz);
  }
  return ringing.map(({center_hz,rt60_s})=>({band_hz:center_hz,rt60_s,filter:'narrow peaking cut',max_gain_db:MAX_RECOMMENDED_EQ_GAIN_DB,suggested_gain_db:[DEEPEST_SUGGESTED_CUT_DB,0],
    likely_modes_hz:[...new Set(modes.filter(hz=>hz>=center_hz/Math.SQRT2&&hz<center_hz*Math.SQRT2))].sort((a,b)=>a-b),
    condition:'Only on a narrow peak that a measurement at the seat shows here. Without such a peak, do nothing.',limits:'Makes the ringing quieter at one seat. It does not shorten the RT60 of the room.'}));
}
// What is wrong with the decay and what to change in the room, the most serious first. profile: a result of
// estimateRoomDecay or analyzeBandRt60. With room ([length, width, height]) every treatment gets an area and an effect.
export function recommendTreatments(profile,{room=null,surface=null}={}){
  if(room)checkedRoom(room);
  const diagnoses=diagnose(profile,room,surface),{treatments,estimate}=planTreatments(diagnoses,profile,room),notes=[...profile.notes];
  if(!room)notes.push('Without room dimensions there are no areas and no estimated effect.');
  if(estimate?.bands_still_above_target_hz.length)notes.push(`The estimate stays above the target at ${estimate.bands_still_above_target_hz.map(hz=>`${hz} Hz`).join(', ')}: more or deeper treatment would be needed there.`);
  const physical=diagnoses.map(({id})=>({issue:id,detected:true,eq_can_fix:false,reason:NOT_WITH_EQ[id]}));
  // A decay profile cannot show a null, but this is where people reach for a boost.
  physical.push({issue:'acoustic_null',detected:null,eq_can_fix:false,reason:'Not visible in a decay profile. If a frequency response shows a deep dip, move the speaker, sub or listener. Never boost it.'});
  return {room_type:profile.room_type,source:profile.source,summary:profile.summary,broadband:profile.broadband,target:profile.target,diagnoses,treatments,estimated_result:estimate,dsp_cut_only_candidates:cutCandidates(profile,room),
    physical_treatment_required:physical,max_recommended_eq_gain_db:MAX_RECOMMENDED_EQ_GAIN_DB,notes,safety_rule:DECAY_SAFETY_RULE};
}
// What changed between two profiles, both judged for the target of the first. Only bands that both have are compared.
export function compareDecayProfiles(before,after){
  const second=evaluate(after.broadband,after.bands,before.room_type).bands,bands=[],credits=[],better=[],worse=[];
  for(const was of before.target.bands){
    const now=second.find(band=>band.center_hz===was.center_hz);if(!now)continue;
    const change=difference(was.rt60_s,now.rt60_s),gain=now.credit-was.credit;credits.push([was.credit,now.credit]);
    bands.push({center_hz:was.center_hz,before_s:was.rt60_s,after_s:now.rt60_s,change_s:change,change_pct:tidy(100*change/was.rt60_s,1),status_before:was.status,status_after:now.status});
    const crossed=was.status!==now.status&&[was.status,now.status].includes('within_target');
    if(crossed&&now.status==='within_target'||gain>=.02)better.push(was.center_hz);if(crossed&&was.status==='within_target'||gain<=-.02)worse.push(was.center_hz);
  }
  if(!bands.length)throw new RangeError('The two profiles have no octave band in common.');
  const [score_before,score_after]=[0,1].map(side=>tidy(100*mean(credits.map(pair=>pair[side])),1));
  return {room_type:before.room_type,verdict:better.length?worse.length?'mixed':'improved':worse.length?'regressed':'unchanged',before_s:before.broadband.rt60_s,after_s:after.broadband.rt60_s,change_s:difference(before.broadband.rt60_s,after.broadband.rt60_s),bands,score_before,score_after};
}

// ==== multi-subwoofer alignment ====
export const MULTISUB_LIMITS={subs:[2,4],seats:[1,6],band_hz:[20,120],delay_ms:[0,25],trim_db:[-12,0],peq_gain_db:[-12,0],peq_q:[.5,10],peq_freq_hz:[10,500],max_peq:6,port_tuning_hz:[10,80],subsonic_hz:[15,120],subsonic_factor:.7,subsonic_tolerance:.95,
  stored_delay_ms:20,room_m:[[1.5,20],[1.5,20],[1.5,8]],rt60_s:[.05,10],sample_rate_hz:[8000,384000]};
export const POLARITIES=['normal','inverted'],ENCLOSURES=['ported','sealed','unspecified'];
export const MULTISUB_SAFETY_RULE='Cuts only: no trim or EQ gain above 0 dB, no delay outside 0 to 25 ms, and a ported sub never without its subsonic high-pass. A null is not boosted: move a sub or a seat.';
export const DEFAULT_SAMPLE_RATE_HZ=48000;
const DEFAULT_RT60_S=.5,MODE_CEILING_HZ=240,MIN_DISTANCE_M=.1,SILENCE=1e-20,POINTS_PER_OCTAVE=24;
const HIGHPASS_Q={ButterworthHighpass:{2:[Math.SQRT1_2],4:[1/(2*Math.cos(Math.PI/8)),1/(2*Math.sin(Math.PI/8))]},LinkwitzRileyHighpass:{2:[.5],4:[Math.SQRT1_2,Math.SQRT1_2]}};
// Positions are shares of (length, width, height), so that a preset also fits a room of another size.
export const MULTISUB_PRESETS={
  garage_dual_corners:{title:'Garage, two subs in the front corners',dimensions_m:[6,5.4,2.6],subs:[[.05,.06,.12],[.05,.94,.12]],seats:[[.55,.3,.42],[.6,.5,.42],[.72,.72,.42]]},
  living_room_opposing:{title:'Living room, two subs on opposite walls',dimensions_m:[5.4,4.2,2.5],subs:[[.05,.5,.12],[.95,.5,.12]],seats:[[.62,.25,.42],[.62,.5,.42],[.62,.75,.42],[.35,.85,.42]]},
  theater_quad_midpoints:{title:'Home theater, four subs at the wall midpoints',dimensions_m:[7,5,2.7],subs:[[.04,.5,.11],[.96,.5,.11],[.5,.05,.11],[.5,.95,.11]],seats:[[.5,.3,.4],[.5,.5,.4],[.5,.7,.4],[.75,.3,.5],[.75,.5,.5],[.75,.7,.5]]}};
const level=power=>10*Math.log10(power>SILENCE?power:SILENCE);
const times=([a,b],[c,d])=>[a*c-b*d,a*d+b*c];
const turn=angle=>[Math.cos(angle),Math.sin(angle)];

// ---- filters ----
function biquad(b,a,z){
  const poly=c=>{const [re,im]=times(z,[c[1]+z[0]*c[2],z[1]*c[2]]);return [c[0]+re,im];},[x,y]=poly(b),[u,v]=poly(a),size=u*u+v*v;
  return [(x*u+y*v)/size,(y*u-x*v)/size];
}
const section=(freq,q,rate)=>{const omega=2*Math.PI*freq/rate;return [Math.cos(omega),Math.sin(omega)/(2*q)];};
// The response [re, im] of the digital RBJ peaking biquad that CamillaDSP calls Peaking.
export function peakingResponse(freqHz,gainDb,q,atHz,rate=DEFAULT_SAMPLE_RATE_HZ){
  const [cosine,alpha]=section(freqHz,q,rate),size=10**(gainDb/40);
  return biquad([1+alpha*size,-2*cosine,1-alpha*size],[1+alpha/size,-2*cosine,1-alpha/size],turn(-2*Math.PI*atHz/rate));
}
export function highpassResponse(type,order,freqHz,atHz,rate=DEFAULT_SAMPLE_RATE_HZ){
  const z=turn(-2*Math.PI*atHz/rate);
  return HIGHPASS_Q[type][order].reduce((result,q)=>{const [cosine,alpha]=section(freqHz,q,rate),half=(1+cosine)/2;return times(result,biquad([half,-2*half,half],[1+alpha,-2*cosine,1-alpha],z));},[1,0]);
}
const bandsResponse=(bands,at,rate)=>list(bands).reduce((result,band)=>times(result,peakingResponse(band.freq_hz,band.gain_db,band.q,at,rate)),[1,0]);
const protection=(highpass,at,rate)=>highpass?highpassResponse(highpass.type,highpass.order,highpass.freq_hz,at,rate):[1,0];
// Everything one sub gets of its own at one frequency: protection, EQ, trim, polarity and delay.
function subResponse(sub,at,rate){
  const gain=10**(sub.trim_db/20)*(sub.polarity==='inverted'?-1:1),[re,im]=times(protection(sub.subsonic_hpf,at,rate),bandsResponse(sub.peq,at,rate));
  return times([re*gain,im*gain],turn(-2*Math.PI*at*sub.delay_ms/1000));
}
// The lowest corner the audit accepts for this port tuning.
export const subsonicFloorHz=tuningHz=>Math.max(MULTISUB_LIMITS.subsonic_hz[0],MULTISUB_LIMITS.subsonic_tolerance*MULTISUB_LIMITS.subsonic_factor*(finite(tuningHz)?tuningHz:0));
// The mandatory protection of a ported sub: 24 dB/octave at about 0.7 times the port tuning.
export function subsonicHighpass(tuningHz){
  within(tuningHz,'The port tuning',MULTISUB_LIMITS.port_tuning_hz,' Hz');
  return {type:'ButterworthHighpass',freq_hz:Math.max(MULTISUB_LIMITS.subsonic_hz[0],tidy(MULTISUB_LIMITS.subsonic_factor*tuningHz,1)),order:4};
}

// ---- synthetic room ----
export function frequencyGrid(low=20,high=120){
  const count=Math.ceil(Math.log2(high/low)*POINTS_PER_OCTAVE);
  return Array.from({length:count+1},(_,i)=>tidy(low*(high/low)**(i/count),4));
}
function positions(points,name,limits,room){
  if(!Array.isArray(points)||!inside(points.length,limits))throw new RangeError(`There must be ${limits[0]} to ${limits[1]} ${name}s.`);
  return points.map((point,i)=>{
    if(!Array.isArray(point)||point.length!==3)throw new RangeError(`${capital(name)} ${i+1} needs a position of three numbers.`);
    return point.map((value,axis)=>inside(value,[0,room[axis]])?value:(()=>{throw new RangeError(`${capital(name)} ${i+1}: the ${['distance from the front wall','distance from the left wall','height'][axis]} must be from 0 to ${both(room[axis])}.`);})());
  });
}
// Complex responses of every sub at every seat of an empty rectangular room: the direct sound plus the standing waves of
// rigid walls, damped to the RT60. The result has the form of generate_synthetic_room_responses. An estimate for planning.
export function syntheticRoomResponses({preset=null,dimensionsM=null,subsM=null,seatsM=null,rt60S=null,freqsHz=frequencyGrid()}={}){
  if(preset!==null&&!known(MULTISUB_PRESETS,preset))throw new RangeError(`The placement must be one of: ${Object.keys(MULTISUB_PRESETS).join(', ')}.`);
  const placed=preset===null?null:MULTISUB_PRESETS[preset],size=dimensionsM??placed?.dimensions_m;
  if(!Array.isArray(size)||size.length!==3)throw new RangeError('Give the length, width and height of the room.');
  const room=size.map((value,i)=>distance(value,`The room ${DIMENSIONS[i]}`,MULTISUB_LIMITS.room_m[i])),scaled=points=>points.map(point=>point.map((share,i)=>tidy(share*room[i],4)));
  const subs=positions(placed?scaled(placed.subs):subsM,'subwoofer',MULTISUB_LIMITS.subs,room),seats=positions(placed?scaled(placed.seats):seatsM,'seat',MULTISUB_LIMITS.seats,room);
  const rt60=within(rt60S??DEFAULT_RT60_S,'RT60',MULTISUB_LIMITS.rt60_s,' s');for(const freq of freqsHz)within(freq,'Every frequency',MULTISUB_LIMITS.band_hz,' Hz');
  const c=SPEED_OF_SOUND_M_S,counts=room.map(side=>Math.trunc(2*MODE_CEILING_HZ*side/c)+1),modes=[];
  // (0,0,0) is the even pressure below the first mode (room gain).
  for(let x=0;x<counts[0];x++)for(let y=0;y<counts[1];y++)for(let z=0;z<counts[2];z++){const freq=c/2*Math.sqrt((x/room[0])**2+(y/room[1])**2+(z/room[2])**2);if(freq<=MODE_CEILING_HZ)modes.push({squared:(2*Math.PI*freq)**2,indices:[x,y,z]});}
  const damping=2*Math.log(1000)/rt60,scale=4*Math.PI*c**2/(room[0]*room[1]*room[2]);
  const shape=point=>modes.map(({indices})=>indices.reduce((product,index,i)=>product*Math.cos(index*Math.PI*point[i]/room[i]),1)),gains=modes.map(({indices})=>scale*2**indices.filter(Boolean).length);
  const resonance=freqsHz.map(freq=>{const omega=2*Math.PI*freq,b=damping*omega,re=new Float64Array(modes.length),im=new Float64Array(modes.length);modes.forEach(({squared},i)=>{const a=squared-omega*omega,power=a*a+b*b;re[i]=gains[i]*a/power;im[i]=-gains[i]*b/power;});return {re,im};});
  const seatShapes=seats.map(shape);
  const responses=subs.map(sub=>{
    const own=shape(sub);
    return seats.map((seat,s)=>{
      const coupling=own.map((value,i)=>value*seatShapes[s][i]),away=Math.max(MIN_DISTANCE_M,Math.hypot(...sub.map((value,i)=>value-seat[i]))),curve={re:[],im:[]};
      freqsHz.forEach((freq,f)=>{
        let [re,im]=turn(-2*Math.PI*freq*away/c).map(value=>value/away);const row=resonance[f];
        for(let i=0;i<coupling.length;i++){re+=coupling[i]*row.re[i];im+=coupling[i]*row.im[i];}
        curve.re.push(tidy(re,9));curve.im.push(tidy(im,9));
      });
      return curve;
    });
  });
  return {source:'synthetic',freqs_hz:[...freqsHz],sub_names:subs.map((_,i)=>`sub_${i+1}`),seat_names:seats.map((_,i)=>`seat_${i+1}`),responses,room:{preset,dimensions_m:room,subs_m:subs,seats_m:seats,rt60_s:rt60}};
}

// ---- metrics ----
const neutralSub=(name,highpass=null)=>({name,delay_ms:0,polarity:'normal',trim_db:0,subsonic_hpf:highpass,peq:[]});
function measure(system,factors,base){
  const points=system.freqs_hz.length,seats=system.responses[0].length,power=(set,seat,f)=>{let re=0,im=0;system.responses.forEach((row,s)=>{const [x,y]=times([row[seat].re[f],row[seat].im[f]],set[s][f]);re+=x;im+=y;});return re*re+im*im;};
  const levels=[],columns=Array.from({length:points},()=>[]);let energy=0,baseEnergy=0,loudest=0;
  for(let seat=0;seat<seats;seat++){
    const curve=[];levels.push(curve);
    for(let f=0;f<points;f++){
      const own=power(factors,seat,f);energy+=own;baseEnergy+=power(base,seat,f);curve.push(level(own));columns[f].push(curve[f]);
      loudest+=system.responses.reduce((sum,row,s)=>sum+Math.hypot(row[seat].re[f],row[seat].im[f])*Math.hypot(...factors[s][f]),0)**2;
    }
  }
  const cells=points*seats,average=columns.map(mean),energyDb=level(energy/cells);
  return {seat_std_db:tidy(mean(columns.map(deviation))),flatness_std_db:tidy(deviation(average)),spread_db:tidy(Math.max(...columns.flat())-Math.min(...columns.flat())),seat_spread_db:tidy(mean(columns.map(column=>Math.max(...column)-Math.min(...column)))),
    headroom_delta_db:tidy(energyDb-level(baseEnergy/cells)),summation_loss_db:tidy(Math.min(0,energyDb-level(loudest/cells))),sub_names:[...system.sub_names],freqs_hz:[...system.freqs_hz],mean_db:average.map(value=>tidy(value)),
    seats:levels.map((curve,i)=>({name:system.seat_names[i],level_db:curve.map(value=>tidy(value))}))};
}
// The summed level per seat and how even it is, as simulate_multisub_response calculates it. plan: {subwoofers, shared_peq},
// a list with one object per sub (what is missing is neutral), or null for subs without any alignment. Throws RangeError
// for a plan outside the safety limits: it is refused, not simulated.
export function simulateMultisub(system,plan=null,{sampleRateHz=DEFAULT_SAMPLE_RATE_HZ}={}){
  const count=system.responses.length,given=Array.isArray(plan)?{subwoofers:plan}:plan??{subwoofers:system.sub_names.map(()=>({}))};
  if(!record(given)||!Array.isArray(given.subwoofers)||given.subwoofers.length!==count)throw new RangeError(`The plan must have settings for ${count} subwoofers.`);
  const subs=given.subwoofers.map((sub,i)=>record(sub)?{...neutralSub(system.sub_names[i]),...sub}:sub),shared=given.shared_peq??[],audit=auditMultisubPlan({...given,subwoofers:subs});
  if(!audit.safe)throw new RangeError(`The plan is not safe: ${audit.violations.slice(0,3).map(({message})=>message).join('; ')}.`);
  const common=system.freqs_hz.map(freq=>bandsResponse(shared,freq,sampleRateHz)),table=response=>subs.map(sub=>system.freqs_hz.map((freq,f)=>response(sub,freq,f)));
  return measure(system,table((sub,freq,f)=>times(subResponse(sub,freq,sampleRateHz),common[f])),table((sub,freq)=>protection(sub.subsonic_hpf,freq,sampleRateHz)));
}

// ---- search: the fixed search of multisub_optimizer.py, without random numbers ----
const DB_PER_NEPER=10/Math.LN10,DELAY_STEP=.05,TRIM_STEP=.25,DELAY_SPAN=500,TRIM_SPAN=48,MAX_ROUNDS=6;
class Search{
  // own: per sub {re, im} with one cell per point and seat, the protection already in it.
  constructor(freqs,seats,own){
    Object.assign(this,{freqs,seats,own,count:own.length,phases:new Map()});this.neutral=own.map(()=>[0,0,false]);this.before=this.shape(this.total(this.neutral));
    let sum=0;const cells=freqs.length*seats;for(let i=0;i<cells;i++)sum+=own.reduce((all,{re,im})=>all+Math.hypot(re[i],im[i]),0)**2;this.loudest=level(sum/cells);
  }
  static of(system,highpasses,rate){
    const seats=system.responses[0].length,cells=system.freqs_hz.length*seats;
    return new Search(system.freqs_hz,seats,system.responses.map((row,s)=>{const re=new Float64Array(cells),im=new Float64Array(cells);
      system.freqs_hz.forEach((freq,f)=>{const gain=protection(highpasses[s],freq,rate);row.forEach((curve,seat)=>{[re[f*seats+seat],im[f*seats+seat]]=times([curve.re[f],curve.im[f]],gain);});});return {re,im};}));
  }
  // Every second point, for the first rough pass.
  thinned(){
    const {seats}=this,keep=(_,i)=>Math.floor(i/seats)%2===0;
    return new Search(this.freqs.filter((_,i)=>i%2===0),seats,this.own.map(({re,im})=>({re:re.filter(keep),im:im.filter(keep)})));
  }
  phase(delay){
    if(!this.phases.has(delay)){const angles=this.freqs.map(freq=>-2*Math.PI*freq*DELAY_STEP/1000*delay);this.phases.set(delay,{re:Float64Array.from(angles,Math.cos),im:Float64Array.from(angles,Math.sin)});}
    return this.phases.get(delay);
  }
  // rest + mine * settings
  add(rest,mine,[delay,trim,inverted],{re,im}=this.blank()){
    const {seats}=this,phase=this.phase(delay),gain=10**(trim*TRIM_STEP/20)*(inverted?-1:1);
    for(let f=0,i=0;f<this.freqs.length;f++){const x=gain*phase.re[f],y=gain*phase.im[f];for(let s=0;s<seats;s++,i++){re[i]=rest.re[i]+mine.re[i]*x-mine.im[i]*y;im[i]=rest.im[i]+mine.re[i]*y+mine.im[i]*x;}}
    return {re,im};
  }
  total(state,indices=state.map((_,i)=>i)){return indices.reduce((sum,i)=>this.add(sum,this.own[i],state[i]),this.blank());}
  blank(){const cells=this.freqs.length*this.seats;return {re:new Float64Array(cells),im:new Float64Array(cells)};}
  // [difference between seats, flatness, spread, level], all in dB.
  shape({re,im}){
    const {seats}=this,points=this.freqs.length;let energy=0,between=0,low=Infinity,high=-Infinity,sumMeans=0,sumSquares=0;
    for(let f=0,i=0;f<points;f++){
      let sum=0,squares=0;
      for(let s=0;s<seats;s++,i++){const power=re[i]*re[i]+im[i]*im[i]+SILENCE,db=DB_PER_NEPER*Math.log(power);energy+=power;sum+=db;squares+=db*db;if(db<low)low=db;if(db>high)high=db;}
      const middle=sum/seats;between+=Math.sqrt(Math.max(0,squares/seats-middle*middle));sumMeans+=middle;sumSquares+=middle*middle;
    }
    return [between/points,Math.sqrt(Math.max(0,sumSquares/points-(sumMeans/points)**2)),high-low,level(energy/seats/points)];
  }
  // Lower is better. strict adds the penalty for more difference between the seats than before: it ranks finished
  // alignments, but during the search such a wall would stop it on its way to a better place.
  score(total,state,strict=false){
    const [seat,flatness,spread,db]=this.shape(total),delays=state.map(one=>one[0]),loss=this.loudest-(db-Math.max(...state.map(one=>one[1]))*TRIM_STEP);
    return seat+.2*flatness+.03*spread+(strict?5*Math.max(0,seat-this.before[0]):0)+.1*loss+Math.max(0,loss-9)+.001*(Math.max(...delays)-Math.min(...delays))*DELAY_STEP;
  }
  evaluate(state,strict=false){return this.score(this.total(state),state,strict);}
  // Changes, the smallest first, that keep all subs within span of each other.
  static choices(moved,others,span,reach,step){
    const low=Math.max(...others)-span-Math.min(...moved),high=Math.min(...others)+span-Math.max(...moved),found=[];
    for(let offset=-reach;offset<=reach;offset+=step)if(offset>=low&&offset<=high)found.push(offset);
    return found.sort((a,b)=>Math.abs(a)-Math.abs(b)||a-b);
  }
  // One sub or one pair at a time, first delay with polarity, then trim, until nothing helps.
  descend(state,score,delayReach,delayStep,trimReach,trimStep){
    const groups=[],scratch=this.blank();for(let i=this.count===2?1:0;i<this.count;i++)groups.push([i]);if(this.count===4)groups.push([1,2],[1,3],[2,3]);
    for(let round=0;round<MAX_ROUNDS;round++){
      const before=score;
      for(const group of groups){
        const others=state.map((_,i)=>i).filter(i=>!group.includes(i)),rest=this.total(state,others);
        for(const field of [0,1]){
          const start=state,mine=this.total(start,group),values=indices=>indices.map(i=>start[i][field]);
          const changes=field?Search.choices(values(group),values(others),TRIM_SPAN,trimReach,trimStep).map(change=>[0,change,false])
            :Search.choices(values(group),values(others),DELAY_SPAN,delayReach,delayStep).flatMap(change=>(delayReach===DELAY_SPAN?[false,true]:[false]).map(flip=>[change,0,flip]));
          for(const change of changes){
            const trial=start.map((one,i)=>group.includes(i)?[one[0]+change[0],one[1]+change[1],one[2]!==change[2]]:one),value=this.score(this.add(rest,mine,change,scratch),trial);
            if(value<score-1e-9){state=trial;score=value;}
          }
        }
      }
      if(score>=before-1e-6)break;
    }
    return [state,score];
  }
  // Rough alignments (1 ms, 2 dB), the best first.
  starts(){
    const found=[],smallest=(a,b)=>Math.abs(a)-Math.abs(b)||a-b;
    if(this.count===2){
      const steps=(span,step)=>Array.from({length:2*span/step+1},(_,i)=>i*step-span).sort(smallest),trims=steps(TRIM_SPAN,8);
      for(const delay of steps(DELAY_SPAN,20))for(const flip of [false,true])found.push(trims.map(trim=>{const state=[[0,0,false],[delay,trim,flip]];return [state,this.evaluate(state)];}).reduce((a,b)=>b[1]<a[1]?b:a));
    }else{
      const rough=this.thinned();
      for(let flips=0;flips<2**(this.count-1);flips++){const state=this.own.map((_,i)=>[0,0,i>0&&!!(flips>>(this.count-1-i)&1)]);found.push(rough.descend(state,rough.evaluate(state),DELAY_SPAN,20,TRIM_SPAN,8));}
    }
    return found.sort((a,b)=>a[1]-b[1]).slice(0,this.count===2?8:3).map(([state])=>state);
  }
  run(){
    let best=[this.neutral,this.evaluate(this.neutral,true)];
    for(let state of this.starts()){
      let score=this.evaluate(state);
      for(const steps of [[20,5,8,4],[5,1,4,1]])[state,score]=this.descend(state,score,...steps); // down to 0.05 ms and 0.25 dB
      score=this.evaluate(state,true);if(score<best[1])best=[state,score];
    }
    return best[0];
  }
}
// The delay, polarity and trim of every sub that make the bass most even. highpasses: the subsonic protection per sub,
// null for one that is not ported. The same input always gives the same plan; it is good, not provably the best. Nothing
// is applied. {applied, subwoofers, shared_peq, before, after, aligned}.
export function optimizeMultisub(system,{highpasses=system.sub_names.map(()=>null),sampleRateHz=DEFAULT_SAMPLE_RATE_HZ}={}){
  if(highpasses.length!==system.responses.length)throw new RangeError('Give the subsonic high-pass, or null, for every subwoofer.');
  const neutral=system.sub_names.map((name,i)=>neutralSub(name,highpasses[i])),before=simulateMultisub(system,neutral,{sampleRateHz}),state=Search.of(system,highpasses,sampleRateHz).run();
  // The earliest sub gets no delay, the loudest no cut and the first keeps its polarity.
  const first=Math.min(...state.map(one=>one[0])),top=Math.max(...state.map(one=>one[1]));
  const subwoofers=state.map(([delay,trim,inverted],i)=>({...neutral[i],delay_ms:tidy((delay-first)*DELAY_STEP,2),polarity:POLARITIES[Number(inverted!==state[0][2])],trim_db:tidy((trim-top)*TRIM_STEP,2)}));
  return {applied:false,sample_rate_hz:sampleRateHz,subwoofers,shared_peq:[],before,after:simulateMultisub(system,subwoofers,{sampleRateHz}),aligned:subwoofers.some(sub=>sub.delay_ms||sub.trim_db||sub.polarity!=='normal')};
}

// ---- audit ----
const SUB_KEYS=['name','delay_ms','polarity','trim_db','enclosure','port_tuning_hz','subsonic_hpf','peq'],PLAN_KEYS=['applied','sample_rate_hz','source','subwoofers','shared_peq','subsonic_filters','before','after','improvement','camilladsp','notes','safety_rule','safety'];
const MAX_DEPTH=32,MAX_FINDINGS=100,GAIN_KEY=/^gain$|(?:^|_)(?:gain|trim)_db$/,DELAY_KEY=/^delay$|(?:^|_)delay_ms$/;
const clip=value=>String(value).slice(0,40);
// Checks a plan {subwoofers: [{name, delay_ms, polarity, trim_db, enclosure, port_tuning_hz, subsonic_hpf: {type, freq_hz,
// order}, peq}], shared_peq} against the fixed limits. portedTuningHz: a number, or one per sub with null for one that is
// not ported, whatever the plan says. It never throws: what cannot be read is a violation.
// {ok, safe, violations: [{code, message}], warnings: [text], checked_subwoofers, checked_peq_bands}.
export function auditMultisubPlan(plan,{portedTuningHz=null}={}){
  const violations=[],warnings=[],counts={subs:0,bands:0},add=(code,message)=>{if(violations.length<MAX_FINDINGS&&!violations.some(item=>item.message===message))violations.push({code,message});},warn=message=>{if(!warnings.includes(message)&&warnings.length<MAX_FINDINGS)warnings.push(message);};
  try{
    const view=record(plan)&&!('subwoofers' in plan)&&record(plan.plan)?plan.plan:plan;
    if(record(view))checkPlan(view,portedTuningHz,add,warn,counts);else add('invalid_plan','The plan could not be read');
  }catch{add('invalid_plan','The plan could not be read completely');}
  return {ok:!violations.length,safe:!violations.length,violations,warnings,checked_subwoofers:counts.subs,checked_peq_bands:counts.bands};
}
function checkPlan(plan,declared,add,warn,counts){
  const L=MULTISUB_LIMITS,limit=(code,value,name,limits,unit='')=>{if(!inside(value,limits))add(code,`${name} must be a number from ${limits[0]} to ${limits[1]}${unit}${finite(value)?`, not ${short(value)}`:''}`);};
  const gain=(code,value,name,limits)=>{if(finite(value)&&value>0)add(code,`${name} of ${signed(value,2)} is a boost; only cuts (0 dB or less) are allowed`);else limit(code==='positive_trim'?'invalid_trim':'invalid_peq',value,name,limits,' dB');};
  const keys=(item,allowed,name)=>{for(const key of Object.keys(item))if(!allowed.includes(key))add('unknown_setting',`${name}: ${clip(key)} is not a known setting and cannot be checked`);};
  const peq=(bands,name)=>{
    if(bands===null||bands===undefined)return;if(!Array.isArray(bands)){add('invalid_peq',`${name} must be a list of bands`);return;}
    if(bands.length>L.max_peq)add('too_many_bands',`${name}: at most ${L.max_peq} bands are allowed, not ${bands.length}`);
    bands.slice(0,MAX_FINDINGS).forEach((band,i)=>{
      const at=`${name}, band ${i+1}`;counts.bands++;if(!record(band)){add('invalid_peq',`${at} could not be read`);return;}
      keys(band,['type','freq_hz','gain_db','q'],at);if((band.type??'Peaking')!=='Peaking')add('invalid_peq',`${at} must be a Peaking filter`);
      limit('invalid_peq',band.freq_hz,`${at}: the frequency`,L.peq_freq_hz,' Hz');gain('positive_peq',band.gain_db,`${at}: the gain`,L.peq_gain_db);limit('invalid_peq',band.q,`${at}: Q`,L.peq_q);
    });
  };
  if((plan.applied??false)!==false)add('invalid_plan','The plan says that it was applied; a plan is only a preview');
  if(plan.sample_rate_hz!==undefined&&!(Number.isInteger(plan.sample_rate_hz)&&inside(plan.sample_rate_hz,L.sample_rate_hz)))add('invalid_plan',`The sample rate must be a whole number from ${L.sample_rate_hz[0]} to ${L.sample_rate_hz[1]}`);
  for(const [key,value] of Object.entries(plan))if(!PLAN_KEYS.includes(key)){const message=`${clip(key)} is not a known part of a plan and was not checked`;if(value&&typeof value==='object')add('unknown_setting',message);else warn(message);}
  peq(plan.shared_peq,'The shared EQ');
  if(!Array.isArray(plan.subwoofers)){add('invalid_plan','The plan has no list of subwoofers');return;}
  if(!inside(plan.subwoofers.length,L.subs))add('invalid_count',`There must be ${L.subs[0]} to ${L.subs[1]} subwoofers, not ${plan.subwoofers.length}`);
  const tunings=Array.isArray(declared)?declared:plan.subwoofers.map(()=>declared);
  if(tunings.length!==plan.subwoofers.length)add('invalid_port_tuning','The port tunings do not match the number of subwoofers');
  const names=[];
  plan.subwoofers.slice(0,MAX_FINDINGS).forEach((sub,i)=>{
    const at=`Subwoofer ${i+1}`,stated=tunings[i]??null;counts.subs++;if(!record(sub)){add('invalid_plan',`${at} could not be read`);return;}
    keys(sub,SUB_KEYS,at);if('name' in sub){if(typeof sub.name!=='string'||!sub.name.trim()||sub.name.length>64||/\p{C}/u.test(sub.name))add('invalid_name',`${at}: the name must have 1 to 64 printable characters`);else if(names.includes(sub.name))add('duplicate_name',`${at}: another subwoofer has the same name`);else names.push(sub.name);}
    const {delay_ms:delay,polarity,port_tuning_hz:tuning,subsonic_hpf:highpass}=sub,enclosure=sub.enclosure??'unspecified';
    if(finite(delay)&&delay<0)add('negative_delay',`${at}: the delay of ${short(delay)} ms is negative; delay the other subwoofers instead`);else limit('invalid_delay',delay,`${at}: the delay`,L.delay_ms,' ms');
    if(inside(delay,L.delay_ms)&&delay>L.stored_delay_ms)warn(`${at}: a stored configuration accepts at most ${L.stored_delay_ms} ms of delay.`);
    gain('positive_trim',sub.trim_db,`${at}: the trim`,L.trim_db);if(!POLARITIES.includes(polarity))add('invalid_polarity',`${at}: the polarity must be normal or inverted`);
    peq(sub.peq,`${at}: EQ`);
    // A ported sub needs a real high-pass that is high enough for its port.
    const given=value=>value!==undefined&&value!==null,ported=enclosure==='ported'||given(tuning)||stated!==null,ports=[tuning,stated].filter(finite);
    if(!ENCLOSURES.includes(enclosure))add('invalid_enclosure',`${at}: the enclosure must be ported, sealed or unspecified`);
    if(given(tuning)&&enclosure==='sealed')add('invalid_enclosure',`${at}: a sealed subwoofer has no port tuning`);
    for(const value of [tuning,stated])if(given(value))limit('invalid_port_tuning',value,`${at}: the port tuning`,L.port_tuning_hz,' Hz');
    if(!given(highpass)){if(ported)add('missing_subsonic_hpf',`${at}: a ported subwoofer has no subsonic high-pass. It can be destroyed without one`);else if(enclosure!=='sealed')warn(`${at}: it is not stated whether it is ported. A ported one needs a subsonic high-pass.`);return;}
    if(!record(highpass)){add('invalid_subsonic_hpf',`${at}: the subsonic high-pass could not be read`);return;}
    keys(highpass,['type','freq_hz','order'],`${at}, subsonic high-pass`);
    if(!known(HIGHPASS_Q,highpass.type)||![2,4].includes(highpass.order))add('invalid_subsonic_hpf',`${at}: the subsonic high-pass must be Butterworth or Linkwitz-Riley of order 2 or 4`);
    const {freq_hz:corner}=highpass,floor=subsonicFloorHz(ports.length?Math.max(...ports):null);
    if(finite(corner)&&corner<floor&&(ported||corner<L.subsonic_hz[0]))add('subsonic_hpf_too_low',`${at}: the subsonic high-pass of ${short(corner)} Hz is too low${ports.length?` for a port tuned to ${short(Math.max(...ports))} Hz`:''}; at least ${fixed(floor,1)} Hz is needed`);
    else limit('invalid_subsonic_hpf',corner,`${at}: the subsonic high-pass`,L.subsonic_hz,' Hz');
    if(ported&&!ports.length)warn(`${at}: the port tuning is not known; only the ${L.subsonic_hz[0]} Hz floor was checked.`);
    else if(ported&&corner>Math.max(...ports))warn(`${at}: the subsonic high-pass is above the port tuning and removes usable bass.`);
  });
  // The filters of a preview repeat the settings, and are what somebody would copy.
  const walk=(value,depth=0)=>{
    if(depth>MAX_DEPTH)throw new RangeError('nested too deeply');
    if(value&&typeof value==='object')for(const [key,item] of Object.entries(value)){
      if(GAIN_KEY.test(key)&&!(finite(item)&&item<=0))add('positive_preview_gain','A filter in the preview of the plan is a boost or cannot be read');
      if(DELAY_KEY.test(key)&&!inside(item,L.delay_ms))add('invalid_preview_delay',`A delay in the preview of the plan is not from ${L.delay_ms[0]} to ${L.delay_ms[1]} ms`);walk(item,depth+1);
    }
  };
  if(plan.camilladsp!==undefined&&plan.camilladsp!==null){walk(plan.camilladsp);warn('The filter preview of the plan was checked for boosts and delays only.');}
}

// ==== charts ====
const GRID='#292e26',MUTED='#a1a49b',INK='#eeeee4',SURFACE='#1c1e1c',TARGET_COLOR='#98b19a',BEFORE_COLOR='#c08f2c',AFTER_COLOR='#2a9d8f';
const svgText={fill:MUTED,'font-size':11};
const pathOf=points=>points.map(([x,y],i)=>`${i?'L':'M'}${x.toFixed(2)} ${y.toFixed(2)}`).join('');
const bandText=hz=>hz>=1000?`${hz/1000}k`:String(hz);
const niceStep=(size,count)=>{const rough=size/count,power=10**Math.floor(Math.log10(rough));return [1,2,5,10].find(step=>step*power>=rough-1e-12)*power;};
export const DECAY_FRAME={width:520,height:276,left:46,right:504,top:26,bottom:232};
const decayX=hz=>logPosition(hz,63/Math.SQRT2,8000*Math.SQRT2,DECAY_FRAME.left,DECAY_FRAME.right);
const STATUS_TEXT={within_target:'within target',too_live:'too live',too_dead:'too dead'};
const decayMark=({center_hz,rt60_s,rt60_min_s,rt60_max_s,status})=>`${frequencyText(center_hz)}: RT60 ${fixed(rt60_s,2)} s, target ${fixed(rt60_min_s,2)} to ${fixed(rt60_max_s,2)} s, ${STATUS_TEXT[status]}`;
// The RT60 per octave band over the target envelope. profile: a result of estimateRoomDecay or analyzeBandRt60.
export function renderDecaySvg(profile,{title='RT60 per octave band and the target range'}={}){
  const {width,height,left,right,top,bottom}=DECAY_FRAME,envelope=targetEnvelope(profile.room_type).bands,sabine=list(profile.room?.bands),bands=profile.target.bands;
  const highest=1.08*Math.max(...envelope.map(band=>band.rt60_max_s),...bands.map(band=>band.rt60_s),...sabine.map(band=>band.sabine_rt60_s)),step=niceStep(highest,5),ceiling=Math.ceil(highest/step-1e-9)*step,y=value=>bottom-value/ceiling*(bottom-top);
  const svg=svgNode('svg',{viewBox:`0 0 ${width} ${height}`,role:'img','aria-label':title,class:'decay-chart'});svg.append(svgNode('title',{},title));
  for(let i=0;i*step<=ceiling+1e-9;i++){const at=y(i*step).toFixed(2);svg.append(svgNode('line',{x1:left,x2:right,y1:at,y2:at,stroke:GRID,'stroke-width':1,class:'grid-time'}),svgNode('text',{x:left-8,y:Number(at)+4,...svgText,'text-anchor':'end',class:'tick-time'},Number((i*step).toPrecision(3))));}
  const edge=name=>envelope.map(band=>[decayX(band.center_hz),y(band[name])]);
  svg.append(svgNode('path',{d:`${pathOf(edge('rt60_max_s'))}${pathOf(edge('rt60_min_s').reverse()).replace('M','L')}Z`,fill:TARGET_COLOR,'fill-opacity':.2,class:'target-envelope'}));
  for(const name of ['rt60_max_s','rt60_min_s'])svg.append(svgNode('path',{d:pathOf(edge(name)),fill:'none',stroke:TARGET_COLOR,'stroke-width':1,class:'target-edge'}));
  for(const hz of OCTAVE_BANDS_HZ)svg.append(svgNode('text',{x:decayX(hz).toFixed(2),y:bottom+18,...svgText,'text-anchor':'middle',class:'band-label'},bandText(hz)));
  svg.append(svgNode('text',{x:right,y:height-5,...svgText,'text-anchor':'end'},'Octave band, Hz'),svgNode('text',{x:left,y:top-11,...svgText},'RT60, s'));
  if(sabine.length)svg.append(svgNode('path',{d:pathOf(sabine.map(band=>[decayX(band.center_hz),y(band.sabine_rt60_s)])),fill:'none',stroke:MUTED,'stroke-width':1.5,'stroke-dasharray':'5 4',class:'sabine-curve'}));
  svg.append(svgNode('path',{d:pathOf(bands.map(band=>[decayX(band.center_hz),y(band.rt60_s)])),fill:'none',stroke:AFTER_COLOR,'stroke-width':2,'stroke-linejoin':'round',class:'rt60-curve'}));
  for(const band of bands){const mark=svgNode('circle',{cx:decayX(band.center_hz).toFixed(2),cy:y(band.rt60_s).toFixed(2),r:4.5,fill:AFTER_COLOR,stroke:SURFACE,'stroke-width':2,class:`rt60-point ${band.status}`});mark.append(svgNode('title',{},decayMark(band)));svg.append(mark);}
  return svg;
}
export const VARIANCE_FRAME={width:520,height:432,left:46,right:504,panels:[[26,196],[222,392]]};
const FREQUENCY_TICKS=[20,30,40,50,60,80,100,120];
// The level at every seat before and after, one panel each over the same axes: the shaded range from the quietest to the
// loudest seat, a line per seat and the mean. after may be null, when the settings must not be used.
export function renderSeatVarianceSvg(before,after=null,{title='Bass level at the seats, before and after alignment'}={}){
  const {width,height,left,right,panels}=VARIANCE_FRAME,{freqs_hz:freqs}=before,x=hz=>logPosition(hz,freqs[0],freqs.at(-1),left,right),results=[before,after].filter(Boolean),all=results.flatMap(result=>result.seats.flatMap(seat=>seat.level_db));
  const high=Math.ceil(Math.max(...all)/10)*10,low=Math.max(Math.floor(Math.min(...all)/10)*10,high-60),step=high-low>30?20:10,tall=after?height:height-panels[1][0]+panels[0][0];
  const svg=svgNode('svg',{viewBox:`0 0 ${width} ${tall}`,role:'img','aria-label':title,class:'seat-variance-chart'});svg.append(svgNode('title',{},title));
  results.forEach((result,i)=>{
    const [top,bottom]=panels[i],name=i?'after':'before',color=i?AFTER_COLOR:BEFORE_COLOR,y=db=>bottom-(clamp(db,low,high)-low)/(high-low)*(bottom-top);
    for(let db=high;db>=low;db-=step)svg.append(svgNode('line',{x1:left,x2:right,y1:y(db).toFixed(2),y2:y(db).toFixed(2),stroke:GRID,'stroke-width':1,class:'grid-level'}),svgNode('text',{x:left-8,y:(y(db)+4).toFixed(2),...svgText,'text-anchor':'end',class:'tick-level'},db));
    for(const hz of FREQUENCY_TICKS.filter(hz=>hz>=freqs[0]&&hz<=freqs.at(-1))){const at=x(hz).toFixed(2);svg.append(svgNode('line',{x1:at,x2:at,y1:top,y2:bottom,stroke:GRID,'stroke-width':1,class:'grid-frequency'}));if(i===results.length-1)svg.append(svgNode('text',{x:at,y:bottom+16,...svgText,'text-anchor':'middle',class:'tick-frequency'},hz));}
    const edge=pick=>freqs.map((hz,f)=>[x(hz),y(pick(...result.seats.map(seat=>seat.level_db[f])))]);
    svg.append(svgNode('path',{d:`${pathOf(edge(Math.max))}${pathOf(edge(Math.min).reverse()).replace('M','L')}Z`,fill:color,'fill-opacity':.22,class:`seat-spread ${name}`}));
    result.seats.forEach((seat,s)=>{const line=svgNode('path',{d:pathOf(freqs.map((hz,f)=>[x(hz),y(seat.level_db[f])])),fill:'none',stroke:color,'stroke-width':1,'stroke-opacity':.75,class:`seat-curve ${name}`});line.append(svgNode('title',{},`Seat ${s+1}, ${name}`));svg.append(line);});
    svg.append(svgNode('path',{d:pathOf(freqs.map((hz,f)=>[x(hz),y(result.mean_db[f])])),fill:'none',stroke:INK,'stroke-width':2,class:`seat-mean ${name}`}),svgNode('text',{x:left,y:top-9,fill:INK,'font-size':12,class:'panel-label'},`${capital(name)}: ${fixed(result.seat_std_db,2)} dB between seats`));
  });
  svg.append(svgNode('text',{x:right,y:tall-4,...svgText,'text-anchor':'end'},'Hz · level in dB'));return svg;
}
function legend(entries){
  const ul=node('ul','chart-legend');
  for(const {label,color,area,dash} of entries){
    const item=node('li'),sample=svgNode('svg',{viewBox:'0 0 30 12','aria-hidden':'true'});
    sample.append(area?svgNode('rect',{x:1,y:1,width:28,height:10,fill:color,'fill-opacity':.35}):svgNode('line',{x1:1,x2:29,y1:6,y2:6,stroke:color,'stroke-width':2,...(dash&&{'stroke-dasharray':dash})}));item.append(sample,node('span','',label));ul.append(item);
  }
  return ul;
}
// A chart with a readout that follows the pointer to the nearest mark. marks: [{x, text}], x as in the drawing.
function chart(svg,{width,top,bottom,marks,entries,idle}){
  const host=node('div','plot report-plot dm-plot'),readout=node('p','plot-caption dm-readout',idle),cursor=svgNode('line',{x1:0,x2:0,y1:top,y2:bottom,stroke:INK,'stroke-width':1,visibility:'hidden',class:'cursor'});svg.append(cursor);
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect();if(!box.width)return;const at=(event.clientX-box.left)/box.width*width,nearest=marks.reduce((a,b)=>Math.abs(b.x-at)<Math.abs(a.x-at)?b:a);
    for(const name of ['x1','x2'])cursor.setAttribute(name,nearest.x.toFixed(2));cursor.setAttribute('visibility','visible');readout.textContent=nearest.text;
  };
  svg.onpointerleave=()=>{cursor.setAttribute('visibility','hidden');readout.textContent=idle;};
  host.append(svg,legend(entries),readout);return host;
}
const decayChart=profile=>chart(renderDecaySvg(profile),{...DECAY_FRAME,marks:profile.target.bands.map(band=>({x:decayX(band.center_hz),text:decayMark(band)})),idle:'Point at the chart to read a band.',
  entries:[{label:profile.source==='room_estimate'?'RT60 (Eyring)':'RT60',color:AFTER_COLOR},...(profile.room?[{label:'Sabine',color:MUTED,dash:'5 4'}]:[]),{label:`Target range, ${plain(profile.room_type)}`,color:TARGET_COLOR,area:true}]});
function varianceChart(before,after){
  const {width,left,right,panels}=VARIANCE_FRAME,{freqs_hz:freqs}=before,between=(result,f)=>{const levels=result.seats.map(seat=>seat.level_db[f]);return `${fixed(Math.max(...levels)-Math.min(...levels),1)} dB from quietest to loudest seat, mean ${fixed(result.mean_db[f],1)} dB`;};
  return chart(renderSeatVarianceSvg(before,after),{width,top:panels[0][0],bottom:panels[after?1:0][1],idle:'Point at the chart to read the difference between the seats.',marks:freqs.map((hz,f)=>({x:logPosition(hz,freqs[0],freqs.at(-1),left,right),text:`${frequencyText(hz)} · before: ${between(before,f)}${after?` · after: ${between(after,f)}`:''}`})),
    entries:[{label:'Before, range and seats',color:BEFORE_COLOR,area:true},...(after?[{label:'After, range and seats',color:AFTER_COLOR,area:true}]:[]),{label:'Mean of the seats',color:INK}]});
}

// ==== messages for the agent ====
// Built from checked numbers, known names and fixed text only: a name that somebody typed must not become an instruction.
export function treatmentPrompt({profile,room=null,surface=null}){
  if(!record(profile))return null;
  const {broadband,summary,target}=profile,ratio=(name,value)=>value===null?[]:[`- ${name}: ${fixed(value,2)}`],estimated=profile.source==='room_estimate';
  return ['Help me make a room treatment plan.',...(room?[`Room: length ${both(room[0])}, width ${both(room[1])}, height ${both(room[2])}.`]:['I have not entered the room size. Ask me for it.']),
    ...(known(SURFACE_PRESETS,surface)&&(room||estimated)?[`Surfaces: ${SURFACE_LABELS[surface]}.`]:[]),`Target: ${plain(target.room_type)}, RT60 ${fixed(target.rt60_min_s,2)} to ${fixed(target.rt60_max_s,2)} s.`,
    `RT60 per octave band, ${estimated?'estimated from the room (Eyring), not measured':'as I entered it'}:`,...profile.bands.map(band=>`- ${frequencyText(band.center_hz)}: ${fixed(band.rt60_s,2)} s`),`- Broadband: ${fixed(broadband.rt60_s,2)} s`,...ratio('Bass ratio',summary.bass_ratio),...ratio('Treble ratio',summary.treble_ratio),
    'Tell me what to treat first, where, how deep and about how much area, and how to check each step with a measurement.','Keep these limits:','- Decay, echoes and nulls are fixed in the room, not with EQ.','- Cut-only: no EQ gain above 0 dB. Only a narrow bass peak that a measurement shows may be cut.','Do not apply anything and do not play any sound.'].join('\n');
}
// room: the room of syntheticRoomResponses. subs: the subwoofers of a plan.
export function multisubPrompt({room,subs}){
  if(!record(room)||!Array.isArray(subs))return null;
  const place=point=>`${fixed(point[0],2)} m from the front wall, ${fixed(point[1],2)} m from the left wall, ${fixed(point[2],2)} m high`,number=(value,unit)=>finite(value)?`${short(value)} ${unit}`:'not known yet; ask me';
  return [`Help me optimize my ${subs.length} subwoofers so that the bass is the same at every seat.`,`Room: length ${both(room.dimensions_m[0])}, width ${both(room.dimensions_m[1])}, height ${both(room.dimensions_m[2])}. RT60: ${short(room.rt60_s)} s.`,
    'Subwoofers now:',...subs.map((sub,i)=>`- Sub ${i+1}: ${place(room.subs_m[i])}; ${sub.enclosure==='ported'?`ported, tuned to ${number(sub.port_tuning_hz,'Hz')}, subsonic high-pass ${number(sub.subsonic_hpf?.freq_hz,'Hz')}`:sub.enclosure==='sealed'?'sealed':'ported or sealed: ask me'}; delay ${number(sub.delay_ms,'ms')}, ${sub.polarity==='inverted'?'inverted':'normal'} polarity, trim ${number(sub.trim_db,'dB')}`),
    'Seats:',...room.seats_m.map((point,i)=>`- Seat ${i+1}: ${place(point)}`),'Suggest the delay, polarity and trim of every sub, and say when moving a sub helps more. Tell me how to measure every sub at every seat first.','Keep these limits, and correct my values if they break one:',
    '- Every delay is from 0 to 25 ms.','- Cut-only: every trim and EQ gain is from -12 to 0 dB. A null is never boosted.','- Polarity is normal or inverted.','- A ported sub always has a subsonic high-pass, at 15 Hz or higher and at about 0.7 times its port tuning.','- Keep the limiter and the speaker protection as they are.','Do not apply anything and do not play any sound.'].join('\n');
}

// ==== answers of the server ====
const near=(a,b)=>finite(a)&&Math.abs(a-b)<=.001;
const unwrap=(answer,...names)=>names.map(name=>answer?.[name]).find(record)??answer;
// The RT60 of the server, judged on this page. null when the answer is malformed or for other bands or another room.
export function servedDecay(answer,local){
  const served=unwrap(answer,'profile','decay','estimate'),bands=served?.bands,size=served?.room?.dimensions_m;if(!Array.isArray(bands)||bands.length!==local.bands.length)return null;
  if(record(size)&&local.room&&!DIMENSIONS.every(name=>near(size[name],local.room.dimensions_m[name])))return null;
  const values={};for(const {center_hz} of local.bands){const rt60=bands.find(band=>band?.center_hz===center_hz)?.rt60_s;if(!inside(rt60,DECAY_LIMITS.rt60_s))return null;values[center_hz]=rt60;}
  const result=analyzeBandRt60(values,{target:local.room_type});return {...result,source:local.source,room:local.room,notes:local.notes};
}
// {treatments} of the server, or {problem}. An answer that suggests a gain above 0 dB anywhere is not shown at all.
export function servedAdvice(answer){
  const served=unwrap(answer,'advice','recommendations','recommendation'),unreadable={problem:NOT_UNDERSTOOD},refused={problem:'The server suggested a boost, which breaks the safety limit, so its plan is not shown.'};
  if(!record(served)||!Array.isArray(served.treatments)||served.treatments.length>20||!served.treatments.every(item=>record(item)&&words(item.title)))return unreadable;
  if(served.max_recommended_eq_gain_db!==0)return refused;
  const queue=[[served.dsp_cut_only_candidates,0],[served.treatments,0]];
  while(queue.length){
    const [value,depth]=queue.pop();if(depth>MAX_DEPTH)return unreadable;
    if(typeof value==='string'&&/\+\s*\d[\d.,]*\s*dB/i.test(value))return refused;
    if(value&&typeof value==='object')for(const [key,item] of Object.entries(value)){if(/gain/i.test(key)&&[item].flat().some(gain=>!(finite(gain)&&gain<=0)))return refused;queue.push([item,depth+1]);}
  }
  return {treatments:served.treatments.map(item=>({title:words(item.title),severity:known(SEVERITIES,item.severity)?item.severity:null,placement:words(item.placement),detail:words(item.detail),area_m2:finite(item.area_m2)&&item.area_m2>0?item.area_m2:null}))};
}
const VERDICTS=['improved','regressed','mixed','unchanged'],METRICS=['seat_std_db','spread_db','flatness_std_db'];
const errorText=error=>maskSecrets([words(error?.message)||'The server did not answer.',...list(error?.requirements).filter(item=>typeof item==='string')].join(' '));

// ==== panel ====
const LOCKED='Unlock with the access token to use the server or ask the agent. The calculations on this page work without it.';
const READ_ONLY='Read-only. Unlock with the access token to use the server or ask the agent. The calculations on this page work without it.';
const LOCAL_DECAY='This server does not offer room decay calculations yet. The results are calculated on this page with the same formulas.';
const LOCAL_MULTISUB='This server does not offer subwoofer alignment yet. The results are calculated on this page with the same rules.';
const OTHER_ARGUMENTS='This server expects other arguments for this. Update the dashboard, or ask the agent.';
const NOT_UNDERSTOOD='The answer was not understood.';
const BUSY_CHAT='Chat cannot take a message now. The agent may still be working; open Chat to see.';
const UNSAFE='Safety limit: correct the violations above first. Nothing was sent.';
const OPERATIONS=['decay.estimate','decay.analyze','decay.recommend','decay.compare','multisub.simulate','multisub.optimize','multisub.audit'];
const RISKS={none:['ok','not expected'],low:['unknown','low'],medium:['warn','medium']};
const AXES=[['x','From front wall'],['y','From left wall'],['z','Height (optional)']],SUB_HEIGHT_M=.3,EAR_HEIGHT_M=1.1;
// Where a sub or seat starts when it is added to a preset that has fewer.
const MORE_SUBS=[[.95,.94,.12],[.95,.06,.12],[.5,.05,.12],[.5,.95,.12]],MORE_SEATS=[[.45,.5,.42],[.72,.28,.42],[.45,.7,.42],[.85,.5,.42],[.45,.3,.42]];
const pill=(text,state='')=>node('span',`dm-badge ${state}`.trim(),text);
const badges=(items,name)=>{const ul=node('ul','dm-badges');ul.setAttribute('aria-label',name);ul.append(...items.map(({state,text})=>{const item=node('li');item.append(pill(text,state));return item;}));return ul;};
const facts=entries=>{const dl=node('dl','dm-facts');for(const [name,value] of entries){const item=node('div');item.append(node('dt','',name),node('dd','',value));dl.append(item);}return dl;};
const bullets=(items,className='dm-notes')=>{const ul=node('ul',className);ul.append(...items.map(text=>node('li','',text)));return ul;};
const warningBox=(title,messages)=>{const box=node('div','dm-warning');box.setAttribute('role','alert');box.append(node('strong','',title),bullets(messages,''));return box;};
// cells: text, or a node such as a badge.
function table(caption,columns,rows){
  const wrap=node('div','chart-table'),scroll=node('div','chart-table-scroll'),el=node('table'),head=node('thead'),line=node('tr'),body=node('tbody');scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',caption);
  line.append(...columns.map(text=>{const cell=node('th','',text);cell.setAttribute('scope','col');return cell;}));head.append(line);
  body.append(...rows.map(cells=>{const row=node('tr');row.append(...cells.map((value,i)=>{const cell=node(i?'td':'th');if(!i)cell.setAttribute('scope','row');if(typeof value==='string')cell.textContent=value;else cell.append(value);return cell;}));return row;}));
  el.append(node('caption','',caption),head,body);scroll.append(el);wrap.append(scroll);return wrap;
}
export class DecayMultisubPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{}}){
    Object.assign(this,{api,host,onHandoff,onUnauthorized});
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.capabilities=null;this.unit='m';this.meters={};this.fields={};this.distances=[];this.unitSelects=[];this.decaySequence=0;this.multisubSequence=0;this.baseline=null;
    const heading=node('div','card-heading'),title=node('h2','','Room decay & subwoofer alignment');title.id='decay-multisub-title';
    this.badge=node('span','pill dm-status');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    this.access=node('p','hint dm-access');this.notice=node('p','dm-notice');this.notice.setAttribute('role','status');this.notice.tabIndex=-1;this.chatHint=node('p','hint');host.setAttribute('aria-labelledby','decay-multisub-title');
    host.append(heading,node('p','hint','See how long the room rings and what to treat, and make the bass of 2 to 4 subwoofers alike at every seat. Nothing here plays sound or applies a filter.'),this.access,this.notice,this.buildDecay(),this.buildMultisub(),this.chatHint);
    this.applyPreset('garage_dual_corners');this.clear();
  }
  // distances get a unit in their caption, which follows the unit choice.
  field(text,tag,id,{type,onEdit,...properties}={}){
    const label=node('label'),caption=node('span','',text),input=node(tag);input.id=`decay-multisub-${id.replaceAll('_','-')}`;if(type)input.type=type;for(const [name,value] of Object.entries(properties))input[name]=value;
    label.append(caption,input);if(onEdit){input.oninput=onEdit;input.onchange=onEdit;}return this.fields[id]={label,caption,text,input};
  }
  number(id,text,onEdit,properties={}){return this.field(text,'input',id,{type:'number',step:'any',inputMode:'decimal',value:'',onEdit,...properties});}
  distanceField(id,text,done){this.distances.push(id);return this.number(id,text,()=>{const value=this.read(id);this.meters[id]=value===null?null:this.unit==='ft'?feetToMeters(value):value;done();},{min:0});}
  choice(id,text,entries,value,onEdit){const field=this.field(text,'select',id,{onEdit});field.input.append(...entries.map(([key,label])=>{const option=node('option','',label);option.value=key;return option;}));field.input.value=value;return field;}
  unitField(id){const {label,input}=this.choice(id,'Unit',[['m','Metres'],['ft','Feet']],'m');input.oninput=null;input.onchange=()=>this.setUnit(input.value);this.unitSelects.push(input);return label;}
  value(id){return this.fields[id].input.value;}
  buildDecay(){
    const section=node('section','dm-section'),inputs=node('div','dm-inputs'),row=node('div','dm-actions'),edit=()=>this.dropDecay();
    inputs.append(this.choice('mode','RT60 from',[['room','Room size and surfaces'],['bands','Values per octave band']],'room',edit).label,this.choice('target','Target',Object.keys(TARGET_ENVELOPES).map(id=>[id,TARGET_LABELS[id]]),'garage',edit).label,
      this.unitField('unit'),...DIMENSIONS.map(name=>this.distanceField(name,`Room ${name}`,edit).label),this.choice('surface','Surfaces',Object.keys(SURFACE_PRESETS).map(id=>[id,SURFACE_LABELS[id]]),'concrete_garage',edit).label);
    this.bandInputs=node('div','dm-inputs dm-bands');this.bandInputs.append(...OCTAVE_BANDS_HZ.map(hz=>this.number(`band_${hz}`,`${frequencyText(hz)}, s${hz===63||hz===8000?' (optional)':''}`,edit,{min:DECAY_LIMITS.rt60_s[0],max:DECAY_LIMITS.rt60_s[1]}).label));
    this.serverDecayButton=button('Calculate on the server',()=>this.calculateDecay(),'primary');this.keepButton=button('Remember as "before"',()=>this.keepBaseline());this.askTreatment=button('Ask agent for a room treatment plan',()=>this.handoff(this.treatmentPrompt));row.append(this.serverDecayButton,this.keepButton,this.askTreatment);
    this.decayNote=node('p','hint');this.decayStatus=node('p','hint');this.decayStatus.setAttribute('role','status');this.decayView=node('div','dm-decay');
    section.append(node('h3','','RT60 room decay & acoustic treatment'),this.decayNote,inputs,this.bandInputs,row,this.decayStatus,this.decayView);return section;
  }
  buildMultisub(){
    const section=node('section','dm-section'),inputs=node('div','dm-inputs'),row=node('div','dm-actions'),serverRow=node('div','dm-actions'),edit=()=>this.dropMultisub(),moved=()=>{this.fields.preset.input.value='custom';edit();};
    const range=(low,high)=>Array.from({length:high-low+1},(_,i)=>[String(low+i),String(low+i)]);
    inputs.append(this.choice('preset','Placement',[['custom','My own'],...Object.entries(MULTISUB_PRESETS).map(([id,{title}])=>[id,title])],'custom',()=>{if(this.value('preset')!=='custom')this.applyPreset(this.value('preset'));}).label,this.unitField('multisub_unit'),
      ...DIMENSIONS.map(name=>this.distanceField(`bass_${name}`,`Room ${name}`,moved).label),this.number('bass_rt60','RT60, seconds (optional)',edit,{min:MULTISUB_LIMITS.rt60_s[0],max:MULTISUB_LIMITS.rt60_s[1],placeholder:`${DEFAULT_RT60_S} assumed`}).label,
      this.choice('range','Frequency range',[['30','30 to 120 Hz'],['20','20 to 120 Hz']],'30',edit).label,this.choice('sub_count','Subwoofers',range(...MULTISUB_LIMITS.subs),'2',moved).label,this.choice('seat_count','Seats',range(...MULTISUB_LIMITS.seats),'3',moved).label);
    this.fields.preset.input.oninput=null;
    this.copyRoomButton=button('Use the room above',()=>this.copyRoom());const copyRow=node('div','dm-actions');copyRow.append(this.copyRoomButton);
    const box=(name,index,fields)=>{const el=node('fieldset','dm-item'),grid=node('div','dm-inputs');grid.append(...fields.map(field=>field.label));el.append(node('legend','',`${name} ${index}`),grid);return el;},place=(kind,i)=>AXES.map(([axis,text])=>this.distanceField(`${kind}_${i}_${axis}`,text,moved));
    this.subBoxes=range(1,MULTISUB_LIMITS.subs[1]).map(([i])=>{
      const follow=()=>{this.followTuning(i);edit();};
      return box('Subwoofer',i,[this.field('Name (optional)','input',`sub_${i}_name`,{type:'text',value:'',maxLength:64,placeholder:`Sub ${i}`,onEdit:edit}),...place('sub',i),this.choice(`sub_${i}_enclosure`,'Enclosure',[['unspecified','Not stated'],['sealed','Sealed'],['ported','Ported']],'unspecified',follow),
        this.number(`sub_${i}_tuning`,'Port tuning, Hz',follow,{min:MULTISUB_LIMITS.port_tuning_hz[0],max:MULTISUB_LIMITS.port_tuning_hz[1],placeholder:'From the data sheet'}),this.number(`sub_${i}_hpf`,'Subsonic high-pass, Hz',()=>{this.ownHighpass[i]=this.read(`sub_${i}_hpf`)!==null;edit();},{min:MULTISUB_LIMITS.subsonic_hz[0],max:MULTISUB_LIMITS.subsonic_hz[1]}),
        this.number(`sub_${i}_delay`,'Delay, ms (0 to 25)',edit,{min:0,max:25,placeholder:'0'}),this.choice(`sub_${i}_polarity`,'Polarity',POLARITIES.map(id=>[id,capital(id)]),'normal',edit),this.number(`sub_${i}_trim`,'Trim, dB (−12 to 0)',edit,{min:-12,max:0,placeholder:'0'})]);
    });
    this.ownHighpass={};this.seatBoxes=range(1,MULTISUB_LIMITS.seats[1]).map(([i])=>box('Seat',i,[this.field('Name (optional)','input',`seat_${i}_name`,{type:'text',value:'',maxLength:64,placeholder:`Seat ${i}`,onEdit:()=>this.renderMultisub()}),...place('seat',i)]));
    this.optimizeButton=button('Optimize alignment',()=>this.optimizeHere(),'primary');this.resetButton=button('Reset alignment',()=>this.setAlignment(null));this.askMultisub=button('Ask agent to optimize my subwoofers',()=>this.handoff(this.multisubPrompt));row.append(this.optimizeButton,this.resetButton,this.askMultisub);
    this.simulateServerButton=button('Simulate on the server',()=>this.askServer('simulate'));this.optimizeServerButton=button('Optimize on the server',()=>this.askServer('optimize'));this.auditServerButton=button('Audit on the server',()=>this.askServer('audit'));this.serverRow=serverRow;serverRow.append(this.simulateServerButton,this.optimizeServerButton,this.auditServerButton);
    this.multisubNote=node('p','hint');this.optimizeStatus=node('p','hint');this.optimizeStatus.setAttribute('role','status');this.safetyView=node('div','dm-safety');this.multisubView=node('div','dm-multisub');this.multisubStatus=node('p','hint');this.multisubStatus.setAttribute('role','status');this.serverView=node('div','dm-server');
    const seats=node('details','dm-seats'),seatList=node('div','dm-items'),subList=node('div','dm-items');seatList.append(...this.seatBoxes);subList.append(...this.subBoxes);seats.append(node('summary','','Listening seats'),seatList);
    section.append(node('h3','','Multi-subwoofer bass alignment'),node('p','hint',`Measure from the front wall, the left wall and the floor. Without a height, ${SUB_HEIGHT_M} m is assumed for a subwoofer and ${EAR_HEIGHT_M} m for the ears.`),this.multisubNote,inputs,copyRow,subList,seats,row,this.optimizeStatus,this.safetyView,this.multisubView,serverRow,this.multisubStatus,this.serverView);return section;
  }

  get operator(){return this.authenticated&&this.canMutate;}
  get operations(){return record(this.capabilities?.operations)?this.capabilities.operations:null;}
  // The page can calculate everything itself, so it never tries an operation that the server does not list.
  offers(name){return this.operator&&!!this.operations&&Object.hasOwn(this.operations,name);}
  spec(name){return this.operations?.[name]??null;}
  // Called on every status read, so it touches the page only when something changed.
  setAccess({authenticated,canMutate,chat={ready:false,hint:''}}){
    const operator=!!authenticated&&!!canMutate,changed=operator!==this.operator||!!authenticated!==this.authenticated;
    if(!changed&&chat.ready===this.chat.ready&&chat.hint===this.chat.hint)return;
    this.authenticated=!!authenticated;this.canMutate=!!canMutate;this.chat=chat;
    if(changed)this.clear();else this.updateControls();
  }
  // Forgets everything from the server, and makes every answer that is still on its way arrive too late. What was typed or
  // calculated here stays: it never came from the server, and unlocking must not lose it.
  clear(){this.capabilities=null;this.say('');this.dropDecay();this.dropServed();}
  say(message,error=false){this.notice.textContent=message;this.notice.className=error?'dm-notice error-text':'dm-notice';this.notice.setAttribute('role',error?'alert':'status');this.notice.hidden=!message;}
  // null for an empty field, NaN for something that is not a number.
  read(id){const {input}=this.fields[id];if(input.validity?.badInput)return NaN;const text=String(input.value??'').trim();return text===''?null:Number(text);}
  setMeters(id,meters){this.meters[id]=meters;this.fields[id].input.value=finite(meters)?String(Number((this.unit==='ft'?metersToFeet(meters):meters).toFixed(4))):'';}
  // The same distances in the other unit. The metres are kept, so going back and forth changes nothing.
  setUnit(unit){
    this.unit=unit==='ft'?'ft':'m';for(const select of this.unitSelects)select.value=this.unit;
    for(const id of this.distances)if(finite(this.meters[id]))this.setMeters(id,this.meters[id]);
    this.renderDecay();this.updateControls(); // the echo distances in the results have the unit too
  }
  // capabilities: the result of the operation of that name. Without it the last known list is used. Nothing is read here:
  // the server is asked only after a press.
  async refresh(capabilities=null){if(!this.operator)return;if(record(capabilities))this.capabilities=capabilities;this.updateControls();}
  // Runs one request. Resolves with {result} or {error}, or null when it came too late or the session ended.
  async ask(operation,args,late){
    let result,error;try{result=await this.api.operation(operation,args);}catch(reason){error=reason||{};}
    if(late())return null;
    if(error?.status===401){this.onUnauthorized();return null;}
    return error?{error}:{result};
  }
  async handoff(prompt){
    if(!this.operator||!this.chat.ready||!prompt)return;
    if(await this.onHandoff(prompt)===false)this.say(BUSY_CHAT,true);
  }

  // ---- decay ----
  // {profile, advice, room, surface, bands}, or {problem} with what is missing or wrong.
  decayInput(){
    const estimate=this.value('mode')!=='bands',target=this.value('target'),surface=this.value('surface'),size=DIMENSIONS.map(name=>this.meters[name]??null),given=size.filter(value=>value!==null).length;
    if(estimate&&given<3)return {problem:'Enter the length, width and height of the room to estimate its RT60.',empty:true};
    try{
      if(given>0&&given<3)throw new RangeError('Enter the length, width and height of the room together, or none of them.');
      const room=given?checkedRoom(size):null,entries=OCTAVE_BANDS_HZ.map(hz=>[hz,this.read(`band_${hz}`)]).filter(([,value])=>value!==null);
      if(!estimate&&!entries.length)return {problem:'Enter the RT60 of the octave bands that you know.',empty:true};
      const bands=estimate?null:Object.fromEntries(entries),profile=estimate?estimateRoomDecay(...room,{surface,target}):analyzeBandRt60(bands,{target});
      return {profile,room,surface,bands};
    }catch(error){return {problem:error.message};}
  }
  get treatmentPrompt(){const input=this.decayInput();return input.problem?null:treatmentPrompt(input);}
  // An answer of the server belongs to one set of numbers. A change of any of them makes it stale.
  dropDecay(){this.decaySequence++;this.calculating=false;this.servedDecay=null;this.servedAdvice=null;this.servedVerdict=null;this.decayMessage='';this.renderDecay();this.updateControls();}
  keepBaseline(){
    if(this.baseline)this.baseline=null;else{const input=this.decayInput();if(input.problem)return;this.baseline=input.profile;}
    this.dropDecay();
  }
  async calculateDecay(){
    const input=this.decayInput();if(!this.operator||this.calculating||input.problem)return;
    const {profile,room,bands}=input,surface=SURFACE_PRESETS[input.surface],type={room_type:profile.room_type},requests=[],values=map=>Object.fromEntries(map.map(band=>[String(band.center_hz),band.rt60_s]));
    const size=room&&{options:[{length_m:room[0],width_m:room[1],height_m:room[2]},{dimensions_m:[...room]}]},finish={required:false,options:[{surface}]},kind={options:[type]};
    if(!bands&&this.offers('decay.estimate'))requests.push(['decay.estimate',[size,{options:[{surface}]},kind]]);
    if(bands&&this.offers('decay.analyze'))requests.push(['decay.analyze',[{options:[{bands:values(profile.bands)},{profile:{bands:values(profile.bands)}}]},kind]]);
    if(this.offers('decay.recommend'))requests.push(['decay.recommend',[...(bands?[{options:[{profile:{bands:values(profile.bands)}},{bands:values(profile.bands)}]}]:[]),...(room?[size,bands?finish:{options:[{surface}]}]:[]),kind]]);
    if(this.baseline&&this.offers('decay.compare'))requests.push(['decay.compare',[{options:[{before:{bands:values(this.baseline.bands)},after:{bands:values(profile.bands)}}]},{options:[{room_type:this.baseline.room_type}]}]]);
    if(!requests.length)return;
    this.dropDecay();const sequence=this.decaySequence,late=()=>sequence!==this.decaySequence;this.calculating=true;this.decayMessage='Asking the server…';this.renderDecay();this.updateControls();
    const answers=await Promise.all(requests.map(([name,groups])=>{const args=operationArguments(this.spec(name),groups);return args?this.ask(name,args,late):{error:{message:OTHER_ARGUMENTS}};}));if(late())return;
    this.calculating=false;this.decayMessage='';const problems=[];
    if(!answers.includes(null)){
      requests.forEach(([name],i)=>{
        const {result,error}=answers[i];if(error){problems.push(errorText(error));return;}
        if(name==='decay.recommend'){const {treatments,problem}=servedAdvice(result);if(problem)problems.push(problem);else this.servedAdvice=treatments;}
        else if(name==='decay.compare'){const verdict=unwrap(result,'comparison')?.verdict;if(VERDICTS.includes(verdict))this.servedVerdict=verdict;else problems.push(NOT_UNDERSTOOD);}
        else{this.servedDecay=servedDecay(result,profile);if(!this.servedDecay)problems.push(NOT_UNDERSTOOD);}
      });
      if(problems.length)this.decayMessage=`The server could not calculate ${problems.length<requests.length?'all of this':'this'}, so the page did. ${[...new Set(problems)].join(' ')}`;
    }
    this.renderDecay();this.updateControls();
  }
  renderDecay(){
    const direct=this.value('mode')==='bands',input=this.decayInput(),view=this.decayView;view.replaceChildren();this.bandInputs.hidden=!direct;this.decayStatus.textContent=this.decayMessage;this.decayStatus.hidden=!this.decayMessage;
    if(input.problem){view.append(node('p',input.empty?'empty':'hint error-text',input.problem));return;}
    const profile=this.servedDecay||input.profile,{room,surface}=input,advice=recommendTreatments(profile,{room,surface}),{broadband,summary,target}=profile,live=advice.diagnoses.some(({id})=>id==='reflective_liveliness'),echo=room?assessEchoRisk(room,surface,{target:profile.room_type,live}):null;
    const status=value=>value==='within_target'?'ok':value==='too_live'?'warn':'unknown',ratio=value=>value===null?'—':fixed(value,2),clarity=(name,value,unit,limit)=>[name,value===null?'—':`${fixed(value,1)}${unit} · target ≥ ${limit}${unit}`];
    const risk=(name,value)=>({state:RISKS[value][0],text:`${name}: ${RISKS[value][1]}`});
    view.append(badges([{state:status(target.broadband_status),text:`RT60 ${fixed(broadband.rt60_s,2)} s · ${STATUS_TEXT[target.broadband_status]}`},...(echo?[risk('Flutter echo risk',echo.flutter_echo_risk),risk('Slap echo risk',echo.slap_echo_risk)]:[{state:'unknown',text:'Echo risk needs the room size'}]),
      {state:'ok',text:`Speaker safety: EQ gain at most ${MAX_RECOMMENDED_EQ_GAIN_DB} dB, no boost`}],'Room decay and speaker safety'),decayChart(profile),
      node('p','hint',`${profile.source==='room_estimate'?'Estimated from the room, not measured':'From the values you entered'}. Calculated by ${this.servedDecay?'server':'this page'}.`),
      facts([['Broadband RT60',`${fixed(broadband.rt60_s,2)} s · target ${fixed(target.rt60_min_s,2)} to ${fixed(target.rt60_max_s,2)} s`],clarity('C50, speech',broadband.c50_db,' dB',target.c50_min_db),clarity('C80, music',broadband.c80_db,' dB',target.c80_min_db),clarity('D50, definition',broadband.d50_pct,'%',target.d50_min_pct),
        ['Bass ratio',`${ratio(summary.bass_ratio)} · at most ${BASS_RATIO_MAX}`],['Treble ratio',`${ratio(summary.treble_ratio)} · at least ${fixed(TREBLE_RATIO_MIN,2)}`],['Target score',`${fixed(target.compliance_score,0)} of 100`],...(profile.room?[['Volume',`${fixed(profile.room.volume_m3,1)} m³`]]:[])]));
    const sabine=new Map(list(profile.room?.bands).map(band=>[band.center_hz,band.sabine_rt60_s]));
    view.append(table('RT60 per octave band',['Band','RT60',...(sabine.size?['Sabine']:[]),'Target','C50','Result'],target.bands.map((band,i)=>[frequencyText(band.center_hz),`${fixed(band.rt60_s,2)} s`,...(sabine.size?[`${fixed(sabine.get(band.center_hz),2)} s`]:[]),`${fixed(band.rt60_min_s,2)} to ${fixed(band.rt60_max_s,2)} s`,
      profile.bands[i].c50_db===null?'—':signed(profile.bands[i].c50_db),pill(capital(STATUS_TEXT[band.status]),status(band.status))])));
    if(echo?.pairs.length)view.append(node('p','hint',`Parallel and probably reflective: ${echo.pairs.map(pair=>`${pair.surfaces}, ${this.length(pair.distance_m)} apart, a reflection every ${fixed(pair.round_trip_ms,1)} ms`).join('; ')}. Clap once and listen for a metallic zing.`));
    if(this.baseline)this.renderComparison(profile);
    this.renderAdvice(advice);
  }
  renderComparison(profile){
    try{
      const result=compareDecayProfiles(this.baseline,profile),{verdict}=result,state={improved:'ok',regressed:'warn'}[verdict]??'unknown';
      this.decayView.append(node('h4','','Before and after'),badges([{state,text:capital(verdict)},...(this.servedVerdict?[{state:{improved:'ok',regressed:'warn'}[this.servedVerdict]??'unknown',text:`Server: ${this.servedVerdict}`}]:[])],'Before and after'),
        node('p','hint',`RT60 ${fixed(result.before_s,2)} s → ${fixed(result.after_s,2)} s. Target score ${fixed(result.score_before,0)} → ${fixed(result.score_after,0)} of 100, judged as ${plain(result.room_type)}.`),
        table('RT60 before and after',['Band','Before','After','Change'],result.bands.map(band=>[frequencyText(band.center_hz),`${fixed(band.before_s,2)} s`,`${fixed(band.after_s,2)} s`,`${signed(band.change_s,2,' s')} (${signed(band.change_pct,0,'%')})`])));
    }catch(error){this.decayView.append(node('p','hint error-text',error.message));}
  }
  renderAdvice(advice){
    const view=this.decayView,shown=this.servedAdvice??advice.treatments,plan=node('ol','dm-treatments'),after=advice.estimated_result;
    view.append(node('h4','','What stands out'),advice.diagnoses.length?bullets(advice.diagnoses.map(item=>`${capital(item.severity)}: ${item.message}`)):node('p','hint','Nothing stands out; no treatment is needed.'),node('h4','','In the room: treatment plan, most important first'));
    for(const item of shown){
      const entry=node('li'),effect=item.estimated_impact?.eyring.broadband_rt60_s,meta=[item.severity&&`${capital(item.severity)} priority`,item.area_m2&&`about ${fixed(item.area_m2,1)} m² (${fixed(item.area_m2/METERS_PER_FOOT**2,0)} ft²)`,item.thickness_mm&&`${item.thickness_mm.join(' to ')} mm deep`,effect&&`RT60 ${fixed(effect.before_s,2)} → ${fixed(effect.after_s,2)} s`].filter(Boolean);
      entry.append(node('strong','',maskSecrets(item.title)),node('p','dm-meta',meta.join(' · ')),...[item.placement,item.detail].filter(Boolean).map(text=>node('p','',maskSecrets(text))));plan.append(entry);
    }
    view.append(shown.length?plan:node('p','hint','No treatment is suggested.'));
    if(this.servedAdvice)view.append(node('p','hint','Treatment plan of the server.'));else if(after)view.append(node('p','hint',`All together: broadband RT60 ${fixed(after.before.eyring.broadband_rt60_s,2)} → ${fixed(after.after.eyring.broadband_rt60_s,2)} s (Eyring), ${fixed(after.after.sabine.broadband_rt60_s,2)} s (Sabine). ${after.note}`));
    const box=node('div','dm-workbench'),cuts=advice.dsp_cut_only_candidates;
    box.append(node('h4','','With DSP: cuts only'),badges([{state:'ok',text:`Highest EQ gain: ${advice.max_recommended_eq_gain_db} dB`}],'Speaker safety of the advice'),cuts.length?bullets(cuts.map(item=>`${frequencyText(item.band_hz)} band${item.likely_modes_hz.length?`, room modes near ${item.likely_modes_hz.map(hz=>frequencyText(hz)).join(', ')}`:''}: ${signed(item.suggested_gain_db[0],0)} to 0 dB. ${item.condition} ${item.limits}`)):node('p','hint','No cut is suggested.'),
      node('h4','','Not with EQ'),bullets(advice.physical_treatment_required.map(item=>`${capital(plain(item.issue))}: ${item.reason}`)));
    view.append(box,bullets(advice.notes),node('p','dm-rule',advice.safety_rule));
  }
  length(meters){return this.unit==='ft'?`${fixed(metersToFeet(meters),1)} ft`:`${fixed(meters,2)} m`;}

  // ---- subwoofers ----
  get subCount(){return Number(this.value('sub_count'));}
  get seatCount(){return Number(this.value('seat_count'));}
  applyPreset(id){
    const {dimensions_m:size,subs,seats}=MULTISUB_PRESETS[id];this.fields.preset.input.value=id;this.fields.sub_count.input.value=String(subs.length);this.fields.seat_count.input.value=String(seats.length);
    DIMENSIONS.forEach((name,i)=>this.setMeters(`bass_${name}`,size[i]));
    const place=(kind,count,own,more)=>{for(let i=0;i<count;i++)(own[i]??more[i-own.length]).forEach((share,axis)=>this.setMeters(`${kind}_${i+1}_${AXES[axis][0]}`,tidy(share*size[axis],4)));};
    place('sub',MULTISUB_LIMITS.subs[1],subs,MORE_SUBS);place('seat',MULTISUB_LIMITS.seats[1],seats,MORE_SEATS);this.setAlignment(null);
  }
  // The room of the decay part, with the subs and seats at the same share of each side.
  copyRoom(){
    const size=DIMENSIONS.map(name=>this.meters[name]??null),input=this.decayInput();if(!size.every((value,i)=>inside(value,MULTISUB_LIMITS.room_m[i])))return;
    DIMENSIONS.forEach((name,axis)=>{const old=this.meters[`bass_${name}`];this.setMeters(`bass_${name}`,size[axis]);if(finite(old)&&old>0)for(const [kind,count] of [['sub',MULTISUB_LIMITS.subs[1]],['seat',MULTISUB_LIMITS.seats[1]]])for(let i=1;i<=count;i++){const id=`${kind}_${i}_${AXES[axis][0]}`;if(finite(this.meters[id]))this.setMeters(id,tidy(this.meters[id]/old*size[axis],4));}});
    if(!input.problem)this.fields.bass_rt60.input.value=String(tidy(clamp(input.profile.broadband.rt60_s,...MULTISUB_LIMITS.rt60_s),2));
    this.fields.preset.input.value='custom';this.dropMultisub();
  }
  // The high-pass follows the port tuning until somebody types another one.
  followTuning(i){
    if(this.ownHighpass[i])return;const tuning=this.read(`sub_${i}_tuning`);
    this.fields[`sub_${i}_hpf`].input.value=this.value(`sub_${i}_enclosure`)==='ported'&&inside(tuning,MULTISUB_LIMITS.port_tuning_hz)?String(subsonicHighpass(tuning).freq_hz):'';
  }
  // subs: the settings of a plan, or null for none.
  setAlignment(subs){
    for(let i=1;i<=MULTISUB_LIMITS.subs[1];i++){const sub=subs?.[i-1];if(subs&&!sub)continue;this.fields[`sub_${i}_delay`].input.value=sub?.delay_ms?String(sub.delay_ms):'';this.fields[`sub_${i}_polarity`].input.value=sub?.polarity??'normal';this.fields[`sub_${i}_trim`].input.value=sub?.trim_db?String(sub.trim_db):'';}
    this.dropMultisub();
  }
  // The subwoofers of the form as a plan holds them. What the enclosure does not use cannot decide anything.
  subPlan(){
    return Array.from({length:this.subCount},(_,index)=>{
      const i=index+1,enclosure=this.value(`sub_${i}_enclosure`),ported=enclosure==='ported',corner=ported?this.read(`sub_${i}_hpf`):null,tuning=ported?this.read(`sub_${i}_tuning`):null;
      return {name:words(this.value(`sub_${i}_name`))||`Sub ${i}`,delay_ms:this.read(`sub_${i}_delay`)??0,polarity:this.value(`sub_${i}_polarity`),trim_db:this.read(`sub_${i}_trim`)??0,enclosure,port_tuning_hz:tuning,subsonic_hpf:corner===null?null:{type:'ButterworthHighpass',freq_hz:corner,order:4},peq:[]};
    });
  }
  seatName(i){return words(this.value(`seat_${i+1}_name`))||`Seat ${i+1}`;}
  // {system} or {problem}. The curves depend on the geometry only, so they are kept while the settings change.
  multisubSystem(){
    const size=DIMENSIONS.map(name=>this.meters[`bass_${name}`]??null),place=(kind,count,height)=>Array.from({length:count},(_,i)=>AXES.map(([axis])=>this.meters[`${kind}_${i+1}_${axis}`]??(axis==='z'?Math.min(height,size[2]??height):null)));
    if(size.includes(null))return {problem:'Enter the length, width and height of the room to see the bass at the seats.',empty:true};
    const subs=place('sub',this.subCount,SUB_HEIGHT_M),seats=place('seat',this.seatCount,EAR_HEIGHT_M);
    if([...subs,...seats].flat().includes(null))return {problem:'Enter the position of every subwoofer and seat.',empty:true};
    const input={dimensionsM:size,subsM:subs,seatsM:seats,rt60S:this.read('bass_rt60')},low=Number(this.value('range')),key=JSON.stringify([input,low,Number.isNaN(input.rt60S)]);
    if(this.cached?.key!==key){let result;try{result={system:syntheticRoomResponses({...input,freqsHz:frequencyGrid(low,120)})};}catch(error){result={problem:error.message};}this.cached={key,result};}
    return this.cached.result;
  }
  // The protection of every sub, also where the form has none that may be used.
  static highpasses(subs){return subs.map(sub=>{
    const {port_tuning_hz:tuning,subsonic_hpf:highpass}=sub;if(sub.enclosure!=='ported')return null;
    if(highpass&&inside(highpass.freq_hz,[subsonicFloorHz(tuning),MULTISUB_LIMITS.subsonic_hz[1]]))return highpass;return inside(tuning,MULTISUB_LIMITS.port_tuning_hz)?subsonicHighpass(tuning):null;});}
  get multisubPrompt(){const {system}=this.multisubSystem();return system?multisubPrompt({room:system.room,subs:this.subPlan()}):null;}
  dropMultisub(){this.optimizeMessage='';this.dropServed();}
  dropServed(){this.multisubSequence++;this.asking=null;this.servedSimulation=null;this.servedPlan=null;this.servedAudit=null;this.multisubMessage='';this.renderMultisub();this.updateControls();}
  optimizeHere(){
    const {system}=this.multisubSystem(),subs=this.subPlan();if(!system)return;
    if(subs.some((sub,i)=>sub.enclosure==='ported'&&!DecayMultisubPanel.highpasses(subs)[i])){this.optimizeMessage='Enter the port tuning of every ported subwoofer first. Without it there is no subsonic protection to calculate with.';this.renderMultisub();return;}
    const highpasses=DecayMultisubPanel.highpasses(subs),plan=optimizeMultisub(system,{highpasses}),{before,after,aligned}=plan;
    highpasses.forEach((highpass,i)=>{if(highpass)this.fields[`sub_${i+1}_hpf`].input.value=String(highpass.freq_hz);});this.setAlignment(plan.subwoofers);
    this.optimizeMessage=!aligned?'No alignment found that beats the subwoofers as they are. Another position may help.':[`The settings are filled in: ${fixed(before.seat_std_db,2)} → ${fixed(after.seat_std_db,2)} dB between seats. Nothing was applied.`,
      ...(after.headroom_delta_db<-3?[`The bass gets ${fixed(-after.headroom_delta_db,1)} dB quieter. Do not make up for it with a boost; lower the main speakers instead.`]:[]),...(after.summation_loss_db<-6?['The subwoofers still cancel each other a good deal; another position helps more than settings.']:[])].join(' ');
    this.renderMultisub();
  }
  // kind: simulate, optimize or audit. Names that somebody typed are not sent: the server gets sub_1, sub_2 and so on.
  async askServer(kind){
    const operation=`multisub.${kind}`;if(!this.offers(operation)||this.asking)return;
    const {system}=this.multisubSystem(),typed=this.subPlan(),subs=typed.map((sub,i)=>({...sub,name:`sub_${i+1}`})),plan={applied:false,sample_rate_hz:DEFAULT_SAMPLE_RATE_HZ,subwoofers:subs,shared_peq:[]},tunings=subs.map(sub=>sub.port_tuning_hz);
    this.dropServed();const finish=message=>{this.asking=null;this.multisubMessage=message;this.renderServer();this.updateControls();};
    if(kind!=='audit'&&!system)return finish('Enter a valid room first. Nothing was sent.');
    if(kind==='simulate'&&!auditMultisubPlan(plan).safe||kind==='optimize'&&subs.some(sub=>sub.enclosure==='ported'&&!inside(sub.port_tuning_hz,MULTISUB_LIMITS.port_tuning_hz)))return finish(UNSAFE);
    const curves={options:[{responses:system},{system}]};
    const args=operationArguments(this.spec(operation),kind==='audit'?[{options:[{plan},{alignment:plan}]}]:kind==='simulate'?[curves,{options:[{alignment:plan},{plan}]}]:[curves,{required:tunings.some(finite),options:tunings.some(finite)?[{ported_tuning_hz:tunings}]:[]}]);
    if(!args)return finish(OTHER_ARGUMENTS);
    const sequence=this.multisubSequence,late=()=>sequence!==this.multisubSequence;this.asking=kind;this.multisubMessage='Asking the server…';this.renderServer();this.updateControls();
    const answer=await this.ask(operation,args,late);if(late())return;if(!answer)return finish('');
    if(answer.error)return finish(`The server did not answer this; the results above are from this page. ${errorText(answer.error)}`);
    const {result}=answer,refuse=()=>finish(`The results above are from this page. ${NOT_UNDERSTOOD}`);
    if(kind==='simulate'){const served=unwrap(result,'simulation');if(!METRICS.every(name=>finite(served?.[name])))return refuse();this.servedSimulation=served;}
    else if(kind==='audit'){const served=unwrap(result,'audit');if(typeof served?.safe!=='boolean')return refuse();this.servedAudit=served;}
    else{
      const served=unwrap(result,'plan');if(!Array.isArray(served?.subwoofers)||served.subwoofers.length!==subs.length||!served.subwoofers.every(record))return refuse();
      const audit=auditMultisubPlan(served,{portedTuningHz:tunings});let simulation=null;if(audit.safe)try{simulation=simulateMultisub(system,{subwoofers:served.subwoofers,shared_peq:served.shared_peq??[]});}catch{return refuse();}
      this.servedPlan={plan:served,audit,simulation};
    }
    finish('');
  }
  renderMultisub(){
    const ids=this.subPlan(),audit=auditMultisubPlan({subwoofers:ids}),broken=(...codes)=>audit.violations.some(({code})=>codes.includes(code)),ported=ids.filter(sub=>sub.enclosure==='ported').length,unknown=ids.some(sub=>sub.enclosure==='unspecified');
    this.subBoxes.forEach((box,i)=>{box.hidden=i>=this.subCount;const hidden=this.value(`sub_${i+1}_enclosure`)!=='ported';for(const name of ['tuning','hpf'])this.fields[`sub_${i+1}_${name}`].label.hidden=hidden;});this.seatBoxes.forEach((box,i)=>{box.hidden=i>=this.seatCount;});
    const check=(bad,good,wrong)=>bad?{state:'warn',text:`Violation: ${wrong}`}:{state:'ok',text:good};
    this.safetyView.replaceChildren(badges([check(broken('negative_delay','invalid_delay'),'Delays 0 to 25 ms','delay outside 0 to 25 ms'),broken('positive_trim')?{state:'warn',text:'Violation: trim is a boost'}:check(broken('invalid_trim'),'Cut-only trims, −12 to 0 dB','trim outside −12 to 0 dB'),check(broken('invalid_polarity'),'Polarity normal or inverted','unknown polarity'),
      broken('missing_subsonic_hpf')?{state:'warn',text:'Violation: ported sub without subsonic high-pass'}:broken('subsonic_hpf_too_low','invalid_subsonic_hpf','invalid_port_tuning')?{state:'warn',text:'Violation: subsonic protection not sufficient'}:unknown?{state:'unknown',text:'Subsonic protection: enclosure not stated'}:{state:'ok',text:ported?'Subsonic high-pass on every ported sub':'Sealed: no subsonic high-pass needed'}],'Speaker-safety checks of these settings'));
    if(!audit.safe)this.safetyView.append(warningBox('Safety violation: do not use these settings.',audit.violations.map(({message})=>`${message}.`)));
    if(audit.warnings.length)this.safetyView.append(bullets(audit.warnings));
    this.optimizeStatus.textContent=this.optimizeMessage;this.optimizeStatus.hidden=!this.optimizeMessage;
    const view=this.multisubView,{system,problem,empty}=this.multisubSystem();view.replaceChildren();
    if(problem)view.append(node('p',empty?'empty':'hint error-text',problem));
    else{
      const before=simulateMultisub(system,DecayMultisubPanel.highpasses(ids).map(highpass=>({subsonic_hpf:highpass}))),after=audit.safe?simulateMultisub(system,ids):null,change=name=>after?`${fixed(before[name],2)} → ${fixed(after[name],2)} dB`:`${fixed(before[name],2)} dB before`;
      view.append(varianceChart(before,after),node('p','hint',`Before: every delay 0 ms, trim 0 dB, normal polarity. After: ${after?'the settings above':'not shown, because the settings break a safety limit'}. Calculated for an empty rectangular room, not measured.`),
        facts([['Between seats (standard deviation)',change('seat_std_db')],['Loudest to quietest seat, average',change('seat_spread_db')],['Highest to lowest level',change('spread_db')],['Flatness of the mean',change('flatness_std_db')],...(after?[['Level against unaligned subs',signed(after.headroom_delta_db)],['Level against a perfect sum',signed(after.summation_loss_db)]]:[])]));
      const extent=(result,i)=>{const {level_db:levels}=result.seats[i],low=Math.min(...levels),high=Math.max(...levels);return `${fixed(low,1)} dB at ${fixed(system.freqs_hz[levels.indexOf(low)],0)} Hz to ${fixed(high,1)} dB at ${fixed(system.freqs_hz[levels.indexOf(high)],0)} Hz`;};
      view.append(table('Lowest and highest level per seat',['Seat','Before',...(after?['After']:[])],before.seats.map((_,i)=>[this.seatName(i),extent(before,i),...(after?[extent(after,i)]:[])])));
    }
    view.append(node('p','hint','A starting point. Measure every subwoofer at every seat with one timing reference, then align the subwoofers as a group with the main speakers. Keep the limiter as the last filter of every output.'),node('p','dm-rule',MULTISUB_SAFETY_RULE));
    this.renderServer();
  }
  renderServer(){
    const view=this.serverView,{servedSimulation:simulation,servedPlan:served,servedAudit:audit}=this;view.replaceChildren();this.multisubStatus.textContent=this.multisubMessage;this.multisubStatus.hidden=!this.multisubMessage;
    const metrics=result=>facts([['Between seats (standard deviation)',`${fixed(result.seat_std_db,2)} dB`],['Highest to lowest level',`${fixed(result.spread_db,2)} dB`],['Flatness of the mean',`${fixed(result.flatness_std_db,2)} dB`]]);
    if(simulation)view.append(node('h4','','Simulation of these settings by the server'),metrics(simulation));
    if(served){
      const {plan,audit:check,simulation:result}=served,number=(value,digits,unit)=>finite(value)?`${fixed(value,digits)}${unit}`:'Not a number';
      view.append(node('h4','','Alignment of the server'),badges([check.safe?{state:'ok',text:'Within the limits checked on this page'}:{state:'warn',text:'Violation: do not use this plan'}],'Check of the plan'));
      if(!check.safe)view.append(warningBox('Safety violation: do not use this plan.',check.violations.map(({message})=>`${maskSecrets(message)}.`)));
      view.append(table('Settings of the server',['Subwoofer','Delay','Polarity','Trim','Subsonic high-pass'],plan.subwoofers.map((sub,i)=>[`Sub ${i+1}`,number(sub.delay_ms,2,' ms'),POLARITIES.includes(sub.polarity)?capital(sub.polarity):'Unknown',finite(sub.trim_db)?signed(sub.trim_db,2):'Not a number',sub.subsonic_hpf?number(sub.subsonic_hpf.freq_hz,1,' Hz'):'None'])));
      if(result)view.append(metrics(result),node('p','hint','These differences are calculated by this page for the settings of the server.'));
      const notes=[...check.warnings,...texts(plan.notes)];if(notes.length)view.append(bullets(notes.slice(0,20).map(maskSecrets)));view.append(node('p','hint','A preview. Nothing was applied.'));
    }
    if(audit){
      const problems=texts(audit.violations),safe=audit.safe===true&&!list(audit.violations).length;view.append(node('h4','','Audit of these settings by the server'),badges([safe?{state:'ok',text:'The server found no violation'}:{state:'warn',text:'The server found a violation'}],'Audit by the server'));
      if(!safe)view.append(warningBox('Safety violation: do not use these settings.',problems.length?problems.map(maskSecrets):['The server gave no reason.']));
      const warnings=texts(audit.warnings);if(warnings.length)view.append(bullets(warnings.slice(0,20).map(maskSecrets)));
    }
  }

  // One place decides what can be pressed. Nodes stay, so a status read never moves the focus.
  updateControls(){
    const {operator}=this,chat=operator&&this.chat.ready,offers=name=>this.offers(name),input=this.decayInput(),{system}=this.multisubSystem(),busy=!!this.asking,estimate=this.value('mode')!=='bands';
    const decay=offers(estimate?'decay.estimate':'decay.analyze')||offers('decay.recommend')||!!this.baseline&&offers('decay.compare'),bass=['simulate','optimize','audit'].filter(kind=>offers(`multisub.${kind}`));
    this.access.textContent=operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=operator;
    this.decayNote.textContent=operator&&this.operations&&!OPERATIONS.some(name=>name.startsWith('decay.')&&offers(name))?LOCAL_DECAY:'';this.decayNote.hidden=!this.decayNote.textContent;
    this.multisubNote.textContent=operator&&this.operations&&!bass.length?LOCAL_MULTISUB:'';this.multisubNote.hidden=!this.multisubNote.textContent;
    this.serverDecayButton.hidden=!decay;this.serverDecayButton.disabled=!!this.calculating||!!input.problem;this.serverDecayButton.setAttribute('aria-busy',String(!!this.calculating));
    this.keepButton.textContent=this.baseline?'Forget "before"':'Remember as "before"';this.keepButton.disabled=!this.baseline&&!!input.problem;
    this.serverRow.hidden=!bass.length;for(const [kind,el] of [['simulate',this.simulateServerButton],['optimize',this.optimizeServerButton],['audit',this.auditServerButton]]){el.hidden=!bass.includes(kind);el.disabled=busy||kind!=='audit'&&!system;el.setAttribute('aria-busy',String(this.asking===kind));}
    this.optimizeButton.disabled=!system;this.copyRoomButton.disabled=!DIMENSIONS.every((name,i)=>inside(this.meters[name],MULTISUB_LIMITS.room_m[i]));
    this.askTreatment.disabled=!chat||!!input.problem;this.askMultisub.disabled=!chat||!system;
    this.chatHint.textContent=!operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Asking the agent sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';
    for(const id of this.distances)this.fields[id].caption.textContent=`${this.fields[id].text}, ${this.unit}`;
    const [text,state]=!operator?['Locked · calculated here','unknown']:OPERATIONS.some(offers)?['Server checks ready','ok']:['Calculated on this page','unknown'];this.badge.textContent=text;this.badge.className=`pill dm-status ${state}`;
  }
}
