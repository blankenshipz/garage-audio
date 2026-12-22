// A viewer for measurement results the user already has: measure_get, room_compare_to_target or a
// host measurement.json. Everything happens in this page; nothing is uploaded or stored.
import {renderPlot,renderBandChart,renderTable} from './plot.js';
export const MAX_REPORT_BYTES=262144;
const MAX_LIST=20000,MAX_BANDS=64,MAX_DEPTH=32,TABLE_ROWS=200;
export const NO_DECAY='This measurement has no decay data (REW sweeps, imports, averages and older records do not).';
export const NO_DISTORTION='This measurement has no distortion data (REW sweeps, imports, averages and older records do not).';
const COMPARISON_HINT=' A target comparison never includes it; load the measure_get result of the same measurement.';
const NO_CURVE={
  comparison:'This comparison has no curves.',
  file:'measurement.json does not contain the response curve. Load the measure_get result with include_points.',
  measurement:'This result has no curve points. Run measure_get again with include_points.'};
const isObject=value=>value!==null&&typeof value==='object'&&!Array.isArray(value);
const fail=message=>{throw new Error(message);};
const string=(value,limit=300)=>typeof value==='string'&&value.trim()?value.trim().slice(0,limit):null;
// null stays null: "not measurable" or "unknown", never zero.
function number(value,name,{min=-Infinity}={}) {
  if(value===null||value===undefined)return null;
  if(typeof value!=='number'||!Number.isFinite(value)||value<min)fail(`${name} must be a finite number${min===0?', zero or more':''}, or null.`);
  return value;
}
function frequency(value,name) {
  if(typeof value!=='number'||!Number.isFinite(value)||value<=0)fail(`${name} must be a frequency above 0 Hz.`);
  return value;
}
function object(value,name) {
  if(value===null||value===undefined)return null;
  return isObject(value)?value:fail(`${name} must be an object.`);
}
function list(value,name,limit) {
  if(!Array.isArray(value))fail(`${name} must be a list.`);
  return value.length>limit?fail(`${name} has more than ${limit} entries.`):value;
}
// Every number and list in the document, also in the parts this page does not show.
function checkTree(root) {
  const queue=[[root,0]];
  while(queue.length){
    const [value,depth]=queue.pop();
    if(typeof value==='number'&&!Number.isFinite(value))fail('The report contains a number that is not finite.');
    if(value===null||typeof value!=='object')continue;
    if(depth>=MAX_DEPTH)fail('The report is nested too deeply.');
    if(Array.isArray(value))list(value,'A list in the report',MAX_LIST);
    for(const child of Object.values(value))queue.push([child,depth+1]);
  }
}
function curve(value,name,frequencyKey,levelKey) {
  if(value===null||value===undefined)return [];
  return list(value,name,MAX_LIST).map((point,i)=>{
    if(!isObject(point))fail(`${name}[${i}] must be an object.`);
    const db=number(point[levelKey],`${name}[${i}].${levelKey}`);
    return {frequency_hz:frequency(point[frequencyKey],`${name}[${i}].${frequencyKey}`),db:db===null?fail(`${name}[${i}].${levelKey} is missing.`):db};
  }).sort((a,b)=>a.frequency_hz-b.frequency_hz);
}
export function decayRows(decay) {
  const bands=Object.entries(object(decay,'decay')||{});
  if(bands.length>MAX_BANDS)fail(`decay has more than ${MAX_BANDS} bands.`);
  return bands.map(([key,value])=>{
    if(!/^\d{1,6}(\.\d{1,3})?$/.test(key))fail('decay must list its bands by centre frequency, for example "1000.0".');
    const band=object(value,`decay["${key}"]`)||{},read=(name,options)=>number(band[name],`decay["${key}"].${name}`,options);
    return {freq_hz:frequency(Number(key),`decay["${key}"]`),edt_s:read('edt_s',{min:0}),t20_s:read('t20_s',{min:0}),t30_s:read('t30_s',{min:0}),
      decay_range_db:read('decay_range_db'),filter_limited:band.filter_limited===true};
  }).sort((a,b)=>a.freq_hz-b.freq_hz);
}
export function distortionRows(distortion) {
  const data=object(distortion,'distortion');
  if(!data)return {rows:[],summary:null};
  const rows=list(data.bands??[],'distortion.bands',MAX_BANDS).map((band,i)=>{
    const name=`distortion.bands[${i}]`;if(!isObject(band))fail(`${name} must be an object.`);
    const row={freq_hz:frequency(band.freq_hz,`${name}.freq_hz`),h2_db:number(band.h2_db,`${name}.h2_db`),h3_db:number(band.h3_db,`${name}.h3_db`)};
    for(const key of ['h2_percent','h2_floor_percent','h3_percent','h3_floor_percent','thd_percent'])row[key]=number(band[key],`${name}.${key}`,{min:0});
    return row;
  }).sort((a,b)=>a.freq_hz-b.freq_hz);
  const source=object(data.summary,'distortion.summary');
  if(!source)return {rows,summary:null};
  const read=key=>number(source[key],`distortion.summary.${key}`,{min:0}),range=source.band_hz??null;
  if(range!==null&&list(range,'distortion.summary.band_hz',2).length!==2)fail('distortion.summary.band_hz must be two frequencies.');
  return {rows,summary:{band_hz:range?.map(f=>frequency(f,'distortion.summary.band_hz'))??null,bands_evaluated:read('bands_evaluated')??0,bands_measured:read('bands_measured')??0,
    median_thd_percent:read('median_thd_percent'),max_thd_percent:read('max_thd_percent'),max_thd_freq_hz:read('max_thd_freq_hz')}};
}
// JSON text or an already parsed object to one view model. Throws an Error whose message is for the user.
export function parseReport(input) {
  let data=input;
  if(typeof input==='string'){
    if(input.length>MAX_REPORT_BYTES||new TextEncoder().encode(input).length>MAX_REPORT_BYTES)fail('The report is larger than 256 KiB.');
    if(!input.trim())fail('Paste a report or choose a file first.');
    try{data=JSON.parse(input.replace(/^\ufeff/,''));}catch{fail('This is not valid JSON. Copy the complete result, from the first { to the last }.');}
  }
  if(!isObject(data))fail('The report must be a JSON object.');
  checkTree(data);
  if(data.ok===false)fail('This is an error reply, not a measurement.');
  if(data.ok===true&&'result' in data)data=isObject(data.result)?data.result:fail('The result in this reply is not a measurement.');
  const comparison='target_curve' in data||'measured_curve' in data,plot=object(data.plot,'plot')||{};
  // In a measure_get result plot.points is the number of points; the curve itself is the points list.
  const rawPoints=data.points??(Array.isArray(plot.points)?plot.points:null);
  if(!comparison&&rawPoints===null&&!['plot','decay','distortion','artifact_id'].some(key=>key in data))
    fail('This JSON is not a measurement report. Use a measure_get or room_compare_to_target result, or a measurement.json file.');
  const settings=isObject(data.settings)?data.settings:{};
  // Only the builtin engine applies settings.smoothing; a REW curve is as REW exported it. A plot block already says what is known.
  const settingsSmoothing=!('plot' in data)&&settings.backend==='builtin'?settings.smoothing:null;
  return {
    kind:comparison?'comparison':'group_delay_ms' in data||!('plot' in data)&&rawPoints===null?'file':'measurement',
    id:string(data.measurement_id??data.id,120),label:string(data.label,120),channel:string(data.channel,40),
    measured:comparison?curve(data.measured_curve,'measured_curve','freq_hz','measured_db'):curve(rawPoints,'points','frequency_hz','db'),
    target:curve(data.target_curve,'target_curve','freq_hz','target_db'),
    targetName:string(data.target_name),targetDescription:string(data.target_description),
    units:string(data.curve_units)??string(plot.units)??string(data.units),
    smoothing:string(plot.smoothing,40)??string(comparison?data.smoothing:settingsSmoothing,40),
    smoothingOctaves:number(data.smoothing_octaves??plot.smoothing_octaves,'smoothing_octaves',{min:0}),smoothingNote:string(plot.smoothing_note),
    gridPerOctave:number(data.grid_points_per_octave??plot.grid_points_per_octave,'grid_points_per_octave',{min:0}),grid:string(plot.grid,40),
    levelReference:string(plot.level_reference),referenceMethod:string(data.reference_method,80),referenceOffsetDb:number(data.reference_offset_db,'reference_offset_db'),
    decay:decayRows(data.decay),distortion:distortionRows(data.distortion)};
}
export function overlaySeries(report) {
  const series=[];
  if(report.measured.length)series.push({label:'Measured',points:report.measured});
  if(report.target.length)series.push({label:`Target${report.targetName?` · ${report.targetName}`:''}`,points:report.target,dash:'6 4'});
  return series;
}
const short=(value,digits=3)=>String(Number(value.toPrecision(digits)));
function smoothingText({smoothing,smoothingOctaves:octaves,smoothingNote:note}) {
  if(smoothing==='none'||smoothing===null&&octaves===0)return 'No smoothing';
  if(smoothing!==null)return `${smoothing}-octave smoothing`;
  if(octaves!==null){const part=Math.round(1/octaves);return `${part>=1&&Math.abs(octaves*part-1)<.01?`1/${part}`:short(octaves)}-octave smoothing`;}
  return note?`Smoothing ${note.startsWith('unknown')?note:`unknown: ${note}`}`:'Smoothing unknown';
}
export function plotCaption(report) {
  const {targetName:name,targetDescription:description,referenceMethod:method,referenceOffsetDb:offset}=report;
  const parts=[smoothingText(report),report.gridPerOctave?`Grid: ${short(report.gridPerOctave)} points per octave`:`Grid: ${report.grid||'unknown'}`];
  if(report.target.length||name)parts.push(`Target: ${name||'not named'}${description&&description!==name?` (${description})`:''}`);
  parts.push(`Units: ${report.units||'not reported'}`);
  parts.push(report.levelReference?`Level: ${report.levelReference}`:
    method?`Level: not normalised; the target is placed at the measured reference level (${method}${offset===null?'':`, ${short(offset)} dB`})`:'Level: normalisation not reported');
  return parts.map(part=>part.replace(/\.$/,'')).join('. ')+'.';
}
const seconds=value=>`${value.toFixed(2)} s`,percent=value=>value<.001?'< 0.001 %':`${short(value)} %`,hertz=value=>`${short(value,5)} Hz`,decibel=value=>`${value.toFixed(1)} dB`;
export function distortionSummary(summary) {
  if(!summary)return 'The report has no distortion summary.';
  const {band_hz:band,bands_evaluated:evaluated,bands_measured:measured,median_thd_percent:median,max_thd_percent:max,max_thd_freq_hz:at}=summary;
  const where=`${band?`${hertz(band[0])} to ${hertz(band[1])}, `:''}${measured} of ${evaluated} bands measurable`;
  return median===null?`Median distortion: not measurable (${where}).`:
    `Median distortion ${percent(median)}${max===null?'':`, highest ${percent(max)}${at===null?'':` at ${hertz(at)}`}`} (${where}). H2 and H3 only.`;
}
// The table of a dense curve shows every nth point and says so.
export function curveTable(report) {
  const base=report.measured.length?report.measured:report.target,step=Math.ceil(base.length/TABLE_ROWS)||1,both=report.measured.length&&report.target.length;
  const targets=new Map(report.target.map(point=>[point.frequency_hz,point.db]));
  const cell=value=>value===undefined?'—':{value,format:decibel},rows=base.filter((_,i)=>i%step===0).map(point=>[hertz(point.frequency_hz),cell(point.db),...(both?[cell(targets.get(point.frequency_hz))]:[])]);
  return {caption:`Frequency response${step>1?` · one in ${step} of ${base.length} points`:''}`,columns:['Frequency',...(both?['Measured','Target']:[report.measured.length?'Measured':'Target'])],rows};
}
async function readFile(file) {
  if(file.size>MAX_REPORT_BYTES)fail('The report is larger than 256 KiB.');
  const bytes=await file.arrayBuffer();
  try{return new TextDecoder('utf-8',{fatal:true}).decode(bytes);}catch{return fail('The file is not UTF-8 text.');}
}
const node=(tag,text,className)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(className)el.className=className;return el;};
export class ReportPanel {
  constructor({host}) {
    this.generation=0;host.className='card measure-report';host.id='measurement-report';host.setAttribute('aria-labelledby','measurement-report-title');this.el=host;
    const title=node('h2','View a measurement report');title.id='measurement-report-title';
    const fileLabel=node('label','Report file (.json, up to 256 KiB)');this.file=node('input');this.file.type='file';this.file.accept='.json,application/json';this.file.id='report-file';fileLabel.append(this.file);
    const paste=node('details'),textLabel=node('label','Report JSON');this.input=node('textarea');this.input.id='report-text';this.input.rows=6;this.input.spellcheck=false;textLabel.append(this.input);
    this.show=node('button','Show report');this.show.type='button';this.show.id='report-show';paste.append(node('summary','Paste JSON instead'),textLabel,this.show);
    this.status=node('p',undefined,'report-status');this.status.setAttribute('role','status');
    this.remove=node('button','Clear report');this.remove.type='button';this.remove.id='report-clear';
    this.output=node('div',undefined,'report-output');
    this.file.onchange=()=>this.loadFile(this.file.files?.[0]);this.show.onclick=()=>this.load(this.input.value);this.remove.onclick=()=>{this.clear();this.file.focus?.();};
    host.append(title,node('p','Open a measure_get result (with include_points), a room_compare_to_target result, or a measurement.json file. It stays in this page: nothing is uploaded or stored.','hint'),fileLabel,paste,this.status,this.remove,this.output);
    this.clear();
  }
  setAuthenticated(authenticated){this.el.hidden=!authenticated;if(!authenticated)this.clear();}
  // Also makes a file that is still being read arrive too late.
  clear(){this.generation++;this.report=null;this.file.value='';this.input.value='';this.say('');this.output.replaceChildren();this.remove.hidden=true;}
  say(message,error=false){this.status.textContent=message;this.status.className=error?'report-status error-text':'report-status';}
  async loadFile(file) {
    if(!file)return;
    const generation=++this.generation;let text;this.file.value='';  // so that the same file can be chosen again
    try{text=await readFile(file);}
    catch(e){if(generation===this.generation)this.refuse(e.message||'The file could not be read.');return;}
    if(generation===this.generation)this.load(text);
  }
  refuse(message){this.report=null;this.output.replaceChildren();this.remove.hidden=true;this.say(message,true);}
  load(input) {
    this.generation++;
    let report;try{report=parseReport(input);}catch(e){this.refuse(e.message);return;}
    this.report=report;this.remove.hidden=false;
    this.say(['Showing',report.label||report.channel||'a measurement',report.id&&`· ID ${report.id}`].filter(Boolean).join(' '));
    this.output.replaceChildren(this.response(report),this.decay(report),this.distortion(report));
  }
  section(title){const section=node('section',undefined,'report-section'),plot=node('div',undefined,'plot report-plot'),table=node('div');section.append(node('h3',title));return {section,plot,table};}
  response(report) {
    const {section,plot,table}=this.section(report.target.length?'Frequency response and target':'Frequency response'),series=overlaySeries(report);
    if(!series.length){section.append(node('p',NO_CURVE[report.kind],'hint'));return section;}
    renderPlot(plot,series,report.target.length?'Measured frequency response (solid) and target (dashed)':'Measured frequency response',{yLabel:'dB',caption:plotCaption(report)});
    renderTable(table,curveTable(report));section.append(plot,table);
    if(!report.target.length)section.append(node('p','No target in this report. Load a room_compare_to_target result to see one.','hint'));
    return section;
  }
  decay(report) {
    const {section,plot,table}=this.section('Decay times'),rows=report.decay;
    if(!rows.length){section.append(node('p',NO_DECAY+(report.kind==='comparison'?COMPARISON_HINT:''),'hint'));return section;}
    const limited=rows.map(row=>row.filter_limited),keys=[['EDT','edt_s'],['T20','t20_s'],['T30','t30_s']];
    renderBandChart(plot,{title:'Schroeder decay times EDT, T20 and T30 per octave band',bands:rows.map(row=>row.freq_hz),yLabel:'Seconds for 60 dB',xLabel:'Octave band, Hz',format:seconds,
      series:keys.map(([label,key])=>({label,values:rows.map(row=>row[key]),limited})),limitedLabel:'Hollow: upper bound, limited by the octave filter',empty:'No octave band has a measurable decay.',
      caption:'One microphone position; not a standard reverberation-time measurement. A gap means not measurable.'});
    renderTable(table,{caption:'Decay times per octave band',columns:['Octave band','EDT','T20','T30','Decay range'],
      rows:rows.map(row=>[hertz(row.freq_hz),...keys.map(([,key])=>({value:row[key],limited:row.filter_limited,format:seconds})),{value:row.decay_range_db,format:decibel}])});
    section.append(plot,table);return section;
  }
  distortion(report) {
    const {section,plot,table}=this.section('Harmonic distortion'),{rows,summary}=report.distortion;
    if(!rows.length){section.append(node('p',NO_DISTORTION+(report.kind==='comparison'?COMPARISON_HINT:''),'hint'));return section;}
    const column=key=>rows.map(row=>row[key]);
    renderBandChart(plot,{title:'Second and third harmonic distortion in percent against the fundamental frequency',bands:column('freq_hz'),yLabel:'% of fundamental, log scale',xLabel:'Fundamental, Hz',log:true,format:percent,reference:{value:5,label:'5 %'},
      series:[{label:'H2',values:column('h2_percent'),slot:0},{label:'H3',values:column('h3_percent'),slot:1},{label:'H2 noise floor',values:column('h2_floor_percent'),slot:0,noise:true},{label:'H3 noise floor',values:column('h3_floor_percent'),slot:1,noise:true}],
      empty:'No band has a measurable harmonic.',caption:'Whole chain at this sweep level: amplifier, speaker, room and microphone. A gap means not measurable above the noise floor. A median above 5 % usually means overload or a fault.'});
    renderTable(table,{caption:'Harmonic distortion per fundamental frequency',columns:['Fundamental','H2','H2 floor','H3','H3 floor','H2 + H3'],
      rows:rows.map(row=>[hertz(row.freq_hz),...['h2_percent','h2_floor_percent','h3_percent','h3_floor_percent','thd_percent'].map(key=>({value:row[key],format:percent}))])});
    section.append(node('p',distortionSummary(summary),'report-summary'),plot,table);return section;
  }
}
