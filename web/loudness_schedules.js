// Cut-only loudness compensation with a safe SPL budget, and quiet hours with a sleep timer. The loudness part is calculated
// on this page with the rules of garage_audio/loudness_planner.py, the schedules with those of garage_audio/playback_schedules.py.
// Nothing here plays sound, applies a filter or raises a volume, and no gain above 0 dB is ever suggested. Server messages and
// results are untrusted, so every text goes into the page as textContent, never as markup.
import {signed,frequencyText,logPosition} from './acoustic.js';
import {operationArguments,maskSecrets} from './tuning_audit.js';
import {PLAY_CAP_MINUTES,BUILTIN_SCENES,validSceneId} from './scenes_routing.js';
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
const fixed=(value,digits)=>tidy(value,digits).toFixed(digits);
const short=value=>String(Number(value.toPrecision(6)));
const clamp=(value,low,high)=>Math.min(Math.max(value,low),high);
const inside=(value,[low,high])=>finite(value)&&value>=low&&value<=high;
const whole=(value,low,high)=>Number.isInteger(value)&&value>=low&&value<=high;
const plain=name=>String(name).replaceAll('_',' ');
const capital=text=>text.charAt(0).toUpperCase()+text.slice(1);
const sum=values=>values.reduce((total,value)=>total+value,0);
const known=(table,name)=>typeof name==='string'&&Object.hasOwn(table,name);
function within(value,name,limits,unit=''){
  if(!inside(value,limits))throw new RangeError(`${name} must be a number from ${limits[0]} to ${limits[1]}${unit}.`);
  return value;
}
function positive(value,name,high,unit){
  if(!(finite(value)&&value>0&&value<=high))throw new RangeError(`${name} must be a number above 0 and at most ${high}${unit}.`);
  return value;
}

// ==== ISO 226:2003 ====
// Table 1: frequency in Hz, exponent alpha_f, transfer L_U in dB, hearing threshold T_f in dB SPL.
export const ISO226_TABLE=[
  [20,.532,-31.6,78.5],[25,.506,-27.2,68.7],[31.5,.480,-23,59.5],[40,.455,-19.1,51.1],[50,.432,-15.9,44],[63,.409,-13,37.5],[80,.387,-10.3,31.5],[100,.367,-8.1,26.5],
  [125,.349,-6.2,22.1],[160,.330,-4.5,17.9],[200,.315,-3.1,14.4],[250,.301,-2,11.4],[315,.288,-1.1,8.6],[400,.276,-.4,6.2],[500,.267,0,4.4],[630,.259,.3,3],
  [800,.253,.5,2.2],[1000,.250,0,2.4],[1250,.246,-2.7,3.5],[1600,.244,-4.1,1.7],[2000,.243,-1,-1.3],[2500,.243,1.7,-4.2],[3150,.243,2.5,-6],[4000,.242,1.2,-5.4],
  [5000,.242,-2.1,-1.5],[6300,.245,-7.1,6],[8000,.254,-11.2,12.6],[10000,.271,-10.7,13.9],[12500,.301,-3.1,12.3]];
export const ISO226_FREQS_HZ=ISO226_TABLE.map(([hz])=>hz);
const REFERENCE_INDEX=ISO226_FREQS_HZ.indexOf(1000),HIGH_FREQ_PHON=80;
export const LOUDNESS_LIMITS={phon:[20,90],freq_hz:[20,12500],listening_spl_db:[45,85],reference_spl_db:[70,85],strength:[0,1],max_cut_db:[-24,0],sample_rate_hz:[44100,192000]};
export const DEFAULT_MAX_CUT_DB=-12,DEFAULT_SAMPLE_RATE_HZ=48000;
export const LISTENING_PRESETS={
  late_night:{description:'quiet listening while others sleep',listening_spl_db:55,reference_spl_db:80,strength:.75,target_avg_spl_db:55,crest_factor_db:14},
  garage_background:{description:'background music that leaves room for a conversation',listening_spl_db:65,reference_spl_db:80,strength:.6,target_avg_spl_db:65,crest_factor_db:12},
  focused_listening:{description:'sitting down to listen to dynamic recordings',listening_spl_db:75,reference_spl_db:83,strength:.75,target_avg_spl_db:75,crest_factor_db:15},
  workshop_moderate:{description:'music over light work, without power tools',listening_spl_db:78,reference_spl_db:83,strength:.5,target_avg_spl_db:78,crest_factor_db:10}};
export const LOUDNESS_SAFETY_RULE='Cuts only: no filter, limiter or volume above 0 dB. If the level is not reached, listen at a lower one; do not add gain.';
function tableSpl(index,phon){
  if(index===REFERENCE_INDEX)return phon; // the definition of the phon; the rounded constants would be 0.01 dB off
  const [,alpha,transfer,threshold]=ISO226_TABLE[index],loudness=4.47e-3*(10**(.025*phon)-1.15)+(.4*10**((threshold+transfer)/10-9))**alpha;
  return 10/alpha*Math.log10(loudness)-transfer+94;
}
// The level in dB SPL at which a pure tone sounds as loud as phon dB SPL at 1 kHz; linear in log frequency between the 29.
export function iso226SplAtPhon(freqHz,phon){
  within(freqHz,'The frequency',LOUDNESS_LIMITS.freq_hz,' Hz');within(phon,'The loudness level',LOUDNESS_LIMITS.phon,' phon');
  const at=ISO226_FREQS_HZ.indexOf(freqHz);if(at>=0)return tableSpl(at,phon);
  const above=ISO226_FREQS_HZ.findIndex(hz=>hz>freqHz),low=ISO226_FREQS_HZ[above-1],share=Math.log(freqHz/low)/Math.log(ISO226_FREQS_HZ[above]/low);
  return (1-share)*tableSpl(above-1,phon)+share*tableSpl(above,phon);
}

// ---- filters ----
const FILTER_FREQ_HZ=[20,20000],FILTER_Q_MIN=.5,SHELF_MAX_Q=.707,PEAKING_MAX_Q=4,MIN_FILTER_DB=.05;
const FIT_START=[['Highshelf',50,.4,.5],['Highshelf',200,.3,.5],['Peaking',1000,.1,.7],['Peaking',4000,.1,.7]],FIT_STEPS=[['freq_hz',.5],['gain_db',2],['q',.4]],FIT_MIN_STEP=.01,FIT_MAX_TRIALS=6000,FIT_POOR_DB=1;
const delaysOf=(freqs,rate)=>freqs.map(hz=>{const angle=-2*Math.PI*hz/rate;return [Math.cos(angle),Math.sin(angle)];});
// Magnitude in dB of one RBJ biquad, as CamillaDSP builds it from freq, gain and q.
function responseDb(band,delays,rate){
  const size=10**(band.gain_db/40),omega=2*Math.PI*band.freq_hz/rate,cosine=Math.cos(omega),alpha=Math.sin(omega)/(2*band.q);let b,a;
  if(band.type==='Peaking'){b=[1+alpha*size,-2*cosine,1-alpha*size];a=[1+alpha/size,-2*cosine,1-alpha/size];}
  else{ // the low shelf is the high shelf with the cosine mirrored
    const side=band.type==='Highshelf'?1:-1,up=size+1,down=(size-1)*side,root=2*Math.sqrt(size)*alpha;
    b=[size*(up+down*cosine+root),-2*size*(down+up*cosine),size*(up+down*cosine-root)];a=[up-down*cosine+root,2*(down-up*cosine),up-down*cosine-root];
  }
  const magnitude=([c0,c1,c2],re,im)=>{const x=c1+re*c2,y=im*c2;return Math.hypot(c0+re*x-im*y,re*y+im*x);};
  return delays.map(([re,im])=>20*Math.log10(magnitude(b,re,im)/magnitude(a,re,im)));
}
// The summed magnitude in dB of {type, freq_hz, gain_db, q} filters at some frequencies.
export function filtersResponseDb(filters,freqsHz,sampleRateHz=DEFAULT_SAMPLE_RATE_HZ){
  const delays=delaysOf(freqsHz,sampleRateHz),responses=filters.map(band=>responseDb(band,delays,sampleRateHz));
  return freqsHz.map((_,f)=>sum(responses.map(levels=>levels[f])));
}
// Two high shelves and two wide cuts, moved step by step until they follow the curve.
function fitFilters(curve,maxCut,rate){
  const deepest=Math.min(...curve);if(deepest>-MIN_FILTER_DB)return [];
  const delays=delaysOf(ISO226_FREQS_HZ,rate),bands=FIT_START.map(([type,freq_hz,share,q])=>({type,freq_hz,gain_db:share*deepest,q})),responses=bands.map(band=>responseDb(band,delays,rate));
  const moved=(band,field,step)=>{
    const limits={freq_hz:[FILTER_FREQ_HZ[0],16000],gain_db:[maxCut,0],q:[FILTER_Q_MIN,band.type==='Peaking'?PEAKING_MAX_Q:SHELF_MAX_Q]}[field];
    return {...band,[field]:clamp(field==='gain_db'?band[field]+step:band[field]*Math.exp(step),...limits)};
  };
  let best=Infinity,scale=1,trials=0;
  while(scale>FIT_MIN_STEP&&trials<FIT_MAX_TRIALS){
    let improved=false;
    for(let index=0;index<bands.length;index++){
      const left=curve.map((aim,f)=>aim-sum(responses.filter((_,i)=>i!==index).map(levels=>levels[f]))); // what this filter has to do
      for(const [field,step] of FIT_STEPS)for(const sign of [1,-1]){
        const band=moved(bands[index],field,sign*step*scale);if(band[field]===bands[index][field])continue; // already at a limit
        const response=responseDb(band,delays,rate),score=sum(response.map((level,f)=>(level-left[f])**2));trials++;
        if(score<best-1e-7){best=score;bands[index]=band;responses[index]=response;improved=true;}
      }
    }
    if(!improved)scale/=2;
  }
  return bands.map(band=>({type:band.type,freq_hz:tidy(band.freq_hz,1),gain_db:tidy(band.gain_db,2),q:tidy(band.q)})).filter(band=>band.gain_db<=-MIN_FILTER_DB).sort((a,b)=>a.freq_hz-b.freq_hz);
}
// The cuts that keep the tonal balance of the reference level at a lower listening level. The curve is moved down until its
// highest point is 0 dB, so the midrange gets quieter instead of the bass louder. {applied: false, curve_db, filters, ...}.
export function computeCutOnlyLoudnessCurve(listeningSplDb,{referenceSplDb=80,strength=.75,maxCutDb=DEFAULT_MAX_CUT_DB,sampleRateHz=DEFAULT_SAMPLE_RATE_HZ}={}){
  const L=LOUDNESS_LIMITS,listening=within(listeningSplDb,'The listening level',L.listening_spl_db,' dB'),reference=within(referenceSplDb,'The reference level',L.reference_spl_db,' dB'),maxCut=within(maxCutDb,'The largest cut',L.max_cut_db,' dB')+0,rate=within(sampleRateHz,'The sample rate',L.sample_rate_hz,' Hz'),notes=[];
  within(strength,'The strength',L.strength);if(!Number.isInteger(rate))throw new RangeError('The sample rate must be a whole number.');
  let curve=ISO226_TABLE.map(()=>0),limited=false;
  if(listening>=reference)notes.push('The listening level is not below the reference level, so there is nothing to compensate.');
  else if(strength===0||maxCut===0)notes.push(`${strength===0?'strength':'max_cut_db'} is 0, so nothing is compensated.`);
  else{
    const delta=ISO226_TABLE.map((_,index)=>strength*((tableSpl(index,listening)-listening)-(tableSpl(index,reference)-reference))),highest=Math.max(...delta);
    limited=Math.min(...delta)-highest<maxCut;curve=delta.map(value=>clamp(tidy(value-highest),maxCut,0));
  }
  const filters=fitFilters(curve,maxCut,rate),predicted=filtersResponseDb(filters,ISO226_FREQS_HZ,rate),fit=tidy(Math.sqrt(sum(predicted.map((value,f)=>(value-curve[f])**2))/curve.length)),lowest=Math.min(...curve);
  if(lowest<0){
    notes.push(`The midrange gets ${fixed(-curve[REFERENCE_INDEX],1)} dB quieter at 1 kHz. Turning the volume up by as much sends that much more bass to the amplifier and the woofers.`);
    if(limited)notes.push(`The full compensation is deeper than max_cut_db (${short(maxCut)} dB), so the upper bass gets less of it than the lowest.`);
    if(reference>HIGH_FREQ_PHON)notes.push(`Above 4 kHz, ISO 226 covers the contours only up to ${HIGH_FREQ_PHON} phon; the treble for a reference of ${short(reference)} dB is extrapolated.`);
    if(fit>FIT_POOR_DB)notes.push(`The filters follow the curve only roughly (${fixed(fit,1)} dB RMS).`);
  }
  if(filters.length)notes.push('Pipeline channels 0 and 1 are the left and right input; map them to your own system. Keep the protection limiter as the last filter of every output.');
  return {applied:false,listening_spl_db:listening,reference_spl_db:reference,strength,max_cut_db:maxCut,sample_rate_hz:rate,frequencies_hz:[...ISO226_FREQS_HZ],curve_db:curve,max_gain_db:Math.max(...curve),min_gain_db:lowest,level_change_1khz_db:curve[REFERENCE_INDEX],filters,predicted_db:predicted.map(value=>Math.min(0,tidy(value))),fit_rms_db:fit,notes};
}

