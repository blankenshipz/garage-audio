// Target curves, a preview of cut-only auto-PEQ plans, and the share-safe audit report. Nothing here plays sound or
// applies a filter: a plan is only shown, and one that breaks a limit is marked, never offered. Curve names, findings,
// Markdown and server messages are untrusted, so every text goes into the page as textContent, never as markup.
import {signed,frequencyText,timeText,logPosition,linearPosition,sortSnapshots} from './acoustic.js';
import {renderTable} from './plot.js';
const NS='http://www.w3.org/2000/svg';
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const record=value=>!!value&&typeof value==='object'&&!Array.isArray(value);
const list=value=>Array.isArray(value)?value:[];
const words=value=>typeof value==='string'?value.trim():'';
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el;};
const svgNode=(tag,attrs={},text)=>{const el=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));if(text!==undefined)el.textContent=text;return el;};
const button=(text,onclick,className='')=>{const el=node('button',className,text);el.type='button';el.onclick=onclick;return el;};

// ---- target curves: the catalog and rules of garage_audio/target_curves.py ----
const builtin=(id,name,description,...points)=>({id,name,description,points:points.map(([freq_hz,db])=>({freq_hz,db}))});
export const BUILTIN_TARGET_CURVES=[
  builtin('flat-reference','Flat reference','The same level from 20 Hz to 20 kHz.',[20,0],[20000,0]),
  builtin('harman-garage','Harman-style garage','A gentle 4 dB bass shelf below about 120 Hz that slopes smoothly to -2 dB at 20 kHz.',
    [20,4],[70,4],[120,3.4],[200,1.8],[350,.7],[600,.2],[1000,0],[2000,-.3],[5000,-.9],[10000,-1.4],[20000,-2]),
  builtin('warm-low-volume','Warm at low volume','A little more bass and presence for quiet listening, inspired by the equal-loudness contours.',
    [20,5],[50,4.4],[100,3],[200,1.4],[400,.4],[1000,0],[2000,.3],[4000,1],[8000,1.5],[12000,1.5],[20000,1]),
  builtin('voice-clarity','Voice clarity','A roll-off below 80 Hz against rumble, and a clean, level midrange for speech.',
    [20,-12],[30,-8],[45,-4],[60,-1.7],[80,-.3],[100,0],[8000,0],[20000,-1]),
  builtin('late-night-tamed','Late night, tamed bass','A smooth roll-off below 100 Hz, so that less bass travels through walls.',
    [20,-10],[30,-7.5],[45,-4.7],[65,-2.2],[85,-.7],[100,0],[20000,0])];
const BUILTIN_IDS=new Set(BUILTIN_TARGET_CURVES.map(curve=>curve.id));
const CURVE_ID=/^[a-z0-9][a-z0-9_-]{0,63}$/,MAX_POINTS=256,MAX_NAME=120,MAX_DESCRIPTION=500;
export const CURVE_LIMITS={freq_hz:[20,20000],db:[-18,12]};
export const validCurveId=id=>typeof id==='string'&&CURVE_ID.test(id);
export const isBuiltinCurve=curve=>BUILTIN_IDS.has(curve?.id)||curve?.builtin===true;
const curveName=curve=>words(curve?.name)||String(curve?.id??'Unnamed curve');
const inside=(value,[low,high])=>finite(value)&&value>=low&&value<=high;
// What is wrong with the breakpoints, or ''.
export function pointsProblem(points){
  if(!Array.isArray(points)||points.length<2||points.length>MAX_POINTS)return `A curve needs 2 to ${MAX_POINTS} breakpoints.`;
  for(const [index,point] of points.entries()){
    if(!inside(point?.freq_hz,CURVE_LIMITS.freq_hz))return `Breakpoint ${index+1}: the frequency must be 20 to 20000 Hz.`;
    if(!inside(point.db,CURVE_LIMITS.db))return `Breakpoint ${index+1}: the level must be -18 to 12 dB.`;
    if(index&&point.freq_hz<=points[index-1].freq_hz)return `Breakpoint ${index+1}: the frequency must be above the one before it.`;
  }
  return '';
}
// What is wrong with a curve that a person wants to save, or ''. The server checks again.
export function customCurveProblem(curve){
  if(!validCurveId(curve?.id))return 'The ID needs 1 to 64 lower-case letters, digits, "_" or "-", starting with a letter or digit.';
  if(BUILTIN_IDS.has(curve.id))return 'A built-in curve cannot be replaced. Choose another ID.';
  if(!words(curve.name)||words(curve.name).length>MAX_NAME)return `The name needs 1 to ${MAX_NAME} characters.`;
  if(words(curve.description).length>MAX_DESCRIPTION)return `The description may have at most ${MAX_DESCRIPTION} characters.`;
  return pointsProblem(curve.points);
}
// One "frequency level" pair per line. Text that is not a number becomes NaN, which pointsProblem refuses.
export function parseBreakpoints(text){
  return String(text??'').split('\n').map(line=>line.trim()).filter(Boolean).map(line=>{
    const parts=line.split(/[\s,;]+/);return parts.length===2?{freq_hz:Number(parts[0]),db:Number(parts[1])}:{freq_hz:NaN,db:NaN};
  });
}
// Built-in curves first, then the usable custom ones. {curves, dropped}: dropped counts what was not understood.
export function mergeCurves(served){
  const usable=[],seen=new Set();let dropped=0;
  for(const curve of list(served)){
    if(!record(curve)||!validCurveId(curve.id)||seen.has(curve.id)||pointsProblem(curve.points)){dropped++;continue;}
    seen.add(curve.id);usable.push(curve);
  }
  return {curves:[...BUILTIN_TARGET_CURVES.map(curve=>usable.find(item=>item.id===curve.id)||curve),...usable.filter(curve=>!BUILTIN_IDS.has(curve.id))],dropped};
}
// The level in dB at every frequency: linear in log10 frequency, level outside the breakpoints.
export function evaluateTargetCurve(curve,freqsHz){
  const points=curve?.points,problem=pointsProblem(points);if(problem)throw new RangeError(problem);
  return Array.from(freqsHz,frequency=>{
    if(!finite(frequency)||frequency<=0)throw new RangeError('Every frequency must be a finite number above 0.');
    const next=points.findIndex(point=>point.freq_hz>=frequency);
    if(next<0)return points.at(-1).db;
    if(next===0||points[next].freq_hz===frequency)return points[next].db;
    const low=points[next-1],high=points[next],share=(Math.log10(frequency)-Math.log10(low.freq_hz))/(Math.log10(high.freq_hz)-Math.log10(low.freq_hz));
    return low.db+share*(high.db-low.db);
  });
}