// ==== SPL and headroom budget ====
export const BUDGET_LIMITS={sensitivity_db_1w1m:[70,115],amp_power_watts:100000,distance_m:1000,speaker_count:[1,2],boundary_gain_db:[0,3,6],crest_factor_db:[6,20],target_avg_spl_db:[40,120],pre_attenuation_db:[-60,0]};
export const LIMITER_STEPS=[[6,-1],[3,-2],[0,-3]],LIMITER_FLOOR_DBFS=-12;
const TIGHT_MARGIN_DB=3,LOUD_SPL_DB=85;
const powerDb=watts=>10*Math.log10(watts),wattsOf=level=>Number((10**(level/10)).toPrecision(4)),roundDown=value=>Math.floor(value*100)/100+0;
// Whether the system reaches a level at the seat, and with how much headroom. Powers are per speaker, and all speakers play.
// The rated power is the limit for peaks; thermalPowerLimitWatts (or null) is what one speaker takes continuously.
export function computeSplBudget({sensitivityDb=88,ampPowerWatts=100,distanceM=3,speakerCount=2,boundaryGainDb=0,crestFactorDb=12,targetAvgSplDb=78,thermalPowerLimitWatts=null,preAttenuationDb=0}={}){
  const L=BUDGET_LIMITS,sensitivity=within(sensitivityDb,'The sensitivity',L.sensitivity_db_1w1m,' dB'),amp=positive(ampPowerWatts,'The amplifier power',L.amp_power_watts,' W'),distance=positive(distanceM,'The distance',L.distance_m,' m');
  if(!L.speaker_count.includes(speakerCount))throw new RangeError('The number of speakers must be 1 or 2.');
  if(!L.boundary_gain_db.includes(boundaryGainDb))throw new RangeError('The boundary gain must be 0, 3 or 6 dB.');
  const crest=within(crestFactorDb,'The crest factor',L.crest_factor_db,' dB'),target=within(targetAvgSplDb,'The average level',L.target_avg_spl_db,' dB'),thermal=thermalPowerLimitWatts===null?null:positive(thermalPowerLimitWatts,'The thermal power rating',L.amp_power_watts,' W'),attenuation=within(preAttenuationDb,'The digital attenuation',L.pre_attenuation_db,' dB')+0;
  const distanceLoss=-20*Math.log10(distance),summing=powerDb(speakerCount),oneWatt=sensitivity+distanceLoss+summing+boundaryGainDb,continuous=thermal===null?amp:Math.min(amp,thermal),maxContinuous=oneWatt+powerDb(continuous),maxPeak=oneWatt+powerDb(amp),reachable=maxPeak+attenuation,targetPeak=target+crest;
  // Compared in dB and rounded, so that a target exactly at the limit is not a deficit by floating-point noise.
  const margin=tidy(reachable-targetPeak,9),ampMargin=tidy(maxPeak-targetPeak,9),thermalMargin=thermal===null?null:tidy(oneWatt+powerDb(thermal)-target,9),clipping=ampMargin<0||margin<0,overload=thermalMargin!==null&&thermalMargin<0,needed=Math.min(0,margin,thermalMargin??0);
  // The limiter gets stricter as the margin shrinks.
  const limiter=LIMITER_STEPS.find(([least])=>margin>=least)?.[1]??roundDown(Math.max(LIMITER_FLOOR_DBFS,LIMITER_STEPS.at(-1)[1]+margin));
  let trim=limiter-attenuation;if(thermal!==null)trim=Math.min(trim,powerDb(thermal)-powerDb(amp)+crest-attenuation);trim=Math.min(0,roundDown(trim));
  const guidance=[];
  if(clipping){
    guidance.push(`Clipping: the peaks are ${fixed(-margin,1)} dB above what the system reaches. Lower the target by at least ${fixed(-margin,1)} dB, sit closer, or use more sensitive speakers. Do not add gain.`);
    if(ampMargin>=0)guidance.push('The amplifier has the power; the digital attenuation before it uses up the margin.');
  }else if(margin<TIGHT_MARGIN_DB)guidance.push(`Only ${fixed(margin,1)} dB of headroom. More dynamic music than planned will reach the limiter.`);
  if(overload)guidance.push(`Thermal overload: the average power is ${fixed(-thermalMargin,1)} dB above the thermal limit of the speakers. Lower the target by at least ${fixed(-thermalMargin,1)} dB.`);
  if(needed<0)guidance.push(`Attenuate by ${fixed(-needed,1)} dB in total: an average of at most ${fixed(Math.floor((target+needed)*10)/10,1)} dB SPL.`);
  if(target>=LOUD_SPL_DB)guidance.push(`An average of ${short(target)} dB SPL can harm hearing within hours. Limit the time or the level.`);
  return {inputs:{sensitivity_db_1w1m:sensitivity,amp_power_watts:amp,distance_m:distance,speaker_count:speakerCount,boundary_gain_db:boundaryGainDb,crest_factor_db:crest,target_avg_spl_db:target,thermal_power_limit_watts:thermal,pre_attenuation_db:attenuation},
    distance_loss_db:tidy(distanceLoss),speaker_summing_db:tidy(summing),spl_1w_at_seat_db:tidy(oneWatt),continuous_power_limit_watts:continuous,max_continuous_spl_db:tidy(maxContinuous),max_peak_spl_db:tidy(maxPeak),reachable_peak_spl_db:tidy(reachable),target_peak_spl_db:tidy(targetPeak),
    required_avg_watts:wattsOf(target-oneWatt),required_peak_watts:wattsOf(targetPeak-oneWatt),headroom_margin_db:tidy(margin),thermal_margin_db:thermalMargin===null?null:tidy(thermalMargin),clipping_risk:clipping,thermal_overload_risk:overload,required_attenuation_db:tidy(needed),limiter_threshold_dbfs:limiter,safe_volume_trim_dbfs:trim,guidance};
}

// ==== quiet hours and sleep timer ====
export const DAYS=['mon','tue','wed','thu','fri','sat','sun'];
export const SCHEDULE_ACTIONS=['cap_and_scene','stop_playback'],TIMER_ACTIONS=['pause','stop'];
export const MAX_RULES=32,MAX_RULE_NAME=60,VOLUME_CEILING_PCT=[1,100],VOLUME_LIMIT_DB=[-90,0];
export const SLEEP_TIMER_MINUTES=[1,PLAY_CAP_MINUTES],SLEEP_TIMER_PRESETS=[15,30,60,120,240];
const HHMM=/^([01][0-9]|2[0-3]):[0-5][0-9]$/,RULE_ID=/^[a-z0-9][a-z0-9_-]{0,39}$/;
// Zero-width joiners belong to some scripts and emoji; every other invisible character is refused.
const HIDDEN=/(?![\u200c\u200d])[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\u{e0000}-\u{e007f}]/u;
// Why this is not a valid rule: [{field, message}], empty if it is one. The fields are those of playback_schedules.py and
// max_volume_db, the volume limit in dB, which is never above 0. Nothing is clamped.
export function scheduleProblems(rule){
  if(!record(rule))return [{field:'rule',message:'The rule could not be read.'}];
  const found=[],add=(field,message)=>found.push({field,message}),{id,name,enabled,days,start_hhmm:start,end_hhmm:end,max_volume_db:db=null,max_volume_pct:pct=null,scene_id:scene=null,action}=rule;
  if(typeof id!=='string'||!RULE_ID.test(id))add('id','The ID needs 1 to 40 lower-case letters, digits, "_" or "-", starting with a letter or digit.');
  if(typeof name!=='string'||!name.trim()||[...name].length>MAX_RULE_NAME)add('name',`Enter a name of 1 to ${MAX_RULE_NAME} characters.`);
  else if(HIDDEN.test(name))add('name','The name contains a control or invisible character.');
  if(typeof enabled!=='boolean')add('enabled','The rule must be on or off.');
  if(!Array.isArray(days)||!days.length||days.join()!==DAYS.filter(day=>days.includes(day)).join())add('days','Choose at least one day.');
  for(const [field,value,label] of [['start_hhmm',start,'start'],['end_hhmm',end,'end']])if(typeof value!=='string'||!HHMM.test(value))add(field,`Enter the ${label} as a time from 00:00 to 23:59 (HH:MM).`);
  if(start===end)add('end_hhmm','Start and end are equal: the window would be empty.');
  if(db!==null&&!inside(db,VOLUME_LIMIT_DB))add('max_volume_db',`The volume limit must be from ${VOLUME_LIMIT_DB[0]} to 0 dB. A boost above 0 dB is never allowed.`);
  if(pct!==null&&!whole(pct,...VOLUME_CEILING_PCT))add('max_volume_pct',`The player volume limit must be a whole number from ${VOLUME_CEILING_PCT[0]} to ${VOLUME_CEILING_PCT[1]} %.`);
  if(scene!==null&&!validSceneId(scene))add('scene_id','The scene must be the ID of a listening scene, such as late_night.');
  if(!SCHEDULE_ACTIONS.includes(action))add('action','The action must be a volume limit and scene, or stop playback.');
  return found;
}
// A free ID for a new rule, made of its name.
export function scheduleId(name,taken=[]){
  const base=words(name).normalize('NFKD').toLowerCase().replace(/\p{M}/gu,'').replace(/[^a-z0-9]+/g,'-').replace(/^-+/,'').slice(0,36).replace(/-+$/,'')||'quiet-hours';
  let id=base;for(let i=2;taken.includes(id);i++)id=`${base}-${i}`;return id;
}
const clockOf=date=>`${String(date.getHours()).padStart(2,'0')}:${String(date.getMinutes()).padStart(2,'0')}`;
// Whether the rule applies at this moment of the local clock. The start is included and the end is not. A window past
// midnight belongs to the day on which it starts.
export function isScheduleActive(rule,date){
  const clock=clockOf(date),{start_hhmm:start,end_hhmm:end,days}=rule,index=(date.getDay()+6)%7,today=days.includes(DAYS[index]),yesterday=days.includes(DAYS[(index+6)%7]);
  if(!rule.enabled)return false;
  return start<end?today&&start<=clock&&clock<end:today&&clock>=start||yesterday&&clock<end;
}
// Why a sleep timer cannot run for so long, or ''. The limit is the 4-hour play cap.
export function sleepTimerProblem(minutes){
  const [low,high]=SLEEP_TIMER_MINUTES,range=`Enter whole minutes from ${low} to ${high}.`;
  if(finite(minutes)&&minutes<=0)return `The sleep timer must be longer than 0 minutes. ${range}`;
  if(finite(minutes)&&minutes>high)return `The sleep timer cannot be longer than ${high} minutes: that is the 4-hour play cap. ${range}`;
  return whole(minutes,low,high)?'':range;
}
// startedAt: seconds since the epoch. Throws a RangeError for a duration that is not allowed.
export function createSleepTimer(minutes,{startedAt=Date.now()/1000,action='pause'}={}){
  const problem=sleepTimerProblem(minutes);if(problem)throw new RangeError(problem);
  if(!TIMER_ACTIONS.includes(action))throw new RangeError('The sleep timer can pause or stop.');
  return {duration_minutes:minutes,started_at:startedAt,expires_at:startedAt+minutes*60,action,reason:null};
}
// The timer with its state at now (seconds since the epoch), or null.
export function publicTimer(timer,now=Date.now()/1000){
  if(!timer)return null;
  const left=Math.min(timer.duration_minutes*60,Math.max(0,timer.expires_at-now)); // a clock that was set back must not make it longer
  return {...timer,active:left>0,expired:left<=0,remaining_seconds:tidy(left,1)};
}
// What the rules and the timer ask for at this moment. The lowest limit counts, a stop wins over a pause and over a scene,
// and of several scenes the one of the first rule counts.
export function evaluateSchedules({rules=[],sleep_timer:timer=null},date=new Date()){
  const active=rules.filter(rule=>isScheduleActive(rule,date)),state=publicTimer(timer,date.getTime()/1000),expired=!!state?.expired,stopping=active.filter(rule=>rule.action==='stop_playback').map(rule=>rule.id),scenes=active.filter(rule=>(rule.scene_id??null)!==null);
  const lowest=field=>{const levels=active.map(rule=>rule[field]??null).filter(value=>value!==null);return levels.length?Math.min(...levels):null;},db=lowest('max_volume_db'),pct=lowest('max_volume_pct'),used=scenes[0]?.scene_id??null;
  return {active_rules:active,sleep_timer:state,playback_action:stopping.length?'stop':expired?state.action:null,playback_sources:[...stopping,...(expired?['sleep_timer']:[])],
    volume_ceiling_db:db,volume_ceiling_pct:pct,volume_sources:active.filter(rule=>pct!==null&&rule.max_volume_pct===pct||db!==null&&rule.max_volume_db===db).map(rule=>rule.id),
    scene_id:used,scene_sources:scenes.slice(0,1).map(rule=>rule.id),scenes_not_used:[...new Set(scenes.map(rule=>rule.scene_id))].filter(id=>id!==used).sort()};
}

// ==== chart ====
const GRID='#292e26',MUTED='#a1a49b',INK='#eeeee4',CURVE_COLOR='#2a9d8f',FILTER_COLOR='#c08f2c',LIMIT_COLOR='#efa797';
const svgText={fill:MUTED,'font-size':11};
const pathOf=points=>points.map(([x,y],i)=>`${i?'L':'M'}${x.toFixed(2)} ${y.toFixed(2)}`).join('');
export const LOUDNESS_FRAME={width:520,height:280,left:46,right:504,top:30,bottom:236};
const FREQUENCY_TICKS=[20,50,100,200,500,1000,2000,5000,10000];
const loudnessX=hz=>logPosition(hz,...LOUDNESS_LIMITS.freq_hz,LOUDNESS_FRAME.left,LOUDNESS_FRAME.right);
// The grid step and the depth of the gain axis in dB.
function gainAxis({curve_db:curve,predicted_db:predicted}){const deepest=-Math.min(...curve,...predicted),step=deepest>12?6:deepest>6?3:2;return {step,floor:Math.max(6,Math.ceil(deepest/step-1e-9)*step)};}
const showsLimit=loudness=>loudness.max_cut_db<0&&-loudness.max_cut_db<=gainAxis(loudness).floor;
// The compensation curve and the response of its filters. The top of the axis is 0 dB: there is no room for a boost.
export function renderLoudnessSvg(loudness,{title='Cut-only loudness compensation, 20 Hz to 12.5 kHz'}={}){
  const {width,height,left,right,top,bottom}=LOUDNESS_FRAME,{frequencies_hz:freqs,curve_db:curve,predicted_db:predicted,max_cut_db:cap}=loudness;
  if(![...curve,...predicted].every(value=>finite(value)&&value<=0))throw new RangeError('A loudness curve above 0 dB is a boost and is not drawn.');
  const {step,floor}=gainAxis(loudness),y=db=>top-db/floor*(bottom-top);
  const svg=svgNode('svg',{viewBox:`0 0 ${width} ${height}`,role:'img','aria-label':title,class:'loudness-chart'});svg.append(svgNode('title',{},title));
  for(let db=0;db>=-floor;db-=step){const at=y(db).toFixed(2);svg.append(svgNode('line',{x1:left,x2:right,y1:at,y2:at,stroke:db?GRID:MUTED,'stroke-width':1,class:'grid-gain'}),svgNode('text',{x:left-8,y:Number(at)+4,...svgText,'text-anchor':'end',class:'tick-gain'},db?`−${-db}`:'0'));}
  for(const hz of FREQUENCY_TICKS){const at=loudnessX(hz).toFixed(2);svg.append(svgNode('line',{x1:at,x2:at,y1:top,y2:bottom,stroke:GRID,'stroke-width':1,class:'grid-frequency'}),svgNode('text',{x:at,y:bottom+18,...svgText,'text-anchor':'middle',class:'tick-frequency'},hz>=1000?`${hz/1000}k`:hz));}
  svg.append(svgNode('text',{x:left,y:top-12,...svgText},'Gain, dB (0 dB is the maximum)'),svgNode('text',{x:right,y:height-6,...svgText,'text-anchor':'end'},'Frequency, Hz'));
  if(showsLimit(loudness))svg.append(svgNode('line',{x1:left,x2:right,y1:y(cap).toFixed(2),y2:y(cap).toFixed(2),stroke:LIMIT_COLOR,'stroke-width':1,'stroke-dasharray':'2 4',class:'cut-limit'}));
  const line=(levels,attrs)=>svgNode('path',{d:pathOf(freqs.map((hz,f)=>[loudnessX(hz),y(levels[f])])),fill:'none','stroke-width':2,'stroke-linejoin':'round',...attrs});
  svg.append(line(predicted,{stroke:FILTER_COLOR,'stroke-dasharray':'5 4',class:'filter-curve'}),line(curve,{stroke:CURVE_COLOR,class:'loudness-curve'}));return svg;
}
function legend(entries){
  const ul=node('ul','chart-legend');
  for(const {label,color,dash} of entries){
    const item=node('li'),sample=svgNode('svg',{viewBox:'0 0 30 12','aria-hidden':'true'});
    sample.append(svgNode('line',{x1:1,x2:29,y1:6,y2:6,stroke:color,'stroke-width':2,...(dash&&{'stroke-dasharray':dash})}));item.append(sample,node('span','',label));ul.append(item);
  }
  return ul;
}
// A readout follows the pointer to the nearest frequency of the table.
function loudnessChart(loudness){
  const {width,top,bottom}=LOUDNESS_FRAME,{frequencies_hz:freqs,curve_db:curve,predicted_db:predicted,max_cut_db:cap}=loudness,idle='Point at the chart to read a frequency.';
  const svg=renderLoudnessSvg(loudness),host=node('div','plot report-plot ls-plot'),readout=node('p','plot-caption',idle),cursor=svgNode('line',{x1:0,x2:0,y1:top,y2:bottom,stroke:INK,'stroke-width':1,visibility:'hidden',class:'cursor'});svg.append(cursor);
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect();if(!box.width)return;const at=(event.clientX-box.left)/box.width*width,f=freqs.reduce((best,hz,i)=>Math.abs(loudnessX(hz)-at)<Math.abs(loudnessX(freqs[best])-at)?i:best,0);
    for(const name of ['x1','x2'])cursor.setAttribute(name,loudnessX(freqs[f]).toFixed(2));cursor.setAttribute('visibility','visible');readout.textContent=`${frequencyText(freqs[f])}: curve ${signed(curve[f])}, filters ${signed(predicted[f])}`;
  };
  svg.onpointerleave=()=>{cursor.setAttribute('visibility','hidden');readout.textContent=idle;};
  host.append(svg,legend([{label:'Loudness curve',color:CURVE_COLOR},{label:'Preview of the filters',color:FILTER_COLOR,dash:'5 4'},...(showsLimit(loudness)?[{label:`Largest cut, ${signed(cap,0)}`,color:LIMIT_COLOR,dash:'2 4'}]:[])]),readout);return host;
}