// ---- chart ----
export const TARGET_FRAME={width:520,height:252,left:49,right:500,top:26,bottom:206};
export const TARGET_FREQUENCY_TICKS=[20,50,100,200,500,1000,2000,5000,10000,20000];
export const TARGET_DB_TICKS=[-18,-12,-6,0,6,12];
const SERIES={selected:{color:'#2a9d8f'},comparison:{color:'#c08f2c',dash:'6 4'}};
const chartX=frequency=>logPosition(frequency,...CURVE_LIMITS.freq_hz,TARGET_FRAME.left,TARGET_FRAME.right);
const chartY=db=>linearPosition(db,...CURVE_LIMITS.db,TARGET_FRAME.bottom,TARGET_FRAME.top);
// The curve is straight between its breakpoints on this axis, so those and the two edges are all it needs.
export function targetCurvePath(curve){
  const [low,high]=CURVE_LIMITS.freq_hz,freqs=[...new Set([low,...list(curve?.points).map(point=>point?.freq_hz),high])],levels=evaluateTargetCurve(curve,freqs);
  return freqs.map((frequency,i)=>`${i?'L':'M'}${chartX(frequency).toFixed(2)},${chartY(levels[i]).toFixed(2)}`).join('');
}
// options: {compare: another curve, title}. Throws RangeError for a curve that cannot be drawn.
export function renderTargetCurveSvg(curve,{compare=null,title}={}){
  const {width,height,left,right,top,bottom}=TARGET_FRAME,ink={fill:'#a1a49b','font-size':11};
  const label=title??`Target curve ${curveName(curve)}${compare?` compared with ${curveName(compare)}`:''}, 20 Hz to 20 kHz`;
  const svg=svgNode('svg',{viewBox:`0 0 ${width} ${height}`,role:'img','aria-label':label,class:'target-curve-chart'});svg.append(svgNode('title',{},label));
  for(const f of TARGET_FREQUENCY_TICKS){
    const x=chartX(f).toFixed(2);svg.append(svgNode('line',{x1:x,x2:x,y1:top,y2:bottom,stroke:'#292e26','stroke-width':1,class:'grid-frequency'}),
      svgNode('text',{x,y:bottom+18,...ink,'text-anchor':'middle',class:'tick-frequency'},f>=1000?`${f/1000}k`:f));
  }
  for(const db of TARGET_DB_TICKS){
    const y=chartY(db),zero=db===0;svg.append(svgNode('line',{x1:left,x2:right,y1:y.toFixed(2),y2:y.toFixed(2),stroke:zero?'#a1a49b':'#343a30','stroke-width':zero?1.2:1,class:zero?'zero-line':'grid-level'}),
      svgNode('text',{x:left-7,y:(y+4).toFixed(2),...ink,'text-anchor':'end',class:'tick-level'},db>0?`+${db}`:String(db).replace('-','−')));
  }
  svg.append(svgNode('text',{x:8,y:14,...ink},'Target, dB'),svgNode('text',{x:right,y:height-6,...ink,'text-anchor':'end'},'Hz'));
  for(const [name,item] of [['comparison',compare],['selected',curve]])if(item){
    const {color,dash}=SERIES[name];svg.append(svgNode('path',{d:targetCurvePath(item),fill:'none',stroke:color,'stroke-width':2,'stroke-linejoin':'round',class:`target-curve ${name}`,...(dash&&{'stroke-dasharray':dash})}));
  }
  return svg;
}
// The chart with its legend, and a readout that follows the pointer.
function targetChart(curve,compare){
  const {width,left,right,top,bottom}=TARGET_FRAME,[low,high]=CURVE_LIMITS.freq_hz,svg=renderTargetCurveSvg(curve,{compare}),host=node('div','plot report-plot target-curve-plot');
  const cursor=svgNode('line',{x1:left,x2:left,y1:top,y2:bottom,stroke:'#eeeee4','stroke-width':1,visibility:'hidden',class:'cursor'});svg.append(cursor);
  const idle='Point at the chart to read one frequency.',readout=node('p','plot-caption target-curve-readout',idle);
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect();if(!box.width)return;
    const at=Math.min(right,Math.max(left,(event.clientX-box.left)/box.width*width)),frequency=low*(high/low)**((at-left)/(right-left));
    for(const name of ['x1','x2'])cursor.setAttribute(name,at.toFixed(2));cursor.setAttribute('visibility','visible');
    readout.textContent=`${frequencyText(frequency)}: ${[curve,...(compare?[compare]:[])].map(item=>`${curveName(item)} ${signed(evaluateTargetCurve(item,[frequency])[0])}`).join(', ')}`;
  };
  svg.onpointerleave=()=>{cursor.setAttribute('visibility','hidden');readout.textContent=idle;};
  host.append(svg);
  if(compare){
    const legend=node('ul','chart-legend');
    for(const [name,item] of [['selected',curve],['comparison',compare]]){
      const {color,dash}=SERIES[name],entry=node('li'),sample=svgNode('svg',{viewBox:'0 0 30 12',width:30,height:12,'aria-hidden':'true'});
      sample.append(svgNode('line',{x1:1,x2:29,y1:6,y2:6,stroke:color,'stroke-width':2,...(dash&&{'stroke-dasharray':dash})}));entry.append(sample,node('span','',curveName(item)));legend.append(entry);
    }
    host.append(legend);
  }
  host.append(readout);return host;
}

// ---- cut-only plans ----
export const PEQ_LIMITS={gain_db:[-12,0],q:[.5,10],freq_hz:[20,20000],max_bands:16,tweeter_floor_hz:800};
const CUT_FILTERS=['Peaking','Lowshelf','Highshelf'];
const FLOOR_FIELDS=['tweeter_floor_hz','tweeter_highpass_hz'];
// What breaks a limit in one filter: [{code, message}].
function bandProblems({freq_hz,gain_db,q,filter_type}){
  const problems=[],add=(code,message)=>problems.push({code,message});
  if(!finite(gain_db))add('invalid_band','the gain is not a number');
  else if(gain_db>0)add('positive_gain',`${signed(gain_db,2)} is a boost; only cuts are allowed`);
  else if(gain_db<PEQ_LIMITS.gain_db[0])add('excessive_cut',`${signed(gain_db,2)} is deeper than the 12 dB limit`);
  if(!finite(q))add('invalid_band','Q is not a number');
  else if(!inside(q,PEQ_LIMITS.q))add('q_out_of_range',`Q ${q} is outside 0.5 to 10`);
  if(!inside(freq_hz,PEQ_LIMITS.freq_hz))add('invalid_frequency','the frequency is not 20 to 20000 Hz');
  if(filter_type!==undefined&&!CUT_FILTERS.includes(filter_type))add('unsupported_filter','the filter type is not a peak or shelf');
  return problems;
}
// Checks a plan of target_curves.synthesize_cut_only_peq against the hard limits, whatever the plan says of itself.
// {ok, violations: [{code, band, message}], bands: [{number, freq_hz, gain_db, q, violations, safe}], max_cut_db,
// tweeter_floor_hz}. band is null for a violation of the whole plan.
export function validatePeqPlan(plan){
  const violations=[],add=(code,message,band=null)=>violations.push({code,band,message}),checks=record(plan?.safety_checks)?plan.safety_checks:{};
  if(!Array.isArray(plan?.bands))add('invalid_plan','The plan has no list of bands');
  const bands=list(plan?.bands).map((item,index)=>{
    const band=record(item)?item:{},problems=bandProblems(band),number=index+1;
    for(const {code,message} of problems)add(code,`Band ${number}: ${message}`,number);
    return {number,freq_hz:band.freq_hz,gain_db:band.gain_db,q:band.q,violations:problems,safe:!problems.length};
  });
  if(bands.length>PEQ_LIMITS.max_bands)add('too_many_bands',`${bands.length} bands; at most ${PEQ_LIMITS.max_bands} are allowed`);
  // The same filters in the form a DSP would load. They must be the bands, or the table would show something else.
  if(plan?.camilladsp_filters!==undefined&&Array.isArray(plan?.bands)){
    const filters=Array.isArray(plan.camilladsp_filters)?plan.camilladsp_filters.map(filter=>filter?.parameters):[null];
    const same=filters.length===bands.length&&filters.every((filter,i)=>filter?.freq===bands[i].freq_hz&&filter.gain===bands[i].gain_db&&filter.q===bands[i].q);
    if(!same)add('filter_mismatch','The DSP filters of the plan are not the bands of the table');
    if(!same&&filters.some(filter=>finite(filter?.gain)&&filter.gain>0))add('positive_gain','A DSP filter of the plan is a boost; only cuts are allowed');
  }
  let tweeter=null;
  for(const source of [plan,checks])for(const field of FLOOR_FIELDS){
    const value=source?.[field];if(value===undefined||value===null)continue;
    if(!finite(value)||value<PEQ_LIMITS.tweeter_floor_hz)add('tweeter_floor_violation',`The tweeter high-pass ${finite(value)?`of ${value} Hz `:''}is not at 800 Hz or above`);
    if(finite(value))tweeter=tweeter===null?value:Math.min(tweeter,value);
  }
  if(checks.tweeter_floor_preserved===false)add('tweeter_floor_violation','The server reports that the tweeter floor is not kept');
  if(checks.cut_only_verified===false)add('not_cut_only','The server reports that the plan is not cut-only');
  const gains=bands.map(band=>band.gain_db).filter(finite);
  return {ok:!violations.length,violations,bands,max_cut_db:gains.length?Math.min(0,...gains):0,tweeter_floor_hz:tweeter};
}
// The badge strip. state: ok, warn (a limit is broken) or info (the plan does not say).
export function peqSafetyBadges(result){
  const broken=(...codes)=>result.violations.some(({code})=>codes.includes(code)),floor=result.tweeter_floor_hz,unread=broken('invalid_plan','invalid_band');
  const boost=broken('positive_gain','not_cut_only','filter_mismatch','unsupported_filter');
  return [
    {id:'cut_only',...(boost?{state:'warn',text:'Violation: not cut-only'}:unread?{state:'warn',text:'Cut-only not verified'}:{state:'ok',text:'Cut-only EQ verified'})},
    {id:'tweeter',...(broken('tweeter_floor_violation')?{state:'warn',text:'Violation: tweeter HPF below 800 Hz'}:floor===null?{state:'info',text:'Tweeter HPF ≥ 800 Hz required · not in this plan'}:{state:'ok',text:`Tweeter HPF ≥ 800 Hz · ${frequencyText(floor)}`})},
    {id:'max_cut',...(broken('excessive_cut')?{state:'warn',text:'Violation: cut deeper than 12 dB'}:unread?{state:'warn',text:'Max cut not verified'}:{state:'ok',text:`Max cut ≤ 12 dB · deepest ${signed(result.max_cut_db)}`})},
    {id:'q',...(broken('q_out_of_range')?{state:'warn',text:'Violation: Q outside 0.5–10'}:unread?{state:'warn',text:'Q not verified'}:{state:'ok',text:'Q 0.5–10'})},
    {id:'bands',...(broken('too_many_bands')?{state:'warn',text:'Violation: more than 16 bands'}:{state:unread?'warn':'ok',text:`${result.bands.length} of at most 16 bands`})}];
}