// ==== messages for the agent ====
// Built from checked numbers, known names and fixed text only: a name that somebody typed must not become an instruction.
export function loudnessPrompt({loudness,budget,preset=null}){
  if(!record(loudness)||!record(budget))return null;
  const {inputs}=budget;
  return ['Help me tune the sound for listening at a low volume.',...(known(LISTENING_PRESETS,preset)?[`Listening situation: ${plain(preset)}, ${LISTENING_PRESETS[preset].description}.`]:[]),
    `Listening level: ${short(loudness.listening_spl_db)} dB SPL. Balanced as at: ${short(loudness.reference_spl_db)} dB SPL. Strength: ${short(loudness.strength)}. Largest cut: ${short(loudness.max_cut_db)} dB.`,
    `System: ${inputs.speaker_count} speaker${inputs.speaker_count>1?'s':''}, ${short(inputs.sensitivity_db_1w1m)} dB (1 W, 1 m), ${short(inputs.amp_power_watts)} W each, ${short(inputs.distance_m)} m away, boundary gain ${inputs.boundary_gain_db} dB, crest factor ${short(inputs.crest_factor_db)} dB, thermal rating ${inputs.thermal_power_limit_watts===null?'not known':`${short(inputs.thermal_power_limit_watts)} W`}.`,
    `Calculated headroom: ${fixed(budget.headroom_margin_db,1)} dB. Limiter: at most ${short(budget.limiter_threshold_dbfs)} dBFS. Digital volume: at most ${short(budget.safe_volume_trim_dbfs)} dBFS.${budget.clipping_risk?' The peaks would clip.':''}${budget.thermal_overload_risk?' The speakers would be overloaded thermally.':''}`,
    ...(loudness.filters.length?['Filters calculated from ISO 226:2003 (a preview):',...loudness.filters.map(band=>`- ${band.type}, ${short(band.freq_hz)} Hz, ${short(band.gain_db)} dB, Q ${short(band.q)}`)]:['The calculated curve is flat: no filter is needed.']),
    'Compare this with my current configuration, say what you would change, and how to check it by ear and with a sound level meter.','Keep these limits:','- Cut-only: no EQ, shelf, limiter or volume above 0 dB. Never boost the bass; lower the rest instead.','- Keep the limiter as the last filter of every output, and the speaker protection as it is.','Show me the plan first. Do not apply anything and do not play any sound.'].join('\n');
}
const dayText=days=>days.length===7?'every day':days.map(capital).join(', ');
// rule: as in scheduleProblems; its name and ID are not used.
export function quietHoursPrompt(rule){
  if(!record(rule)||scheduleProblems(rule).some(({field})=>field!=='name'&&field!=='id'))return null;
  const {max_volume_db:db=null,max_volume_pct:pct=null,scene_id:scene=null,action}=rule;
  return ['Help me set up quiet hours.',`Window: ${rule.start_hhmm} to ${rule.end_hhmm}${rule.end_hhmm<rule.start_hhmm?' the next morning':''}, starting ${rule.days.length===7?'every day':`on ${dayText(rule.days)}`}.`,
    ...(action==='stop_playback'?['During the window: stop playback.']:[]),...(db===null?[]:[`Volume limit: ${short(db)} dB.`]),...(pct===null?[]:[`Player volume limit: ${pct} %.`]),
    ...(db!==null&&pct===null?['If the schedule takes a volume limit in percent only, ask me for the percentage. Do not convert it by guessing.']:[]),
    ...(scene===null?[]:[BUILTIN_SCENES.includes(scene)?`Listening scene: ${scene}.`:'I also want one of my own listening scenes. Ask me which one.']),
    'Read the existing rules first and tell me about any overlap. Say who has to evaluate the rules, because a stored rule does nothing by itself.','Keep these limits:','- A rule only lowers a volume. Never raise one, and never set a gain above 0 dB.',`- A sleep timer runs from 1 to ${PLAY_CAP_MINUTES} minutes. The 4-hour play cap is never extended.`,'- Keep the limiter and the speaker protection as they are.','Show me the rule and wait for my yes before you save it. Do not start playback.'].join('\n');
}

// ==== answers of the server ====
const unwrap=(answer,...names)=>names.map(name=>answer?.[name]).find(record)??answer;
const errorText=error=>maskSecrets([words(error?.message)||'The server did not answer.',...list(error?.requirements).filter(item=>typeof item==='string')].join(' '));
// A rule of the server with the field names of this page, or null when it is not a valid one.
export function servedRule(value){
  if(!record(value))return null;
  const rule={id:value.id,name:value.name,enabled:value.enabled??true,days:value.days==='all'?[...DAYS]:value.days,start_hhmm:value.start_hhmm??value.start_time,end_hhmm:value.end_hhmm??value.end_time,max_volume_db:value.max_volume_db??null,max_volume_pct:value.max_volume_pct??null,scene_id:value.scene_id??null,action:value.action??'cap_and_scene'};
  return scheduleProblems(rule).length?null:rule;
}
// A timer of the server on the clock of this browser: the two clocks may differ, the time left does not. Null when unreadable.
export function servedTimer(value,now=Date.now()/1000){
  if(!record(value)||sleepTimerProblem(value.duration_minutes)||!TIMER_ACTIONS.includes(value.action??'pause'))return null;
  const total=value.duration_minutes*60,left=finite(value.remaining_seconds)?value.remaining_seconds:finite(value.expires_at)?value.expires_at-now:null;
  return left===null?null:createSleepTimer(value.duration_minutes,{startedAt:now+clamp(left,0,total)-total,action:value.action??'pause'});
}
const localIso=date=>{const offset=-date.getTimezoneOffset(),size=Math.abs(offset),two=value=>String(value).padStart(2,'0');return `${date.getFullYear()}-${two(date.getMonth()+1)}-${two(date.getDate())}T${clockOf(date)}:${two(date.getSeconds())}${offset<0?'-':'+'}${two(Math.floor(size/60))}:${two(size%60)}`;};
const argumentNames=spec=>record(spec)?[...list(spec.required),...list(spec.optional),...Object.keys(record(spec.input_schema?.properties)?spec.input_schema.properties:{})]:[];
// {args, note} for schedule.upsert, or {problem}. There is no fixed conversion between dB and the percentage of a player, so a
// limit that the server cannot store is never guessed: without another limit, nothing is sent.
export function scheduleArguments(spec,rule){
  const names=argumentNames(spec),{max_volume_db:db,max_volume_pct:pct,scene_id:scene,days,start_hhmm,end_hhmm}=rule,takesDb=names.includes('max_volume_db'),takesPct=names.includes('max_volume_pct');
  if(db!==null&&!takesDb&&(pct===null||!takesPct))return {problem:'This server limits the volume in percent, not in dB. Enter a player volume limit in %, or empty the limit in dB. Nothing was sent.'};
  if(pct!==null&&!takesPct&&db===null)return {problem:'This server does not take a volume limit in percent. Enter one in dB. Nothing was sent.'};
  const args=operationArguments(spec,[{options:[{id:rule.id}]},{options:[{name:rule.name}]},{options:[{days}]},{options:[{start_hhmm,end_hhmm},{start_time:start_hhmm,end_time:end_hhmm}]},{required:!rule.enabled,options:[{enabled:rule.enabled}]},{required:rule.action!=='cap_and_scene',options:[{action:rule.action}]},
    ...(db!==null&&takesDb?[{options:[{max_volume_db:db}]}]:[]),...(pct!==null&&takesPct?[{options:[{max_volume_pct:pct}]}]:[]),...(scene===null?[]:[{options:[{scene_id:scene}]}])]);
  if(!args)return {problem:OTHER_ARGUMENTS};
  return {args,note:db!==null&&!takesDb?`The server stores the limit of ${pct} % only, not the one in dB.`:pct!==null&&!takesPct?`The server stores the limit of ${short(db)} dB only, not the one in percent.`:''};
}