// ---- share safety of an audit report ----
export const PLAY_CAP_MINUTES=240;
const REDACTED='[redacted]',MAX_SCAN=2_000_000;
// Not a value: a mask, a placeholder or a word that says there is none.
const HARMLESS=String.raw`(?!["']?(?:(?:bearer|basic|digest|token|negotiate)[ \t]+)?(?:\[?redacted\]?|<[a-z_ -]{1,40}>|\*{3,}|true\b|false\b|null\b|none\b))`;
const VALUE=String.raw`["']?[^\s"'|]+`;
const SECRET_NAME=String.raw`(?:pass(?:word|wd|phrase)|token|secret|api[ _-]?key|private[ _-]?key|access[ _-]?key|credential|cookie)s?`;
const SECRET_KEY=new RegExp(`${SECRET_NAME}$|^authorization$`,'i');
// A second check of what the server has masked already. It names the kind of a match, never the value.
const SECRET_PATTERNS=[
  ['private_key','Private key block',/-----BEGIN [^\n]*(?:\n(?!-----END)[^\n]*)*(?:\n-----END[^\n]*)?/g],
  ['authorization_header','Authorization header',new RegExp(String.raw`\b(?:proxy-)?authorization["']?[ \t]*[:=][ \t]*${HARMLESS}(?:(?:bearer|basic|digest|token|negotiate)[ \t]+)?${VALUE}`,'gi')],
  ['bearer_token','Bearer token',/\bbearer(?:[\s:=]|%20)+(?!\[?redacted)["']?[A-Za-z0-9._~+/=-]{8,}/gi],
  ['api_key','API key or access token',/(?<![A-Za-z0-9])(?:sk-|gh[a-z]_|github_pat_|xox[a-z]-|glpat-|tskey-|AIza|A[KS]IA|hf_|npm_|pypi-|[spr]k_(?:live|test)_)[A-Za-z0-9_-]{8,}/g],
  ['web_token','JSON web token',/(?<![A-Za-z0-9])eyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)*/g],
  ['secret_value','Password, token or secret with a value',new RegExp(String.raw`${SECRET_NAME}["']?[ \t]*[:=][ \t]*${HARMLESS}${VALUE}`,'gi')],
  ['url_password','Password in a URL',/:\/\/[^\s/?#:@"<>]{0,200}:[^\s/?#"<>@]{1,200}@/g],
  ['private_address','Private network address',/(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d{1,3}\.\d{1,3}(?!\d|\.\d)/g],
  ['hardware_address','Hardware address',/(?<![0-9a-f])[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}(?![0-9a-f])/gi],
  ['local_host','Local host name',/(?<![\w-])(?:[a-z0-9][a-z0-9-]{0,62}\.){1,8}(?:local|localdomain|lan|internal|home\.arpa|ts\.net)(?![\w-])/gi],
  ['home_path','Home directory',/\/(?:home|Users)\/[^\s"'<>]+/g],
  ['email','E-mail address',/(?<![\w.%+-])[\w.%+-]{1,64}@(?:[\w-]{1,63}\.){1,8}[a-z]{2,24}/gi]];
// Markdown writes ghp\_x for ghp_x, and an invisible or fullwidth character would hide a value too.
const plainText=text=>text.normalize('NFKC').replace(/[\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]/g,'').replace(/\\([\\`*_[\]<>|#~!&$])/g,'$1');
export function scanSecrets(text){
  const plain=plainText(String(text));
  return SECRET_PATTERNS.filter(([,,pattern])=>plain.search(pattern)>=0).map(([code,label])=>({code,label}));
}
// For the page itself: the text as it is, or a masked copy when it holds a secret.
export function maskSecrets(text){
  const value=String(text);if(!scanSecrets(value).length)return value;
  return SECRET_PATTERNS.reduce((masked,[,,pattern])=>masked.replace(pattern,REDACTED),plainText(value));
}
// Every string, and every value beside its key so that {"token": "x"} is seen. Iterative: depth is untrusted.
function reportLines(report){
  const lines=[],queue=[report];
  while(queue.length){
    const value=queue.pop();
    if(typeof value==='string')lines.push(value);
    else if(value&&typeof value==='object')for(const [key,item] of Object.entries(value)){
      if(!Array.isArray(value)){lines.push(key);if(SECRET_KEY.test(key)&&(typeof item==='string'&&item||finite(item)))lines.push(`${key}: ${item}`);}
      queue.push(item);
    }
  }
  return lines;
}
// May this report leave the page? {safe, state, share_safe, reasons: [{code, message}]}. state: verified, blocked, or
// unverified when nobody said that it is safe. generate_audit_report puts the flag into domains.sanitization.
export function inspectAuditShareSafety(report,markdown=report?.markdown){
  const flags=[report?.share_safe,report?.domains?.sanitization?.share_safe].filter(flag=>flag!==undefined),reasons=[],add=(code,message)=>reasons.push({code,message});
  const share_safe=flags.length?flags.every(flag=>flag===true):null,text=typeof markdown==='string'?markdown:'';
  if(share_safe===false)add('not_share_safe','The server says that this report is not safe to share.');
  if(share_safe===null)add('share_safe_missing','The server did not confirm that this report is safe to share.');
  if(/^> \*\*Do not share\.\*\*/m.test(text)&&share_safe!==false)add('not_share_safe','The Markdown itself says “Do not share”.');
  if(markdown!==undefined&&markdown!==null&&typeof markdown!=='string')add('unreadable','The Markdown is not text.');
  const content=[...reportLines(report),text].join('\n');
  if(content.length>MAX_SCAN)add('too_large','The report is too large to check.');
  else for(const {code,label} of scanSecrets(content))add(code,`${label} found in the report.`);
  return {safe:!reasons.length,state:!reasons.length?'verified':reasons.every(({code})=>code==='share_safe_missing')?'unverified':'blocked',share_safe,reasons};
}

// ---- audit view ----
const SEVERITIES={critical:'Critical',error:'Error',warning:'Warning',info:'Info'},STATUSES={pass:'Pass',warn:'Warnings',fail:'Fail'};
const DOMAINS={safety:'Speaker safety and policy compliance',acoustics:'Acoustic health and drift',automation:'Scenes and source routing',sanitization:'Shareability and sanitization'};
const SAFETY_SOURCES=['dsp_snapshots','listening_scenes','source_routing','guided_tuning'],MAX_FINDINGS=200;
const pair=value=>Array.isArray(value)&&value.length===2&&value.every(finite)?value:null;
const POSTURE=[
  {id:'limiter',title:'Limiter',limit:'Always on, −12 to −0.1 dBFS',codes:['limiter_weakened','limiter_missing','headroom_weakened'],bound:bounds=>{const range=pair(bounds.limiter_db);return range&&range[0]>=-12&&range[1]<=-.1;},given:'limiter_db'},
  {id:'cut_only',title:'Cut-only EQ',limit:'No EQ gain or trim above 0 dB',codes:['eq_boost','trim_boost'],bound:bounds=>finite(bounds.eq_gain_max_db)&&bounds.eq_gain_max_db<=0&&!(bounds.trim_max_db>0),given:'eq_gain_max_db'},
  {id:'play_cap',title:'4-hour play cap',limit:`At most ${PLAY_CAP_MINUTES} min`,codes:['duration_out_of_range'],bound:bounds=>{const range=pair(bounds.play_minutes);return range&&range[1]<=PLAY_CAP_MINUTES;},given:'play_minutes'},
  {id:'tweeter',title:'Tweeter high-pass floor',limit:'800 Hz or higher',codes:['tweeter_highpass_low'],bound:bounds=>finite(bounds.tweeter_highpass_min_hz)&&bounds.tweeter_highpass_min_hz>=800,given:'tweeter_highpass_min_hz'}];
// The four limits as the audit found them in the stored records. state: ok, warn, info (nothing stored) or unknown.
export function auditPosture(report){
  const findings=list(report?.findings).filter(record),bounds=record(report?.domains?.safety?.bounds)?report.domains.safety.bounds:{},sources=record(report?.sources)?report.sources:{};
  const hidden=(report?.finding_counts?.critical??0)>findings.filter(({severity})=>severity==='critical').length;
  const states=SAFETY_SOURCES.map(name=>sources[name]),unread=hidden||states.some(state=>state!=='configured'&&state!=='not_configured');
  return POSTURE.map(({id,title,limit,codes,bound,given})=>{
    const count=findings.filter(finding=>codes.some(code=>String(finding.id).startsWith(`safety.${code}.`)||finding.id===`safety.${code}`)).length,known=bounds[given]!==undefined;
    const view=count?{state:'warn',text:`${count} ${count===1?'violation':'violations'} found`}:known&&!bound(bounds)?{state:'warn',text:'The audit used a weaker limit'}
      :!known||unread?{state:'unknown',text:'Not verified'}:states.every(state=>state==='not_configured')?{state:'info',text:'Nothing stored to check'}:{state:'ok',text:'No violation stored'};
    return {id,title,limit,...view};
  });
}
export function auditGrade(report){
  const known=Object.hasOwn(STATUSES,String(report?.status)),score=report?.score,shown=finite(score)&&score>=0&&score<=100?` · ${score}/100`:'';
  return {state:known?report.status:'unknown',label:`${known?STATUSES[report.status]:'No status'}${shown}`};
}
const label=key=>{const text=String(key).replaceAll('_',' ');return text.charAt(0).toUpperCase()+text.slice(1);};
function valueText(value,depth=0){
  if(value===null||value===undefined)return 'None';
  if(typeof value==='boolean')return value?'Yes':'No';
  if(typeof value!=='object')return String(value);
  if(depth>2)return '…';
  if(Array.isArray(value))return !value.length?'None':pair(value)?`${value[0]} to ${value[1]}`:value.map(item=>valueText(item,depth+1)).join('; ');
  return Object.entries(value).map(([key,item])=>`${label(key)} ${SECRET_KEY.test(key)&&item?REDACTED:valueText(item,depth+1)}`).join(', ')||'None';
}
export const auditFilename=(now=new Date())=>`garage-audio-audit-${now.toISOString().slice(0,10)}.md`;
function downloadMarkdown(filename,text){
  const url=URL.createObjectURL(new Blob([text],{type:'text/markdown'})),link=document.createElement('a');
  link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
}

// ---- messages for the agent ----
// Built from a checked ID and fixed text only: a curve name or description must not become an instruction.
export function targetPrompt(curve){
  if(!validCurveId(curve?.id))return null;
  return [`Help me make a cut-only PEQ plan for the target curve ${curve.id}.`,'Use a saved room measurement; ask me which one if there are several, and tell me if there is none.','Keep these limits:',
    '- Cut-only: every gain_db is from -12 to 0 dB. Never boost; a dip stays a dip.','- Every q is from 0.5 to 10, with at most 16 bands.','- If I have separate tweeters, the tweeter high-pass stays at 800 Hz or higher.','- Keep the limiter and the speaker protection as they are.',
    `If you have no tool for target curves, give me the "garage-audio target synthesize --target ${curve.id}" command to run myself.`,'Show me every band with frequency, gain and Q. Do not apply anything and do not play any sound.'].join('\n');
}
export const AUDIT_PROMPT=['Make a share-safe speaker-safety and calibration audit report of this system.','Use the audit report of Garage Audio, not one you write yourself. If you have no tool for it, say so and point me to docs/audit-report.md.',
  'Tell me the status, the score, whether share_safe is true, and every critical finding with its recommendation.',`Cover the limiter, cut-only EQ, the 4-hour play cap (${PLAY_CAP_MINUTES} min) and the tweeter high-pass floor (800 Hz).`,
  'Do not show the Markdown if share_safe is not true, and never include tokens, keys, addresses or host names.','Only read. Do not change, apply or play anything.'].join('\n');

// ---- operations ----
// The names of a server's arguments come from its own list. groups: [{required, options: [{name: value}, ...]}]; the
// first option whose names are all known is used. null when a group or an argument the server needs cannot be filled.
export function operationArguments(spec,groups){
  const args={},known=record(spec)?[...list(spec.required),...list(spec.optional),...Object.keys(record(spec.input_schema?.properties)?spec.input_schema.properties:{})]:[];
  for(const {required=true,options} of groups){
    const option=known.length?options.find(item=>Object.keys(item).every(name=>known.includes(name))):options[0];
    if(option)Object.assign(args,option);else if(required)return null;
  }
  return list(spec?.required).every(name=>Object.hasOwn(args,name))?args:null;
}
export function measurementOf(snapshot){
  const bands=list(snapshot?.bands).filter(band=>finite(band?.freq_hz)&&band.freq_hz>0&&finite(band.db)).sort((a,b)=>a.freq_hz-b.freq_hz).filter((band,i,all)=>!i||band.freq_hz>all[i-1].freq_hz);
  return bands.length<3?null:{freqs_hz:bands.map(band=>band.freq_hz),db:bands.map(band=>band.db)};
}
const unknownOperation=error=>error?.status===404||['invalid_arguments','unknown_operation','unsupported_operation','not_found'].includes(error?.code);
const errorText=error=>maskSecrets([words(error?.message)||'The server did not answer.',...list(error?.requirements).filter(item=>typeof item==='string')].join(' '));

// ---- panel ----
const LOCKED='Unlock with the access token to synthesize a plan, read custom curves or generate an audit report. The built-in curves are shown below.';
const READ_ONLY='Read-only. Unlock with the access token to synthesize a plan, read custom curves, generate an audit report or ask the agent.';
const NO_TARGET='This server does not offer target curves yet. The built-in reference curves are shown; ask the agent for a plan.';
const NO_AUDIT='This server does not offer the audit report yet. Ask the agent for one.';
const OTHER_ARGUMENTS='This server expects other arguments for this. Update the dashboard, or ask the agent.';
const BUSY_CHAT='Chat cannot take a message now. The agent may still be working; open Chat to see.';
const INVARIANTS=['Cut-only: gain −12 to 0 dB','Q 0.5 to 10',`At most ${PEQ_LIMITS.max_bands} bands`,'Tweeter high-pass ≥ 800 Hz'];
const pill=(text,state='')=>node('span',`ta-badge ${state}`.trim(),text);
const badges=(items,name)=>{const ul=node('ul','tuning-audit-badges');ul.setAttribute('aria-label',name);ul.append(...items.map(({state,text})=>{const item=node('li');item.append(pill(text,state));return item;}));return ul;};
const facts=entries=>{const dl=node('dl','tuning-audit-facts');for(const [name,value] of entries){const item=node('div');item.append(node('dt','',name),node('dd','',value));dl.append(item);}return dl;};
export class TuningAuditPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now.
  // copy(text) and download(filename, text) are the ways out of the page; both run only for a verified report.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{},copy=text=>globalThis.navigator.clipboard.writeText(text),download=downloadMarkdown,now=()=>new Date()}){
    Object.assign(this,{api,host,onHandoff,onUnauthorized,copy,download,now});
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.epoch=0;this.sequence=0;this.planSequence=0;this.auditSequence=0;this.selected=BUILTIN_TARGET_CURVES[0].id;this.compared='';
    const heading=node('div','card-heading'),title=node('h2','','Target curves, cut-only EQ & audit report');title.id='tuning-audit-title';
    this.badge=node('span','pill tuning-audit-badge');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    this.access=node('p','hint tuning-audit-access');this.notice=node('p','tuning-audit-notice');this.notice.setAttribute('role','status');this.notice.tabIndex=-1;
    host.setAttribute('aria-labelledby','tuning-audit-title');
    host.append(heading,node('p','hint','Choose how the speakers should sound, preview filters that only cut, and check what is stored against the speaker-safety limits. Nothing here plays sound or applies a filter.'),this.access,this.notice,this.buildTarget(),this.buildAudit());
    this.chatHint=node('p','hint');this.reload=button('Refresh curves and measurements',()=>this.refresh(),'text-button');this.reload.id='tuning-audit-refresh';host.append(this.chatHint,this.reload);
    this.clear();
  }
  field(text,tag,id,{type,...properties}={}){const caption=node('label','',text),input=node(tag);input.id=`tuning-audit-${id}`;if(type)input.type=type;for(const [name,value] of Object.entries(properties))input[name]=value;caption.append(input);return {label:caption,input};}
  buildTarget(){
    const section=node('section','tuning-audit-section'),choices=node('div','form-grid');
    this.curve=this.field('Target curve','select','curve');this.compare=this.field('Compare with','select','compare');choices.append(this.curve.label,this.compare.label);
    this.curve.input.onchange=()=>this.selectCurve(this.curve.input.value);this.compare.input.onchange=()=>{this.compared=this.compare.input.value;this.renderCurve();};
    this.targetNote=node('p','hint');this.curveView=node('div');
    this.workbench=node('section','tuning-audit-workbench');const limits=node('ul','tuning-audit-badges');limits.setAttribute('aria-label','Limits of every plan');limits.append(...INVARIANTS.map(text=>{const item=node('li');item.append(pill(text));return item;}));
    this.inputs=node('div','tuning-audit-inputs');this.measurement=this.field('Measurement','select','measurement');
    this.bands=this.field('Bands at most','input','bands',{type:'number',min:1,max:PEQ_LIMITS.max_bands,step:1,value:'8'});
    this.floor=this.field('Tweeter high-pass, Hz (bi-amp only)','input','tweeter',{type:'number',min:PEQ_LIMITS.tweeter_floor_hz,max:20000,placeholder:'800 or more'});
    this.inputs.append(this.measurement.label,this.bands.label,this.floor.label);for(const {input} of [this.measurement,this.bands,this.floor])input.onchange=()=>this.dropPlan();
    this.synthesizeButton=button('Preview cut-only PEQ',()=>this.synthesize(),'primary');this.askTarget=button('Ask agent to synthesize target PEQ',()=>this.handoff(targetPrompt(this.current)));
    const row=node('div','tuning-audit-actions');row.append(this.synthesizeButton,this.askTarget);this.planHint=node('p','hint');this.planView=node('div','tuning-audit-plan');this.planView.setAttribute('role','status');
    this.workbench.append(node('h4','','Cut-only auto-PEQ preview'),limits,this.inputs,row,this.planHint,this.planView);
    section.append(node('h3','','Target curves'),this.targetNote,choices,this.curveView,this.buildEditor(),this.workbench);return section;
  }
  buildEditor(){
    this.editor=node('details','tuning-audit-editor');const grid=node('div','form-grid'),row=node('div','tuning-audit-actions');
    this.form={id:this.field('ID','input','id',{maxLength:64,autocomplete:'off'}),name:this.field('Name','input','name',{maxLength:MAX_NAME}),description:this.field('Description','input','description',{maxLength:MAX_DESCRIPTION}),points:this.field('Breakpoints: one “frequency level” per line, in Hz and dB','textarea','points',{rows:6})};
    for(const {input} of Object.values(this.form))input.oninput=()=>this.confirm(null);
    grid.append(this.form.id.label,this.form.name.label);this.saveButton=button('Save custom curve',()=>this.saveCurve());this.deleteButton=button('Delete this custom curve',()=>this.deleteCurve(),'danger-button');
    row.append(button('Start from the selected curve',()=>this.fillEditor()),this.saveButton,this.deleteButton);
    this.editor.append(node('summary','','Custom curves'),node('p','hint','A level above 0 dB says how the result should sound. It is reached by cutting the rest, never by a boost.'),grid,this.form.description.label,this.form.points.label,row);return this.editor;
  }
  buildAudit(){
    const section=node('section','tuning-audit-section'),row=node('div','tuning-audit-actions');this.auditNote=node('p','hint');
    this.generateButton=button('Generate audit report',()=>this.generate(),'primary');this.askAudit=button('Ask agent for a share-safe audit report',()=>this.handoff(AUDIT_PROMPT));row.append(this.generateButton,this.askAudit);
    this.auditView=node('div','tuning-audit-report');
    this.copyButton=button('Copy Markdown',()=>this.exportReport('copy'));this.downloadButton=button('Download .md',()=>this.exportReport('download'));
    section.append(node('h3','','Share-safe audit report'),node('p','hint','Checks the stored settings, scenes, rules and measurements against the speaker-safety limits. It reads only. A report can be copied only when the server says it is safe to share and this page finds no secret in it.'),this.auditNote,row,this.auditView);return section;
  }

  get operator(){return this.authenticated&&this.canMutate;}
  get current(){return this.curves.find(curve=>curve.id===this.selected)||this.curves[0];}
  // Called on every status read, so it touches the page only when something changed.
  setAccess({authenticated,canMutate,chat={ready:false,hint:''}}){
    const operator=!!authenticated&&!!canMutate,changed=operator!==this.operator||!!authenticated!==this.authenticated;
    if(!changed&&chat.ready===this.chat.ready&&chat.hint===this.chat.hint)return;
    this.authenticated=!!authenticated;this.canMutate=!!canMutate;this.chat=chat;
    if(changed)this.clear();else this.updateControls();
  }
  // Also makes every answer that is still on its way arrive too late.
  clear(){
    this.epoch++;this.sequence++;this.planSequence++;this.auditSequence++;this.capabilities=null;this.curves=[...BUILTIN_TARGET_CURVES];this.dropped=0;this.targetState='unread';this.auditMissing=false;this.snapshots=[];
    this.plan=null;this.planMessage='';this.report=null;this.markdown=null;this.inspection=null;this.auditMessage='';this.fallback=false;this.synthesizing=false;this.generating=false;this.changing=false;this.confirming=null;this.readFailed=false;
    for(const {input} of Object.values(this.form))input.value='';this.floor.input.value='';this.reload.setAttribute('aria-busy','false');this.say('');this.render();
  }
  say(message,error=false){this.notice.textContent=message;this.notice.className=error?'tuning-audit-notice error-text':'tuning-audit-notice';this.notice.setAttribute('role',error?'alert':'status');this.notice.hidden=!message;}
  get operations(){return record(this.capabilities?.operations)?this.capabilities.operations:null;}
  // Without a list of operations the panel just tries, except for a change: that needs a server known to have it.
  offers(name){return this.operations?Object.hasOwn(this.operations,name):name.startsWith('target.')?this.targetState==='live':!this.auditMissing;}
  spec(name){return this.operations?.[name]??null;}

  // capabilities: the result of the operation of that name. Without it the last known list is used.
  async refresh(capabilities=null){
    if(!this.operator)return;
    if(record(capabilities)){this.capabilities=capabilities;this.auditMissing=false;}
    const sequence=++this.sequence,operations=this.operations,any=!operations||Object.keys(operations).some(name=>name.startsWith('target.'));
    if(!any){this.targetState='missing';this.curves=[...BUILTIN_TARGET_CURVES];this.dropped=0;this.snapshots=[];this.reload.setAttribute('aria-busy','false');this.dropPlan();this.render();return;}
    const reads=name=>!operations||Object.hasOwn(operations,name);this.reload.setAttribute('aria-busy','true');
    const [curves,history]=await Promise.allSettled([reads('target.list')?this.api.operation('target.list',{}):null,reads('acoustic.history')?this.api.operation('acoustic.history',{include_bands:true}):null]);
    if(sequence!==this.sequence)return;
    this.reload.setAttribute('aria-busy','false');
    if([curves,history].some(answer=>answer.reason?.status===401)){this.onUnauthorized();return;}
    const problems=[],error=curves.reason;
    if(Array.isArray(curves.value?.curves)){({curves:this.curves,dropped:this.dropped}=mergeCurves(curves.value.curves));this.targetState='live';}
    else if(unknownOperation(error)){this.targetState='missing';this.curves=[...BUILTIN_TARGET_CURVES];this.dropped=0;}
    else if(!reads('target.list'))this.targetState='live';
    else{if(this.targetState!=='live')this.targetState='failed';problems.push(`The custom curves could not be read. ${error?errorText(error):'The answer was not understood.'}`);} // earlier curves stay
    if(Array.isArray(history.value?.snapshots))this.snapshots=sortSnapshots(history.value.snapshots).filter(measurementOf);
    else if(history.reason&&this.targetState==='live')problems.push(`The measurements could not be read. ${errorText(history.reason)}`);
    if(!this.curves.some(curve=>curve.id===this.selected)){this.selected=this.curves[0].id;this.dropPlan();}
    if(problems.length)this.say(problems.join(' '),true);else if(this.readFailed)this.say('');
    this.readFailed=!!problems.length;
    this.render();
  }
  selectCurve(id){if(!this.curves.some(curve=>curve.id===id))return;this.selected=id;this.confirming=null;this.dropPlan();this.renderCurve();this.updateControls();}
  // A plan belongs to one curve, measurement and set of limits. A change of any of them makes it stale.
  dropPlan(){this.planSequence++;this.synthesizing=false;this.plan=null;this.planMessage='';this.renderPlan();this.updateControls();}
  // Runs one request. Resolves with {result} or {error}, or null when it came too late or the session ended.
  async ask(operation,args,late){
    let result,error;try{result=await this.api.operation(operation,args);}catch(reason){error=reason||{};}
    if(late())return null;
    if(error?.status===401){this.onUnauthorized();return null;}
    return error?{error}:{result};
  }
  async synthesize(){
    if(!this.operator||this.synthesizing||!this.offers('target.synthesize'))return;
    const curve=this.current,snapshot=this.snapshots.find(item=>item.id===this.measurement.input.value),measurement=measurementOf(snapshot),most=Number(this.bands.input.value),floorText=String(this.floor.input.value??'').trim(),floor=Number(floorText);
    const refuse=message=>{this.plan=null;this.planMessage=message;this.renderPlan();this.updateControls();};
    if(!measurement)return refuse('Choose a saved measurement first.');
    if(!Number.isInteger(most)||most<1||most>PEQ_LIMITS.max_bands)return refuse('The number of bands must be a whole number from 1 to 16.');
    if(floorText&&!(floor>=PEQ_LIMITS.tweeter_floor_hz&&floor<=20000))return refuse('Safety limit: the tweeter high-pass must be 800 Hz or higher. Nothing was sent.');
    const {freqs_hz,db}=measurement,{id}=curve;
    const args=operationArguments(this.spec('target.synthesize'),[{options:[{target_curve:id},{target_id:id},{target:id},{curve_id:id}]},
      {options:[{measurement:{freqs_hz,db}},{measurement_freqs_hz:freqs_hz,measurement_db:db},{freqs_hz,db},{bands:freqs_hz.map((freq_hz,i)=>({freq_hz,db:db[i]}))},{snapshot_id:snapshot.id}]},
      {required:most!==8,options:[{max_bands:most}]},...(floorText?[{options:[{tweeter_floor_hz:floor}]}]:[])]);
    if(!args)return refuse(OTHER_ARGUMENTS);
    const sequence=++this.planSequence;this.synthesizing=true;this.plan=null;this.planMessage='Calculating a plan…';this.renderPlan();this.updateControls();
    const answer=await this.ask('target.synthesize',args,()=>sequence!==this.planSequence);if(!answer){if(sequence===this.planSequence){this.synthesizing=false;this.planMessage='';this.renderPlan();this.updateControls();}return;}
    const plan=record(answer.result?.plan)?answer.result.plan:answer.result;this.synthesizing=false;
    if(answer.error)this.planMessage=`No plan was made. ${errorText(answer.error)}`;
    else if(!record(plan))this.planMessage='No plan was made. The answer was not understood.';
    else if(plan.target_id!==undefined&&plan.target_id!==id)this.planMessage='The server answered with a plan for another curve, so it is not shown.';
    else if(floorText&&list(plan.bands).some(band=>band?.freq_hz<floor))this.planMessage='The plan has a band below the tweeter high-pass you asked for, so it is not shown.';
    // The page checks the floor it asked for, also when the plan does not repeat it.
    else{this.plan=floorText&&!FLOOR_FIELDS.some(field=>field in plan||record(plan.safety_checks)&&field in plan.safety_checks)?{...plan,tweeter_floor_hz:floor}:plan;this.planMessage='';}
    this.renderPlan();this.updateControls();
  }
  fillEditor(){
    const curve=this.current,{id,name,description,points}=this.form,own=!isBuiltinCurve(curve);
    id.input.value=own?curve.id:'';name.input.value=own?curveName(curve):'';description.input.value=own?words(curve.description):'';points.input.value=curve.points.map(point=>`${point.freq_hz} ${point.db}`).join('\n');this.confirm(null);
  }
  // Replacing and deleting take a second press of the same button.
  confirm(key){if(this.confirming===key)return;this.confirming=key;this.updateControls();}
  saveCurve(){
    const {id,name,description,points}=this.form,curve={id:id.input.value.trim(),name:name.input.value.trim(),description:description.input.value.trim(),points:parseBreakpoints(points.input.value)},problem=customCurveProblem(curve);
    if(problem){this.say(problem,true);return;}
    if(this.curves.some(item=>item.id===curve.id)&&this.confirming!==`save ${curve.id}`){this.confirm(`save ${curve.id}`);this.say(`A custom curve ${curve.id} exists already. Press again to replace it.`);return;}
    return this.change('target.upsert',[{options:[{curve},{target:curve},{...curve}]}],curve.id,`The curve ${curve.id} is saved.`,'The curve was not confirmed.');
  }
  deleteCurve(){
    const {id}=this.current;if(isBuiltinCurve(this.current))return;
    if(this.confirming!==`delete ${id}`){this.confirm(`delete ${id}`);this.say(`Press again to delete ${id}. This cannot be undone.`);return;}
    return this.change('target.delete',[{options:[{curve_id:id},{target_id:id},{id}]}],BUILTIN_TARGET_CURVES[0].id,`The curve ${id} is deleted.`,'The deletion was not confirmed.');
  }
  async change(operation,groups,next,done,failed){
    if(!this.operator||this.changing||!this.offers(operation))return;
    const args=operationArguments(this.spec(operation),groups);if(!args){this.say(OTHER_ARGUMENTS,true);return;}
    const epoch=this.epoch;this.changing=true;this.confirming=null;this.say('Saving…');this.updateControls();
    const answer=await this.ask(operation,args,()=>epoch!==this.epoch);if(epoch!==this.epoch)return;
    this.changing=false;this.updateControls();if(!answer)return;
    this.say(answer.error?`${failed} ${errorText(answer.error)}`:done,!!answer.error);if(answer.error)return;
    this.dropPlan();await this.refresh();if(epoch===this.epoch)this.selectCurve(next);
  }

  async generate(){
    if(!this.operator||this.generating||!this.offers('audit.generate'))return;
    const sequence=++this.auditSequence,late=()=>sequence!==this.auditSequence,finish=message=>{this.generating=false;this.auditMessage=message;this.renderAudit();this.updateControls();};
    this.generating=true;this.report=null;this.markdown=null;this.inspection=null;this.fallback=false;this.auditMessage='Checking the stored state…';this.renderAudit();this.updateControls();
    const args=operationArguments(this.spec('audit.generate'),this.operations?[{required:false,options:[{include_markdown:true}]}]:[]);
    if(!args)return finish(OTHER_ARGUMENTS);
    const answer=await this.ask('audit.generate',args,late);if(!answer){if(!late())finish('');return;}
    if(answer.error){if(!this.operations&&unknownOperation(answer.error))this.auditMissing=true;return finish(this.auditMissing?'':`No report was made. ${errorText(answer.error)}`);}
    const report=record(answer.result?.report)?answer.result.report:answer.result;
    if(!record(report)||!Array.isArray(report.findings)&&!record(report.domains))return finish('No report was made. The answer was not understood.');
    let markdown=[report.markdown,answer.result.markdown].find(text=>typeof text==='string'&&text)??null,problem='';
    if(markdown===null&&this.operations&&this.offers('audit.export')){ // the report came without Markdown
      const exportArgs=operationArguments(this.spec('audit.export'),[{required:false,options:[{format:'markdown'},{fmt:'markdown'}]}]);
      if(exportArgs){const exported=await this.ask('audit.export',exportArgs,late);if(!exported){if(!late())finish('');return;}
        const {result,error}=exported;markdown=[result?.markdown,result?.content,result].find(text=>typeof text==='string'&&text)??null;if(result?.share_safe===false)report.share_safe=false;if(error)problem=`The Markdown could not be read. ${errorText(error)}`;}
    }
    this.report=report;this.markdown=markdown;this.inspection=inspectAuditShareSafety(report,markdown);finish(problem);
  }
  get exportable(){return !!this.markdown&&this.inspection?.safe===true;}
  // Checked again at the moment it leaves the page.
  async exportReport(way){
    if(!this.operator||!this.markdown)return;
    this.inspection=inspectAuditShareSafety(this.report,this.markdown);
    if(!this.inspection.safe){this.renderAudit();this.updateControls();this.say('Blocked: this report is not verified as safe to share.',true);return;}
    const epoch=this.epoch,text=this.markdown;
    if(way==='download'){try{this.download(auditFilename(this.now()),text);this.say('The report was handed to your browser as a download.');}catch{this.say('The download did not start.',true);}return;}
    try{await this.copy(text);if(epoch===this.epoch)this.say('The Markdown is copied.');}
    catch{if(epoch!==this.epoch||text!==this.markdown)return;this.fallback=true;this.renderAudit();this.updateControls();this.say('The clipboard is not available here. Select the Markdown below and copy it, or download it.',true);}
  }
  async handoff(prompt){
    if(!this.operator||!this.chat.ready||!prompt)return;
    if(await this.onHandoff(prompt)===false)this.say(BUSY_CHAT,true);
  }

  // One place decides what can be pressed. Nodes stay, so a status read never moves the focus.
  updateControls(){
    if(!this.current)return;
    const {operator}=this,live=operator&&this.targetState==='live',synthesis=live&&this.offers('target.synthesize'),custom=!isBuiltinCurve(this.current),chat=operator&&this.chat.ready;
    this.access.textContent=operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=operator;this.reload.hidden=!operator||this.targetState==='missing';
    this.targetNote.textContent=operator&&this.targetState==='missing'?NO_TARGET:this.dropped?`${this.dropped} ${this.dropped===1?'curve was':'curves were'} not understood and left out.`:'';this.targetNote.hidden=!this.targetNote.textContent;
    this.inputs.hidden=!synthesis;this.synthesizeButton.hidden=!synthesis;this.synthesizeButton.disabled=this.synthesizing||!this.snapshots.length;this.synthesizeButton.setAttribute('aria-busy',String(this.synthesizing));
    this.planHint.textContent=synthesis&&!this.snapshots.length?'A plan needs a saved room measurement. There is none yet; see Acoustic history & room drift.':live&&!synthesis?'This server lists curves but cannot make a plan. Ask the agent.':'';this.planHint.hidden=!this.planHint.textContent;
    this.editor.hidden=!live||!this.offers('target.upsert')&&!this.offers('target.delete');this.saveButton.hidden=!this.offers('target.upsert');this.deleteButton.hidden=!this.offers('target.delete')||!custom;
    for(const el of [this.saveButton,this.deleteButton])el.disabled=!live||this.changing;
    this.saveButton.textContent=this.confirming?.startsWith('save ')?'Replace custom curve':'Save custom curve';this.deleteButton.textContent=this.confirming?.startsWith('delete ')?'Delete for good':'Delete this custom curve';
    const audit=operator&&this.offers('audit.generate');this.generateButton.hidden=!audit;this.generateButton.disabled=this.generating;this.generateButton.setAttribute('aria-busy',String(this.generating));
    this.auditNote.textContent=operator&&!audit?NO_AUDIT:'';this.auditNote.hidden=!this.auditNote.textContent;
    for(const el of [this.copyButton,this.downloadButton])el.disabled=!operator||!this.exportable;
    this.askTarget.disabled=!chat||!targetPrompt(this.current);this.askAudit.disabled=!chat;
    this.chatHint.textContent=!operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Asking the agent sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';
    const [text,state]=!operator?['Locked','unknown']:this.targetState==='live'?['Curves ready','ok']:this.targetState==='missing'?['Reference only','unknown']:this.targetState==='failed'?['Curves not read','warn']:['Reading…','unknown'];
    this.badge.textContent=text;this.badge.className=`pill tuning-audit-badge ${state}`;
  }
  render(){this.renderSelectors();this.renderCurve();this.renderPlan();this.renderAudit();this.updateControls();}
  options(select,entries,value){
    select.replaceChildren(...entries.map(([id,text])=>{const option=node('option','',text);option.value=id;return option;}));
    select.value=entries.some(([id])=>id===value)?value:entries[0]?.[0]??'';
  }
  renderSelectors(){
    const entries=this.curves.map(curve=>[curve.id,`${curveName(curve)} · ${isBuiltinCurve(curve)?'built-in':'custom'}`]);
    this.options(this.curve.input,entries,this.selected);this.options(this.compare.input,[['','No comparison'],...entries],this.compared);this.compared=this.compare.input.value;
    this.options(this.measurement.input,this.snapshots.map(snapshot=>[snapshot.id,`${words(snapshot.label)||'Unnamed snapshot'} · ${timeText(snapshot.recorded_at)}`]),this.measurement.input.value);
  }
  renderCurve(){
    const curve=this.current,compare=this.curves.find(item=>item.id===this.compared&&item!==curve)||null,table=node('div'),highest=curve.points.reduce((a,b)=>b.db>a.db?b:a),lowest=curve.points.reduce((a,b)=>b.db<a.db?b:a);
    const head=node('div','tuning-audit-curve-head');head.append(node('strong','',curveName(curve)),pill(isBuiltinCurve(curve)?'Built-in':'Custom'),node('code','',curve.id));
    renderTable(table,{caption:'Breakpoints',columns:['Frequency','Level'],rows:curve.points.map(point=>[frequencyText(point.freq_hz),signed(point.db)])});
    this.curveView.replaceChildren(head,...(words(curve.description)?[node('p','tuning-audit-description',words(curve.description))]:[]),targetChart(curve,compare),
      facts([['Breakpoints',String(curve.points.length)],['Highest',`${signed(highest.db)} at ${frequencyText(highest.freq_hz)}`],['Lowest',`${signed(lowest.db)} at ${frequencyText(lowest.freq_hz)}`]]),table);
  }
  renderPlan(){
    this.planView.replaceChildren();if(this.planMessage)this.planView.append(node('p','hint',this.planMessage));
    if(!this.plan)return;
    const plan=this.plan,result=validatePeqPlan(plan);this.planView.append(badges(peqSafetyBadges(result),'Speaker-safety checks of this plan'));
    if(!result.ok){
      const alert=node('div','tuning-audit-warning'),problems=node('ul');alert.setAttribute('role','alert');problems.append(...result.violations.map(({message})=>node('li','',`${message}.`)));
      alert.append(node('strong','','Safety violation: do not use this plan.'),problems);this.planView.append(alert);
    }
    if(result.bands.length)this.planView.append(this.planTable(result.bands));else if(result.ok)this.planView.append(node('p','hint','No cut is needed: no peak stands out above the target.'));
    if(result.ok)this.planView.append(facts([['Error before',finite(plan.before_rms_error_db)?`${plan.before_rms_error_db.toFixed(1)} dB`:'—'],['Error after',finite(plan.after_rms_error_db)?`${plan.after_rms_error_db.toFixed(1)} dB`:'—'],
      ['Highest peak before',signed(plan.max_peak_before_db)],['Highest peak after',signed(plan.max_peak_after_db)]]),node('p','hint','A preview, predicted and not measured. Nothing was applied.'));
  }
  planTable(bands){
    const scroll=node('div','chart-table-scroll'),table=node('table','tuning-audit-peq'),head=node('thead'),body=node('tbody'),line=node('tr');scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label','Filters of the plan');
    line.append(...['Band','Frequency','Cut','Q','Safety'].map(text=>{const cell=node('th','',text);cell.setAttribute('scope','col');return cell;}));head.append(line);
    body.append(...bands.map(band=>{
      const row=node('tr',band.safe?'':'violation'),number=node('th','',String(band.number)),status=node('td');number.setAttribute('scope','row');
      status.append(pill(band.safe?'Within limits':`Violation: ${band.violations.map(({message})=>message).join('; ')}`,band.safe?'ok':'warn'));
      row.append(number,node('td','',frequencyText(band.freq_hz)),node('td','',signed(band.gain_db,2)),node('td','',finite(band.q)?String(band.q):'—'),status);return row;
    }));
    table.append(node('caption','','Filters'),head,body);const wrap=node('div','chart-table');scroll.append(table);wrap.append(scroll);return wrap;
  }
  renderAudit(){
    this.auditView.replaceChildren();this.auditView.setAttribute('aria-busy',String(this.generating));
    if(this.auditMessage){const message=node('p','hint',this.auditMessage);message.setAttribute('role','status');this.auditView.append(message);}
    const {report,inspection}=this;if(!report)return;
    const grade=auditGrade(report),head=node('div','tuning-audit-head'),shared={verified:['✓ Verified share-safe','ok'],blocked:['✕ Blocked: not safe to share','warn'],unverified:['? Unverified: do not share','warn']}[inspection.state];
    const share=node('span',`tuning-audit-share ${shared[1]}`,shared[0]);share.setAttribute('role','status');head.append(share,node('span',`tuning-audit-grade ${grade.state}`,grade.label));this.auditView.append(head);
    if(!inspection.safe){
      const alert=node('div','tuning-audit-warning'),reasons=node('ul');alert.setAttribute('role','alert');reasons.append(...inspection.reasons.map(({message})=>node('li','',message)));
      alert.append(node('strong','','Copy and download are off.'),reasons,node('p','','Recognized secrets are masked on this page. Do not take a screenshot of this report for others.'));this.auditView.append(alert);
    }
    const cards=node('ul','tuning-audit-posture');cards.setAttribute('aria-label','Speaker-safety posture');
    for(const {id,title,limit,state,text} of auditPosture(report)){const card=node('li',`posture-${id} ${state}`);card.append(node('strong','',title),pill(text,state),node('span','hint',limit));cards.append(card);}
    const row=node('div','tuning-audit-actions');row.append(this.copyButton,this.downloadButton);this.auditView.append(cards,row);
    if(!this.markdown)this.auditView.append(node('p','hint','The server sent no Markdown, so there is nothing to copy.'));
    else if(this.exportable){const preview=node('details','tuning-audit-markdown');preview.open=this.fallback;preview.append(node('summary','','Markdown'),node('pre','',this.markdown));this.auditView.append(preview);}
    this.renderFindings(report);this.renderSections(report);
  }
  renderFindings(report){
    const findings=list(report.findings).filter(record),shown=findings.slice(0,MAX_FINDINGS),omitted=findings.length-shown.length+(finite(report.findings_omitted)?report.findings_omitted:0),ul=node('ul','tuning-audit-findings');
    this.auditView.append(node('h4','','Findings'));if(!findings.length){this.auditView.append(node('p','hint','No findings.'));return;}
    for(const finding of shown){
      const known=Object.hasOwn(SEVERITIES,String(finding.severity)),item=node('li',`tuning-audit-finding ${known?finding.severity:'unknown'}`),severe=['critical','error'].includes(finding.severity);
      item.append(pill(known?SEVERITIES[finding.severity]:'Unknown severity',severe?'warn':finding.severity==='warning'?'unknown':''),node('strong','',maskSecrets(words(finding.title)||'Untitled finding')));
      if(words(finding.detail))item.append(node('p','',maskSecrets(finding.detail)));if(words(finding.recommendation))item.append(node('p','',`What to do: ${maskSecrets(finding.recommendation)}`));ul.append(item);
    }
    this.auditView.append(ul);if(omitted>0)this.auditView.append(node('p','hint',`${omitted} more findings are not listed.`));
  }
  renderSections(report){
    const domains=record(report.domains)?report.domains:{},sections=[...Object.entries(domains).filter(([,value])=>record(value)),...(record(report.sources)?[['sources',report.sources]]:[])];
    for(const [key,section] of sections){
      const details=node('details','tuning-audit-domain'),title=Object.hasOwn(DOMAINS,key)?DOMAINS[key]:maskSecrets(label(key)),state=Object.hasOwn(STATUSES,String(section.status))?` · ${STATUSES[section.status]}`:'';
      details.append(node('summary','',`${title}${state}`),facts(Object.entries(section).filter(([name])=>name!=='status').map(([name,value])=>[maskSecrets(label(name)),SECRET_KEY.test(name)&&value?REDACTED:maskSecrets(valueText(value))])));this.auditView.append(details);
    }
  }
}