// ==== panel ====
const LOCKED='Unlock with the access token to edit quiet hours, use the sleep timer or ask the agent. The loudness calculation works without it.';
const READ_ONLY='Read-only. Unlock with the access token to edit quiet hours, use the sleep timer or ask the agent. The loudness calculation works without it.';
const OTHER_ARGUMENTS='This server expects other arguments for this. Update the dashboard, or ask the agent.';
const NOT_UNDERSTOOD='The answer was not understood.';
const BUSY_CHAT='Chat cannot take a message now. The agent may still be working; open Chat to see.';
const PREVIEW_RULES='Preview mode: this server does not offer schedules here yet. Rules are kept in this page only, are gone after a reload, and change no sound.';
const PREVIEW_TIMER='Preview mode: this server does not offer the sleep timer here yet. The countdown runs in this page only and will not pause or stop the music.';
const ON_SERVER='Stored on the server. A stored rule or timer acts only when the server evaluates and applies it; this page never does that.';
const OPERATIONS=['schedule.list','schedule.upsert','schedule.delete','schedule.evaluate','sleep_timer.set','sleep_timer.status','sleep_timer.clear'];
const SHOWN_HZ=[20,31.5,63,125,250,500,1000,2000,4000,8000,12500];
const ACTION_LABELS={cap_and_scene:'Limit the volume, apply the scene',stop_playback:'Stop playback'};
const pill=(text,state='')=>node('span',`ls-badge ${state}`.trim(),text);
const badges=(items,name)=>{const ul=node('ul','ls-badges');ul.setAttribute('aria-label',name);ul.append(...items.map(({state,text})=>{const item=node('li');item.append(pill(text,state));return item;}));return ul;};
const facts=entries=>{const dl=node('dl','ls-facts');for(const [name,value] of entries){const item=node('div');item.append(node('dt','',name),node('dd','',value));dl.append(item);}return dl;};
const bullets=(items,className='ls-notes')=>{const ul=node('ul',className);ul.append(...items.map(text=>node('li','',text)));return ul;};
const warningBox=(title,messages)=>{const box=node('div','ls-warning');box.setAttribute('role','alert');box.append(node('strong','',title),bullets(messages,''));return box;};
function table(caption,columns,rows){
  const wrap=node('div','chart-table'),scroll=node('div','chart-table-scroll'),el=node('table'),head=node('thead'),line=node('tr'),body=node('tbody');scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',caption);
  line.append(...columns.map(text=>{const cell=node('th','',text);cell.setAttribute('scope','col');return cell;}));head.append(line);
  body.append(...rows.map(cells=>{const row=node('tr');row.append(...cells.map((value,i)=>{const cell=node(i?'td':'th','',value);if(!i)cell.setAttribute('scope','row');return cell;}));return row;}));
  el.append(node('caption','',caption),head,body);scroll.append(el);wrap.append(scroll);return wrap;
}
const watts=value=>`${short(Number(value.toPrecision(3)))} W`;
const timeLeft=seconds=>{const left=Math.ceil(seconds),two=value=>String(value).padStart(2,'0');return `${Math.floor(left/3600)}:${two(Math.floor(left%3600/60))}:${two(left%60)}`;};
const limitText=(db,pct)=>[db===null?'':`at most ${signed(db)}`,pct===null?'':`at most ${pct} %`].filter(Boolean).join(', ');
export class LoudnessSchedulesPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now. now(): the current Date.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{},now=()=>new Date()}){
    Object.assign(this,{api,host,onHandoff,onUnauthorized,now});
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.capabilities=null;this.fields={};this.sequence=0;this.epoch=0;this.preview={rules:[],timer:null};this.editing=null;this.ruleButtons=[];
    const heading=node('div','card-heading'),title=node('h2','','Loudness, headroom & quiet hours');title.id='loudness-schedules-title';
    this.badge=node('span','pill ls-status');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    this.access=node('p','hint ls-access');this.notice=node('p','ls-notice');this.notice.setAttribute('role','status');this.chatHint=node('p','hint');host.setAttribute('aria-labelledby','loudness-schedules-title');
    host.append(heading,node('p','hint','Keep the tonal balance at a low volume with cuts only, see how much headroom is left, and plan quiet hours. Nothing here plays sound, applies a filter or raises a volume.'),this.access,this.notice,this.buildLoudness(),this.buildSchedules(),this.buildTimer(),this.chatHint);
    this.applyPreset('garage_background');this.clear();
  }
  field(text,tag,id,{type,onEdit,...properties}={}){
    const label=node('label'),caption=node('span','',text),input=node(tag);input.id=`loudness-schedules-${id.replaceAll('_','-')}`;if(type)input.type=type;for(const [name,value] of Object.entries(properties))input[name]=value;
    label.append(caption,input);if(onEdit){input.oninput=onEdit;input.onchange=onEdit;}return this.fields[id]={label,caption,text,input};
  }
  number(id,text,onEdit,properties={}){return this.field(text,'input',id,{type:'number',step:'any',inputMode:'decimal',value:'',onEdit,...properties});}
  // min, max and step come before the value: a range input rounds its value to them.
  slider(id,text,[min,max],step,onEdit){return this.field(text,'input',id,{type:'range',min,max,step,onEdit});}
  choice(id,text,entries,value,onEdit){const field=this.field(text,'select',id,{onEdit});field.input.append(...entries.map(([key,label])=>{const option=node('option','',label);option.value=key;return option;}));field.input.value=value;return field;}
  checkbox(id,text,onEdit){const field=this.field(text,'input',id,{type:'checkbox',checked:true,onEdit});field.label.className='ls-check';return field;}
  value(id){return this.fields[id].input.value;}
  // null for an empty field, NaN for something that is not a number.
  read(id){const {input}=this.fields[id];if(input.validity?.badInput)return NaN;const text=String(input.value??'').trim();return text===''?null:Number(text);}
  buildLoudness(){
    const section=node('section','ls-section'),inputs=node('div','ls-inputs'),system=node('div','ls-inputs'),row=node('div','ls-actions'),L=LOUDNESS_LIMITS,B=BUDGET_LIMITS,edit=()=>this.renderLoudness(),own=()=>{this.fields.preset.input.value='custom';edit();};
    inputs.append(this.choice('preset','Listening situation',[...Object.keys(LISTENING_PRESETS).map(id=>[id,capital(plain(id))]),['custom','My own']],'garage_background',()=>{if(this.value('preset')!=='custom')this.applyPreset(this.value('preset'));else edit();}).label,
      this.slider('listening','Listening level',L.listening_spl_db,1,own).label,this.slider('reference','Reference level',L.reference_spl_db,1,own).label,this.slider('strength','Strength',L.strength,.05,own).label,
      this.number('max_cut','Largest cut, dB (−24 to 0)',edit,{min:L.max_cut_db[0],max:0,value:String(DEFAULT_MAX_CUT_DB)}).label);
    // A cut cannot be positive: 6 becomes 0, which means no compensation.
    this.fields.max_cut.input.onchange=()=>{if(this.read('max_cut')>0)this.fields.max_cut.input.value='0';edit();};
    system.append(this.number('sensitivity','Sensitivity, dB (1 W, 1 m)',edit,{min:B.sensitivity_db_1w1m[0],max:B.sensitivity_db_1w1m[1],value:'88'}).label,this.number('amp','Amplifier power per speaker, W',edit,{min:0,max:B.amp_power_watts,value:'100'}).label,this.number('distance','Distance to the seat, m',edit,{min:0,max:B.distance_m,value:'3'}).label,
      this.choice('speakers','Speakers',B.speaker_count.map(count=>[String(count),String(count)]),'2',edit).label,this.choice('boundary','Boundary gain',[['0','0 dB, free-standing'],['3','3 dB, near a wall'],['6','6 dB, in a corner']],'0',edit).label,
      this.number('crest','Crest factor, dB (6 to 20)',own,{min:B.crest_factor_db[0],max:B.crest_factor_db[1]}).label,this.number('thermal','Thermal rating per speaker, W (optional)',edit,{min:0,max:B.amp_power_watts,placeholder:'From the data sheet'}).label);
    this.askLoudness=button('Ask agent to tune low-volume loudness',()=>this.handoff(this.loudnessPrompt));row.append(this.askLoudness);
    this.presetNote=node('p','hint');this.loudnessView=node('div','ls-loudness');
    section.append(node('h3','','Cut-only loudness & safe headroom'),node('p','hint','At a low level the ear loses bass and treble (ISO 226:2003). This curve gives them back by lowering everything else.'),inputs,this.presetNote,node('h4','','Speakers and amplifier'),system,this.loudnessView,row);return section;
  }
  buildSchedules(){
    const section=node('section','ls-section'),inputs=node('div','ls-inputs'),days=node('fieldset','ls-days'),dayRow=node('div','ls-day-row'),row=node('div','ls-actions'),checkRow=node('div','ls-actions'),scenes=node('datalist'),edit=()=>this.editedRule();
    this.ruleSet=node('fieldset','ls-form');this.ruleLegend=node('legend','','New rule');scenes.id='loudness-schedules-scenes';scenes.append(...BUILTIN_SCENES.map(id=>{const option=node('option');option.value=id;return option;}));
    inputs.append(this.field('Name','input','rule_name',{type:'text',value:'',placeholder:'Weeknights',onEdit:edit}).label,this.field('Start','input','rule_start',{type:'time',onEdit:edit}).label,this.field('End (before the start: next morning)','input','rule_end',{type:'time',onEdit:edit}).label,
      this.number('rule_db','Volume limit, dB (0 or lower)',edit,{min:VOLUME_LIMIT_DB[0],max:0}).label,this.number('rule_pct','Player volume limit, % (optional)',edit,{step:1,inputMode:'numeric',min:VOLUME_CEILING_PCT[0],max:VOLUME_CEILING_PCT[1]}).label,
      this.field('Scene (optional)','input','rule_scene',{type:'text',value:'',placeholder:'late_night',onEdit:edit}).label,this.choice('rule_action','During the window',SCHEDULE_ACTIONS.map(id=>[id,ACTION_LABELS[id]]),'cap_and_scene',edit).label);
    this.fields.rule_scene.input.setAttribute('list',scenes.id);
    dayRow.append(...DAYS.map(day=>this.checkbox(`day_${day}`,capital(day),edit).label));days.append(node('legend','','Days on which the window starts'),dayRow);
    this.ruleSet.append(this.ruleLegend,inputs,days,this.checkbox('rule_enabled','The rule is on',edit).label,scenes);
    this.saveButton=button('Save rule',()=>this.saveRule(),'primary');this.newButton=button('Cancel editing',()=>{this.fillRule();this.ruleMessage('');});this.askQuiet=button('Ask agent to set up quiet hours',()=>this.handoff(this.quietPrompt));row.append(this.saveButton,this.newButton,this.askQuiet);
    this.rulesNote=node('p','ls-mode');this.ruleStatus=node('p','ls-message');this.rulesView=node('div','ls-rules');this.evaluateView=node('div','ls-evaluation');this.evaluateView.setAttribute('role','status');
    this.evaluateButton=button('Check what applies',()=>this.evaluate());checkRow.append(this.field('At (empty: now)','input','evaluate_at',{type:'datetime-local',value:'',onEdit:()=>this.dropEvaluation()}).label,this.evaluateButton);
    section.append(node('h3','','Quiet hours'),this.rulesNote,this.rulesView,this.ruleSet,row,this.ruleStatus,node('h4','','What applies when'),checkRow,this.evaluateView);this.fillRule();return section;
  }
  buildTimer(){
    const section=node('section','ls-section'),inputs=node('div','ls-inputs'),presets=node('div','ls-actions'),row=node('div','ls-actions'),[low,high]=SLEEP_TIMER_MINUTES,edit=()=>this.timerEdited();
    this.timerSet=node('fieldset','ls-form');this.timerSet.append(node('legend','','Pause or stop once, after a time'),inputs);
    inputs.append(this.number('timer_minutes',`Minutes (${low} to ${high})`,edit,{step:1,inputMode:'numeric',min:low,max:high,value:'30'}).label,this.choice('timer_action','Then',TIMER_ACTIONS.map(id=>[id,capital(id)]),'pause',edit).label);
    this.presetButtons=SLEEP_TIMER_PRESETS.map(minutes=>{const el=button(`${minutes}m`,()=>{this.fields.timer_minutes.input.value=String(minutes);this.timerEdited();});el.setAttribute('aria-label',`${minutes} minutes`);return el;});presets.append(...this.presetButtons);
    this.setTimerButton=button('Set sleep timer',()=>this.setTimer(),'primary');this.clearTimerButton=button('Clear sleep timer',()=>this.clearTimer());row.append(this.setTimerButton,this.clearTimerButton);
    this.timerNote=node('p','ls-mode');this.timerState=node('p','ls-timer');this.timerStatus=node('p','ls-message');
    section.append(node('h3','','Sleep timer'),this.timerNote,this.timerState,this.timerSet,presets,row,this.timerStatus,node('p','hint',`At most ${high} minutes: the 4-hour play cap, which a timer never extends.`));return section;
  }

  get operator(){return this.authenticated&&this.canMutate;}
  get operations(){return record(this.capabilities?.operations)?this.capabilities.operations:null;}
  // An operation that the server does not list is never tried.
  offers(name){return this.operator&&!!this.operations&&Object.hasOwn(this.operations,name);}
  spec(name){return this.operations?.[name]??null;}
  // Without a list of the server, the rules live in this page. The timer is separate: a server may have only one of them.
  get rulesOnServer(){return this.offers('schedule.list');}
  get timerOnServer(){return this.offers('sleep_timer.set')||this.offers('sleep_timer.status');}
  get rules(){return this.rulesOnServer?this.served?.rules??[]:this.preview.rules;}
  get timer(){return this.timerOnServer?this.served?.timer??null:this.preview.timer;}
  // Called on every status read, so it touches the page only when something changed.
  setAccess({authenticated,canMutate,chat={ready:false,hint:''}}){
    const operator=!!authenticated&&!!canMutate,changed=operator!==this.operator||!!authenticated!==this.authenticated;
    if(!changed&&chat.ready===this.chat.ready&&chat.hint===this.chat.hint)return;
    this.authenticated=!!authenticated;this.canMutate=!!canMutate;this.chat=chat;
    if(changed)this.clear();else this.updateControls();
  }
  // Forgets everything from the server, and makes every answer that is still on its way arrive too late. What was typed here
  // stays, except a rule of the server that was open for editing.
  clear(){
    if(this.editing&&this.served)this.fillRule();
    this.epoch++;this.sequence++;this.capabilities=null;this.served=null;this.pending=null;this.confirming=null;this.say('');this.ruleMessage('');this.timerMessage('');this.dropEvaluation();this.renderRules();this.tick();this.updateControls();
  }
  static show(el,message,error,className){el.textContent=message;el.className=error?`${className} error-text`:className;el.setAttribute('role',error?'alert':'status');el.hidden=!message;}
  say(message,error=false){LoudnessSchedulesPanel.show(this.notice,message,error,'ls-notice');}
  ruleMessage(message,error=false){LoudnessSchedulesPanel.show(this.ruleStatus,message,error,'ls-message');}
  timerMessage(message,error=false){LoudnessSchedulesPanel.show(this.timerStatus,message,error,'ls-message');}
  // capabilities: the result of the operation of that name. Without it the last known list is used.
  async refresh(capabilities=null){
    if(!this.operator)return;
    if(record(capabilities)){const before=this.rulesOnServer;this.capabilities=capabilities;if(before!==this.rulesOnServer){if(this.editing)this.fillRule();this.dropEvaluation();}}
    this.renderRules();this.tick();this.updateControls();await this.load();
  }
  // Runs one request. Resolves with {result} or {error}, or null when it came too late or the session ended.
  async ask(operation,args,late){
    let result,error;try{result=await this.api.operation(operation,args);}catch(reason){error=reason||{};}
    if(late())return null;
    if(error?.status===401){this.onUnauthorized();return null;}
    return error?{error}:{result};
  }
  async load(){
    const sequence=++this.sequence,late=()=>sequence!==this.sequence,wantsRules=this.rulesOnServer,wantsTimer=this.offers('sleep_timer.status');if(!wantsRules&&!wantsTimer)return;
    const [rules,timer]=await Promise.all([wantsRules?this.ask('schedule.list',{},late):{},wantsTimer?this.ask('sleep_timer.status',{},late):{}]);if(late()||!rules||!timer)return;
    const now=this.now().getTime()/1000,served={rules:null,taken:[],problem:'',timer:this.served?.timer??null,timerProblem:''};
    if(rules.error)served.problem=errorText(rules.error);
    else if(wantsRules){
      const answer=rules.result,raw=Array.isArray(answer)?answer:answer?.rules??answer?.schedules;
      if(!Array.isArray(raw))served.problem=NOT_UNDERSTOOD;
      else if(record(answer.schedules_error))served.problem=errorText(answer.schedules_error);
      else{const good=raw.map(servedRule);served.rules=good.filter(Boolean);served.taken=raw.map(rule=>rule?.id);const bad=good.length-served.rules.length;if(bad)served.problem=`${bad} ${bad===1?'rule':'rules'} of the server could not be read and ${bad===1?'is':'are'} not shown.`;}
    }
    if(timer.error)Object.assign(served,{timer:null,timerProblem:errorText(timer.error)});
    else{
      const answer=wantsTimer?timer.result:rules.result,raw=answer&&Object.hasOwn(answer,'sleep_timer')?answer.sleep_timer:wantsTimer?answer:undefined;
      if(raw!==undefined){
        const none=raw===null||record(raw)&&!('duration_minutes' in raw)&&raw.active===false;
        served.timer=none?null:servedTimer(raw,now);if(!none&&!served.timer)served.timerProblem=NOT_UNDERSTOOD;
      }
    }
    this.served=served;this.renderRules();this.tick();this.updateControls();
  }
  // One change at a time. Resolves with {result} or {error}, or null when the session ended or was locked meanwhile.
  async change(operation,args,key){
    const epoch=this.epoch;this.pending=key;this.updateControls();
    const answer=await this.ask(operation,args,()=>epoch!==this.epoch);if(epoch!==this.epoch)return null;
    this.pending=null;if(!answer){this.ruleMessage('');this.timerMessage('');}this.updateControls();return answer;
  }
  async handoff(prompt){
    if(!this.operator||!this.chat.ready||!prompt)return;
    if(await this.onHandoff(prompt)===false)this.say(BUSY_CHAT,true);
  }

  // ---- loudness ----
  applyPreset(id){
    const preset=LISTENING_PRESETS[id],set=(name,value)=>{this.fields[name].input.value=String(value);};this.fields.preset.input.value=id;
    set('listening',preset.listening_spl_db);set('reference',preset.reference_spl_db);set('strength',preset.strength);set('crest',preset.crest_factor_db);this.renderLoudness();
  }
  // {loudness, budget, preset} or {problem}. The budget is for the listening level, as every preset has it.
  loudnessInput(){
    const need=(id,name)=>{const value=this.read(id);if(value===null)throw new RangeError(`Enter ${name}.`);return value;};
    try{
      const listening=need('listening','the listening level'),cut=Math.min(0,need('max_cut','the largest cut')),options={referenceSplDb:need('reference','the reference level'),strength:need('strength','the strength'),maxCutDb:cut},key=JSON.stringify([listening,options]);
      if(this.cached?.key!==key)this.cached={key,loudness:computeCutOnlyLoudnessCurve(listening,options)};
      const budget=computeSplBudget({sensitivityDb:need('sensitivity','the sensitivity'),ampPowerWatts:need('amp','the amplifier power'),distanceM:need('distance','the distance'),speakerCount:need('speakers','the number of speakers'),boundaryGainDb:need('boundary','the boundary gain'),crestFactorDb:need('crest','the crest factor'),targetAvgSplDb:listening,thermalPowerLimitWatts:this.read('thermal')});
      return {loudness:this.cached.loudness,budget,preset:this.value('preset')};
    }catch(error){return {problem:error.message};}
  }
  get loudnessPrompt(){const input=this.loudnessInput();return input.problem?null:loudnessPrompt(input);}
  renderLoudness(){
    const view=this.loudnessView,preset=this.value('preset'),input=this.loudnessInput(),captions={listening:`${this.value('listening')} dB SPL`,reference:`${this.value('reference')} dB SPL`,strength:fixed(this.read('strength')??0,2)};
    for(const [id,text] of Object.entries(captions)){this.fields[id].caption.textContent=`${this.fields[id].text}: ${text}`;this.fields[id].input.setAttribute('aria-valuetext',text);}
    this.presetNote.textContent=known(LISTENING_PRESETS,preset)?`${capital(LISTENING_PRESETS[preset].description)}.`:'';this.presetNote.hidden=!this.presetNote.textContent;view.replaceChildren();this.updateControls();
    if(input.problem){view.append(node('p','hint error-text',input.problem));return;}
    const {loudness,budget}=input,{headroom_margin_db:margin,thermal_margin_db:thermal,clipping_risk:clipping,thermal_overload_risk:overload}=budget,change=loudness.level_change_1khz_db,alerts=[clipping&&'Clipping',overload&&'Thermal overload'].filter(Boolean);
    view.append(badges([{state:'ok',text:`Cut-only: highest gain ${short(loudness.max_gain_db)} dB`},clipping?{state:'warn',text:'Clipping: peaks above the amplifier limit'}:margin<TIGHT_MARGIN_DB?{state:'unknown',text:`Tight headroom: ${fixed(margin,1)} dB`}:{state:'ok',text:`Headroom ${fixed(margin,1)} dB`},
      thermal===null?{state:'unknown',text:'Thermal load not checked: no rating given'}:overload?{state:'warn',text:'Thermal overload of the speakers'}:{state:'ok',text:`Thermal margin ${fixed(thermal,1)} dB`}],'Speaker safety of these settings'));
    if(alerts.length)view.append(warningBox(`${alerts.join(' and ')}: do not play at this level.`,budget.guidance));
    view.append(loudnessChart(loudness),node('p','hint',loudness.min_gain_db<0?`Deepest cut ${signed(loudness.min_gain_db)}. The filters follow the curve within ${fixed(loudness.fit_rms_db,2)} dB RMS.`:'Flat: 0 dB at every frequency.'),
      node('h4','','Headroom at the seat'),facts([['Maximum continuous level',`${fixed(budget.max_continuous_spl_db,1)} dB SPL`],['Maximum peak level',`${fixed(budget.max_peak_spl_db,1)} dB SPL`],['Average power needed, per speaker',watts(budget.required_avg_watts)],['Peak power needed, per speaker',watts(budget.required_peak_watts)],['Headroom margin',signed(margin)],
        ['Limiter threshold, at most',`${signed(budget.limiter_threshold_dbfs,2,'')} dBFS`],['Digital volume, at most',`${signed(budget.safe_volume_trim_dbfs,2,'')} dBFS`]]));
    if(!clipping&&change<0&&margin+change<0)view.append(warningBox('The headroom does not cover the loudness cuts.',[`The cuts take ${fixed(-change,1)} dB at 1 kHz, more than the headroom of ${fixed(margin,1)} dB. Do not turn the volume up to make up for them.`]));
    const notes=[...(alerts.length?[]:budget.guidance),...loudness.notes];if(notes.length)view.append(bullets(notes));
    const details=node('details','ls-details');details.open=!!this.detailsOpen;details.ontoggle=()=>{this.detailsOpen=details.open;};details.append(node('summary','','Filters and values'));
    if(loudness.filters.length)details.append(table('Filters, a preview: nothing is applied',['Type','Frequency','Gain','Q'],loudness.filters.map(band=>[band.type,frequencyText(band.freq_hz),signed(band.gain_db,2),short(band.q)])));
    details.append(table('Loudness curve',['Frequency','Curve','Filters'],SHOWN_HZ.map(hz=>{const f=ISO226_FREQS_HZ.indexOf(hz);return [frequencyText(hz),signed(loudness.curve_db[f]),signed(loudness.predicted_db[f])];})));
    view.append(details,node('p','hint','The levels are calculated, not measured. Check them with a sound level meter, starting at a low volume.'),node('p','ls-rule',LOUDNESS_SAFETY_RULE));
  }

  // ---- quiet hours ----
  // rule: the one to edit, or null for a new one.
  fillRule(rule=null){
    const set=(id,value)=>{this.fields[id].input.value=value===null?'':String(value);};this.editing=rule?.id??null;this.confirming=null;
    set('rule_name',rule?.name??'');set('rule_start',rule?.start_hhmm??'22:00');set('rule_end',rule?.end_hhmm??'07:00');set('rule_db',rule?rule.max_volume_db:-30);set('rule_pct',rule?.max_volume_pct??null);set('rule_scene',rule?.scene_id??'');set('rule_action',rule?.action??'cap_and_scene');
    for(const day of DAYS)this.fields[`day_${day}`].input.checked=!rule||rule.days.includes(day);this.fields.rule_enabled.input.checked=rule?.enabled??true;
    this.ruleLegend.textContent=rule?`Edit “${rule.name}”`:'New rule';this.updateControls();
  }
  ruleInput(){
    const name=words(this.value('rule_name')),db=this.read('rule_db');
    return {id:this.editing??scheduleId(name,this.rulesOnServer?this.served?.taken:this.preview.rules.map(rule=>rule.id)),name,enabled:!!this.fields.rule_enabled.input.checked,days:DAYS.filter(day=>this.fields[`day_${day}`].input.checked),start_hhmm:this.value('rule_start'),end_hhmm:this.value('rule_end'),max_volume_db:db===null?null:db+0,max_volume_pct:this.read('rule_pct'),scene_id:words(this.value('rule_scene'))||null,action:this.value('rule_action')};
  }
  get quietPrompt(){return quietHoursPrompt(this.ruleInput());}
  editedRule(){this.confirming=null;this.ruleMessage('');this.updateControls();}
  async saveRule(){
    if(!this.operator||this.pending)return;
    const rule=this.ruleInput(),problems=scheduleProblems(rule),isNew=!this.rules.some(({id})=>id===rule.id);
    if(problems.length)return this.ruleMessage(`${problems.map(({message})=>message).join(' ')} Nothing was saved.`,true);
    if(isNew&&this.rules.length>=MAX_RULES)return this.ruleMessage(`There can be at most ${MAX_RULES} rules. Delete one first.`,true);
    const idle=rule.max_volume_db===null&&rule.max_volume_pct===null&&rule.scene_id===null&&rule.action==='cap_and_scene'?' It has no effect yet: it has no volume limit, no scene and does not stop playback.':'';
    if(!this.rulesOnServer){
      this.preview.rules=isNew?[...this.preview.rules,rule]:this.preview.rules.map(old=>old.id===rule.id?rule:old);
      this.fillRule();this.dropEvaluation();this.renderRules();this.updateControls();this.ruleMessage(`“${rule.name}” is kept in this page as a preview. Nothing was sent.${idle}`);return;
    }
    if(!this.offers('schedule.upsert')||!this.served?.rules)return;
    const {args,problem,note}=scheduleArguments(this.spec('schedule.upsert'),rule);if(problem)return this.ruleMessage(problem,true);
    this.ruleMessage('Saving…');const answer=await this.change('schedule.upsert',args,'save');if(!answer)return;
    const saved=!answer.error&&record(answer.result)&&answer.result.saved!==false;
    if(saved){this.fillRule();this.ruleMessage([`“${rule.name}” is saved.${idle}`,note,...texts(answer.result.notes).slice(0,5).map(maskSecrets)].filter(Boolean).join(' '));}
    else this.ruleMessage(`The rule was not confirmed as saved. ${answer.error?errorText(answer.error):NOT_UNDERSTOOD}`,true);
    this.dropEvaluation();await this.load();
  }
  // The first press asks, the second one deletes.
  async deleteRule(rule){
    if(!this.operator||this.pending)return;
    if(this.confirming!==rule.id){this.confirming=rule.id;this.updateControls();return;}
    this.confirming=null;const forget=()=>{if(this.editing===rule.id)this.fillRule();this.dropEvaluation();};
    if(!this.rulesOnServer){this.preview.rules=this.preview.rules.filter(({id})=>id!==rule.id);forget();this.renderRules();this.updateControls();this.ruleMessage(`“${rule.name}” is removed from the preview.`);return;}
    if(!this.offers('schedule.delete'))return;
    const args=operationArguments(this.spec('schedule.delete'),[{options:[{id:rule.id},{rule_id:rule.id},{schedule_id:rule.id}]}]);if(!args){this.updateControls();return this.ruleMessage(OTHER_ARGUMENTS,true);}
    this.ruleMessage('Deleting…');const answer=await this.change('schedule.delete',args,'delete');if(!answer)return;
    if(answer.error||answer.result?.deleted===false)this.ruleMessage(`The rule was not confirmed as deleted. ${answer.error?errorText(answer.error):''}`.trim(),true);else{forget();this.ruleMessage(`“${rule.name}” is deleted.`);}
    await this.load();
  }
  // The nodes are replaced only when the rules changed, so a status read never moves the focus.
  renderRules(){
    const {rules,operator}=this,problem=this.rulesOnServer?this.served?.problem??'':'',empty=!operator&&!rules.length?'Unlock to read the quiet hours.':this.rulesOnServer&&!this.served?'Reading the rules…':problem&&!this.served?.rules?'':'No quiet hours yet.',key=JSON.stringify([rules,problem,empty]);
    if(key===this.shownRules)return;this.shownRules=key;this.ruleButtons=[];this.rulesView.replaceChildren();
    if(problem)this.rulesView.append(node('p','hint error-text',problem));
    if(!rules.length){if(empty)this.rulesView.append(node('p','empty',empty));return;}
    const ul=node('ul','ls-rule-list');
    for(const rule of rules){
      const item=node('li'),head=node('div','ls-rule-head'),actions=node('div','ls-rule-actions'),editButton=button('Edit',()=>{this.fillRule(rule);this.ruleMessage('');this.fields.rule_name.input.focus?.();}),deleteButton=button('Delete',()=>this.deleteRule(rule));
      editButton.setAttribute('aria-label',`Edit ${rule.name}`);head.append(node('strong','',rule.name),pill(rule.enabled?'On':'Off',rule.enabled?'ok':''));actions.append(editButton,deleteButton);
      item.append(head,node('p','',`${rule.start_hhmm} to ${rule.end_hhmm}${rule.end_hhmm<rule.start_hhmm?' the next morning':''} · ${dayText(rule.days)}`),node('p','ls-meta',[limitText(rule.max_volume_db,rule.max_volume_pct),rule.scene_id&&`scene ${rule.scene_id}`,rule.action==='stop_playback'&&'stops playback'].filter(Boolean).join(' · ')||'No effect'),actions);
      ul.append(item);this.ruleButtons.push({rule,editButton,deleteButton});
    }
    this.rulesView.append(ul);
  }
  dropEvaluation(){this.evaluation=(this.evaluation??0)+1;this.evaluateView.replaceChildren();}
  async evaluate(){
    if(!this.operator||this.pending)return;
    const text=this.value('evaluate_at'),date=text?new Date(text):this.now(),wrong=message=>this.evaluateView.append(node('p','hint error-text',message));this.dropEvaluation();
    if(Number.isNaN(date.getTime()))return wrong('Enter a valid date and time.');
    const {rules,timer}=this,local=()=>({...evaluateSchedules({rules,sleep_timer:timer},date),source:this.rulesOnServer?'Calculated by this page from the rules of the server, with the clock of this browser.':'Preview: calculated by this page, with the clock of this browser. No sound was changed.'});
    if(!this.rulesOnServer||!this.offers('schedule.evaluate')){if(this.rulesOnServer&&!this.served?.rules)return wrong('The rules of the server are not known.');return this.renderEvaluation(local(),date);}
    // Always a dry run. Without a chosen time the server uses its own clock.
    const args=operationArguments(this.spec('schedule.evaluate'),[...(text?[{options:[{now:localIso(date)},{at:localIso(date)}]}]:[]),{required:false,options:[{apply:false}]}]);if(!args)return wrong(OTHER_ARGUMENTS);
    const evaluation=this.evaluation,answer=await this.change('schedule.evaluate',args,'evaluate');if(!answer||evaluation!==this.evaluation)return;
    const {error,result}=answer;if(error)return wrong(`The server did not evaluate the rules. ${errorText(error)}`);
    const db=result?.volume_ceiling_db??null,pct=result?.volume_ceiling_pct??null;
    if(!Array.isArray(result?.active_rules)||db!==null&&!inside(db,VOLUME_LIMIT_DB)||pct!==null&&!inside(pct,[0,100]))return wrong(NOT_UNDERSTOOD);
    this.renderEvaluation({active_rules:result.active_rules.filter(record),volume_ceiling_db:db,volume_ceiling_pct:pct,scene_id:words(result.scene_id)||null,playback_action:TIMER_ACTIONS.includes(result.playback_action)?result.playback_action:null,sleep_timer:record(result.sleep_timer)?result.sleep_timer:null,notes:texts(result.notes).slice(0,10).map(maskSecrets),
      source:`Evaluated by the server${words(result.evaluated_at)?` for ${maskSecrets(words(result.evaluated_at))}`:''}. ${result.applied===true?'The server says that it applied the result.':'A dry run: nothing was changed.'}`},date);
  }
  renderEvaluation({active_rules:active,volume_ceiling_db:db,volume_ceiling_pct:pct,scene_id:scene,playback_action:playback,sleep_timer:timer,scenes_not_used:unused=[],notes=[],source},date){
    const names=active.map(rule=>words(rule.name)||String(rule.id)).map(maskSecrets);
    this.evaluateView.append(badges([active.length?{state:'ok',text:`${active.length} ${active.length===1?'rule applies':'rules apply'}`}:{state:'',text:'No rule applies'},...(timer?.expired===true?[{state:'unknown',text:'The sleep timer has expired'}]:[])],'Quiet hours at this time'),
      facts([['Time',date.toLocaleString()],['Rules',names.join(', ')||'None'],['Volume limit',limitText(db,pct)||'None'],['Scene',scene===null?'None':playback==='stop'?`${maskSecrets(scene)}, not used: a stop wins`:maskSecrets(scene)],['Playback',playback===null?'No change':capital(playback)]]),
      ...(unused.length?[node('p','hint',`Several rules have a scene. Not used: ${unused.join(', ')}.`)]:[]),...(notes.length?[bullets(notes)]:[]),node('p','hint',source));
  }

  // ---- sleep timer ----
  timerEdited(){const minutes=this.read('timer_minutes'),problem=minutes===null?'':sleepTimerProblem(minutes);this.timerMessage(problem,!!problem);this.updateControls();}
  // A duration outside 1 to 240 minutes never leaves this function.
  async setTimer(){
    if(!this.operator||this.pending)return;
    const minutes=this.read('timer_minutes'),action=this.value('timer_action'),problem=sleepTimerProblem(minutes);if(problem)return this.timerMessage(`${problem} No timer was set.`,true);
    const done=`${capital(action)} in ${minutes} ${minutes===1?'minute':'minutes'}.`;
    if(!this.timerOnServer){this.preview.timer=createSleepTimer(minutes,{startedAt:this.now().getTime()/1000,action});this.dropEvaluation();this.tick();this.updateControls();return this.timerMessage(`${done} A preview: the music will not be changed.`);}
    if(!this.offers('sleep_timer.set'))return;
    const args=operationArguments(this.spec('sleep_timer.set'),[{options:[{duration_minutes:minutes},{minutes}]},{required:action!=='pause',options:[{action}]}]);if(!args)return this.timerMessage(OTHER_ARGUMENTS,true);
    this.timerMessage('Setting the timer…');const answer=await this.change('sleep_timer.set',args,'set');if(!answer)return;
    const timer=answer.error?null:servedTimer(unwrap(answer.result,'sleep_timer','timer'),this.now().getTime()/1000);
    if(timer){this.sequence++;this.served={...(this.served??{rules:null,taken:[],problem:''}),timer,timerProblem:''};this.timerMessage(`The server stored the timer: ${done}`);}
    else this.timerMessage(`The timer was not confirmed. ${answer.error?errorText(answer.error):NOT_UNDERSTOOD}`,true);
    this.dropEvaluation();this.tick();this.updateControls();await this.load();
  }
  async clearTimer(){
    if(!this.operator||this.pending)return;
    if(!this.timerOnServer){this.preview.timer=null;this.dropEvaluation();this.tick();this.updateControls();return this.timerMessage('The preview timer is cleared.');}
    if(!this.offers('sleep_timer.clear'))return;
    const args=operationArguments(this.spec('sleep_timer.clear'),[]);if(!args)return this.timerMessage(OTHER_ARGUMENTS,true);
    this.timerMessage('Clearing the timer…');const answer=await this.change('sleep_timer.clear',args,'clear');if(!answer)return;
    if(answer.error)this.timerMessage(`The timer was not confirmed as cleared. ${errorText(answer.error)}`,true);
    else{this.sequence++;if(this.served)Object.assign(this.served,{timer:null,timerProblem:''});this.timerMessage('The sleep timer is cleared.');}
    this.dropEvaluation();this.tick();this.updateControls();await this.load();
  }
  // Writes the time left. The page calls it every second; there is no timer in here.
  tick(){
    const timer=publicTimer(this.timer,this.now().getTime()/1000),problem=this.timerOnServer?this.served?.timerProblem:'',blind=this.timerOnServer&&!this.offers('sleep_timer.status')&&!this.rulesOnServer;
    const text=!this.operator&&!timer?'Unlock to read the sleep timer.':problem?`The sleep timer could not be read. ${problem}`:timer?timer.expired?`The timer has run out. ${this.timerOnServer?`The server will ${timer.action} at its next evaluation.`:'A preview: the music was not changed.'}`:`${capital(timer.action)} in ${timeLeft(timer.remaining_seconds)}${this.timerOnServer?'':' · preview'}`:this.timerOnServer&&!this.served&&!blind?'Reading the sleep timer…':blind?'The server does not say whether a timer is set.':'No sleep timer is set.';
    if(text!==this.timerState.textContent)this.timerState.textContent=text;
  }

  // One place decides what can be pressed.
  updateControls(){
    if(!this.timerSet)return; // still building
    const {operator,pending}=this,chat=operator&&this.chat.ready,idle=operator&&!pending,own=!this.rulesOnServer,ownTimer=!this.timerOnServer,allowed=(name,local)=>idle&&(local||this.offers(name)),loaded=own||!!this.served?.rules;
    this.access.textContent=operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=operator;
    const mode=(el,preview,text)=>{el.textContent=text;el.className=preview?'ls-mode preview':'ls-mode';el.hidden=!text;};
    mode(this.rulesNote,own,!operator?'':own?PREVIEW_RULES:this.offers('schedule.upsert')?`${ON_SERVER}${this.preview.rules.length?` ${this.preview.rules.length} preview ${this.preview.rules.length===1?'rule was':'rules were'} not sent.`:''}`:'The rules of the server can only be read here. Ask the agent to change them.');mode(this.timerNote,ownTimer,!operator?'':ownTimer?PREVIEW_TIMER:ON_SERVER);
    this.ruleSet.disabled=!allowed('schedule.upsert',own);this.saveButton.disabled=this.ruleSet.disabled||!loaded;this.saveButton.setAttribute('aria-busy',String(pending==='save'));this.saveButton.textContent=this.editing?'Save changes':own?'Save rule in the preview':'Save rule';this.newButton.hidden=!this.editing;this.newButton.disabled=!idle;
    for(const {rule,editButton,deleteButton} of this.ruleButtons){const sure=this.confirming===rule.id;editButton.disabled=this.ruleSet.disabled;deleteButton.disabled=!allowed('schedule.delete',own);deleteButton.textContent=sure?'Press again to delete':'Delete';deleteButton.setAttribute('aria-label',sure?`Press again to delete ${rule.name}`:`Delete ${rule.name}`);}
    this.evaluateButton.disabled=!idle||!loaded;this.evaluateButton.setAttribute('aria-busy',String(pending==='evaluate'));this.fields.evaluate_at.input.disabled=!idle;
    this.timerSet.disabled=!allowed('sleep_timer.set',ownTimer);for(const el of [...this.presetButtons,this.setTimerButton])el.disabled=this.timerSet.disabled;this.clearTimerButton.disabled=!allowed('sleep_timer.clear',ownTimer)||ownTimer&&!this.timer;
    this.setTimerButton.setAttribute('aria-busy',String(pending==='set'));this.clearTimerButton.setAttribute('aria-busy',String(pending==='clear'));
    this.askLoudness.disabled=!chat||!!this.loudnessInput().problem;this.askQuiet.disabled=!chat||!this.quietPrompt;
    this.chatHint.textContent=!operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Asking the agent sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';
    const [text,state]=!operator?['Locked · loudness calculated here','unknown']:!OPERATIONS.some(name=>this.offers(name))||own&&ownTimer?['Preview mode','unknown']:own||ownTimer?['Partly preview','unknown']:['Schedules on the server','ok'];this.badge.textContent=text;this.badge.className=`pill ls-status ${state}`;
  }
}
