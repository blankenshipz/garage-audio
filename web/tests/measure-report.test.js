import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {El} from './dom.js';
import {parseReport,decayRows,distortionRows,overlaySeries,plotCaption,distortionSummary,curveTable,ReportPanel,MAX_REPORT_BYTES,NO_DECAY,NO_DISTORTION} from '../measure-report.js';

// The shapes of garage_audio/ops_mcp: measure.get_measurement, room.compare_to_target and measure._store.
const band=(edt_s,t20_s,t30_s,filter_limited=false)=>({edt_s,t20_s,t30_s,decay_range_db:48.2,filter_limited});
const DECAY={'16.0':null,'31.5':null,'63.0':band(.31,.42,null,true),'125.0':band(.28,.35,.36),'250.0':null,'1000.0':band(.2,.22,.24),'16000.0':band(null,null,null,null)};
const harmonic=(freq_hz,h2,h3)=>({freq_hz,h2_db:h2&&-40,h2_percent:h2,h2_floor_percent:.05,h3_db:h3&&-50,h3_percent:h3,h3_floor_percent:.04,thd_percent:h2??h3});
const DISTORTION={bands:[harmonic(99.2,1.2,.3),harmonic(125,null,.2),harmonic(157.5,.8,null),{...harmonic(8000,null,null),h2_floor_percent:null,h3_floor_percent:null}],
  summary:{band_hz:[99.2,157.5],bands_evaluated:3,bands_measured:3,median_thd_percent:.8,max_thd_percent:1.237,max_thd_freq_hz:99.2}};
const PLOT={units:'dB re digital transfer',units_kind:'relative_db',estimated_spl:null,smoothing:'1/48',smoothing_octaves:1/48,smoothing_note:'fractional-octave power smoothing',grid:'logarithmic',grid_points_per_octave:48,
  freq_range_hz:[20,20000],points:3,level_reference:'0 dB = capture level equals play level (digital transfer); not normalised to a target or passband',calibration_applied:true,calibration_id:'c'};
const GET={id:'m1',label:'left seat',channel:'left',artifact_id:'a',settings:{smoothing:'1/48',backend:'builtin'},plot:PLOT,points:[20,200,2000].map((f,i)=>({frequency_hz:f,db:-30-i,phase_deg:0})),decay:DECAY,distortion:DISTORTION};
const COMPARE={measurement_id:'m1',channel:'left',reference_offset_db:-31.25,reference_method:'passband_200_2000',target_name:'tilt',target_description:'-1 dB/octave tilt around 1 kHz',
  target_curve:[100,200,400].map(freq_hz=>({freq_hz,target_db:-31})),measured_curve:[100,200,400].map(freq_hz=>({freq_hz,measured_db:-30})),curve_units:'dB, relative',smoothing_octaves:.1667,grid_points_per_octave:12};
const FILE={artifact_id:'a',channel:'sub',label:'sub seat',settings:{smoothing:'1/12',backend:'builtin'},units:'dB re digital transfer',decay:DECAY,distortion:DISTORTION,group_delay_ms:[1,2],files:['response.frd']};
const json=JSON.stringify,settle=()=>new Promise(resolve=>setImmediate(resolve));
function panel(){const host=new El('section'),view=new ReportPanel({host});view.setAuthenticated(true);return {host,view};}

test('measure_get: curve, decay and distortion',()=>{
  const report=parseReport(json(GET));
  assert.equal(report.kind,'measurement');assert.equal(report.id,'m1');assert.deepEqual(report.measured[0],{frequency_hz:20,db:-30});
  assert.deepEqual(overlaySeries(report).map(s=>[s.label,s.dash]),[['Measured',undefined]]);assert.equal(report.decay.length,7);assert.equal(report.distortion.rows.length,4);
});
test('measure_get without include_points: plot.points is a count, not a curve',()=>{
  const {points,...rest}=GET,report=parseReport(rest);assert.equal(report.kind,'measurement');assert.deepEqual(report.measured,[]);
  const {host,view}=panel();view.load(json(rest));assert.match(host.text(),/again with include_points/);
});
test('room_compare_to_target: solid measured and dashed target',()=>{
  const report=parseReport(json(COMPARE)),series=overlaySeries(report);
  assert.equal(report.id,'m1');assert.deepEqual(series.map(s=>[s.label,s.dash]),[['Measured',undefined],['Target · tilt','6 4']]);assert.deepEqual(series[1].points[0],{frequency_hz:100,db:-31});
});
test('measurement.json has no ID and no curve but shows decay and distortion',()=>{
  const report=parseReport(json(FILE));assert.equal(report.kind,'file');assert.equal(report.id,null);assert.equal(report.decay.length,7);
  const {host,view}=panel();view.load(json(FILE));assert.match(host.text(),/does not contain the response curve/);assert.equal(host.withClass('chart-legend').length,2);
  assert.equal(parseReport({...FILE,decay:null,distortion:null}).kind,'file');
});
test('the result envelope is unwrapped; an error reply is refused',()=>{
  assert.deepEqual(parseReport(json({ok:true,result:GET})),parseReport(GET));assert.deepEqual(parseReport('\ufeff'+json(COMPARE)),parseReport(COMPARE));
  assert.throws(()=>parseReport({ok:false,error:{code:'x'}}),/error reply/);assert.throws(()=>parseReport({ok:true,result:[]}),/not a measurement/);
});
test('decay rows are sorted by frequency and keep null',()=>{
  const rows=decayRows(DECAY);assert.deepEqual(rows.map(r=>r.freq_hz),[16,31.5,63,125,250,1000,16000]);
  assert.deepEqual(rows[0],{freq_hz:16,edt_s:null,t20_s:null,t30_s:null,decay_range_db:null,filter_limited:false});
  assert.equal(rows[2].filter_limited,true);assert.equal(rows[2].t30_s,null);assert.equal(rows[6].filter_limited,false);assert.deepEqual(decayRows(null),[]);
});
test('distortion rows keep null; the summary sentence never turns it into zero',()=>{
  const {rows,summary}=distortionRows(DISTORTION);assert.equal(rows[1].h2_percent,null);assert.equal(rows[1].h2_floor_percent,.05);assert.equal(rows[3].thd_percent,null);
  assert.equal(distortionSummary(summary),'Median distortion 0.8 %, highest 1.24 % at 99.2 Hz (99.2 Hz to 157.5 Hz, 3 of 3 bands measurable). H2 and H3 only.');
  const none=distortionRows({bands:[],summary:{band_hz:null,bands_evaluated:0,bands_measured:0,median_thd_percent:null,max_thd_percent:null,max_thd_freq_hz:null}}).summary;
  assert.equal(distortionSummary(none),'Median distortion: not measurable (0 of 0 bands measurable).');assert.deepEqual(distortionRows(undefined),{rows:[],summary:null});
});
test('malformed, empty, oversized and foreign input is refused with a reason',()=>{
  assert.throws(()=>parseReport('{"points":['),/not valid JSON/);assert.throws(()=>parseReport('{"points":NaN}'),/not valid JSON/);assert.throws(()=>parseReport('  '),/Paste a report/);
  assert.throws(()=>parseReport(' '.repeat(MAX_REPORT_BYTES+1)),/larger than 256 KiB/);assert.throws(()=>parseReport(json({label:'é'.repeat(MAX_REPORT_BYTES/2)})),/larger than 256 KiB/);
  for(const input of ['[]','null','3'])assert.throws(()=>parseReport(input),/must be a JSON object/);assert.throws(()=>parseReport('{"profile":{}}'),/not a measurement report/);
});
test('numbers must be finite and in range; lists and nesting are bounded',()=>{
  assert.throws(()=>parseReport(json(GET).replace('-31','1e999')),/not finite/);assert.throws(()=>parseReport({...GET,quality:{x:NaN}}),/not finite/);
  assert.throws(()=>parseReport({points:[{frequency_hz:20,db:'<b>'}]}),/points\[0\]\.db must be a finite number/);assert.throws(()=>parseReport({points:[{frequency_hz:20,db:null}]}),/points\[0\]\.db is missing/);
  assert.throws(()=>parseReport({points:[{frequency_hz:0,db:1}]}),/above 0 Hz/);assert.throws(()=>parseReport({points:Array(20001).fill(0)}),/more than 20000/);
  assert.throws(()=>decayRows({'63.0':{t20_s:-1}}),/zero or more/);assert.throws(()=>decayRows({low:null}),/centre frequency/);
  assert.throws(()=>decayRows(Object.fromEntries(Array.from({length:65},(_,i)=>[`${i+1}.0`,null]))),/more than 64/);assert.throws(()=>distortionRows({bands:Array(65).fill({freq_hz:1})}),/more than 64/);
  let deep={};for(let i=0;i<40;i++)deep={deep};assert.throws(()=>parseReport({points:[],deep}),/nested too deeply/);
});
test('the caption states smoothing, grid, target, units and normalisation',()=>{
  assert.equal(plotCaption(parseReport(COMPARE)),'1/6-octave smoothing. Grid: 12 points per octave. Target: tilt (-1 dB/octave tilt around 1 kHz). Units: dB, relative. Level: not normalised; the target is placed at the measured reference level (passband_200_2000, -31.3 dB).');
  assert.equal(plotCaption(parseReport(GET)),'1/48-octave smoothing. Grid: 48 points per octave. Units: dB re digital transfer. Level: 0 dB = capture level equals play level (digital transfer); not normalised to a target or passband.');
  const rew=plotCaption(parseReport({points:[],plot:{smoothing:null,smoothing_octaves:null,smoothing_note:'unknown: as exported by REW',grid:'as imported',grid_points_per_octave:null}}));
  assert.equal(rew,'Smoothing unknown: as exported by REW. Grid: as imported. Units: not reported. Level: normalisation not reported.');
  assert.match(plotCaption(parseReport({...COMPARE,smoothing_octaves:0,target_name:'flat',target_description:'flat'})),/^No smoothing\. .*Target: flat\. /);
});
test('the smoothing setting is not claimed for a curve exported by REW',()=>{
  const settings={smoothing:'1/6',backend:'rew'};
  const get={...GET,source:'rew',settings,plot:{...PLOT,smoothing:null,smoothing_octaves:null,smoothing_note:'unknown: as exported by REW',grid:'as imported',grid_points_per_octave:null}};
  assert.match(plotCaption(parseReport(json(get))),/^Smoothing unknown: as exported by REW\. /);
  assert.match(plotCaption(parseReport(json({...FILE,settings}))),/^Smoothing unknown\. /);
  assert.match(plotCaption(parseReport(json({...FILE,settings:{...settings,backend:'builtin'}}))),/^1\/6-octave smoothing\. /);
});
test('the table of a dense curve is thinned and says so',()=>{
  const points=Array.from({length:480},(_,i)=>({frequency_hz:20+i,db:0})),table=curveTable(parseReport({points}));
  assert.equal(table.rows.length,160);assert.equal(table.caption,'Frequency response · one in 3 of 480 points');
});
test('the panel shows gaps, hollow markers, ≤ and "not measurable"',()=>{
  const {host,view}=panel();view.load(json(GET));const text=host.text();
  assert.match(text,/Showing left seat · ID m1/);assert.match(text,/≤ 0\.42 s/);assert.match(text,/not measurable/);assert.doesNotMatch(text,/≤ not measurable/);
  const [,decay,distortion]=view.output.children;assert.equal(decay.find('svg')[0].withClass('hollow').length,2);
  assert.ok(decay.find('path').find(el=>el.attributes.fill==='none').attributes.d.match(/M/g).length>1);
  assert.equal(distortion.withClass('noise-floor').length,2);assert.equal(distortion.withClass('reference').length,1);assert.match(distortion.text(),/Median distortion 0\.8 %/);
  assert.equal(host.find('table').length,3);
});
test('the panel explains missing decay and distortion',()=>{
  const {host,view}=panel();view.load(json({...GET,decay:undefined,distortion:undefined}));assert.ok(host.text().includes(NO_DECAY));assert.ok(host.text().includes(NO_DISTORTION));
  assert.doesNotMatch(host.text(),/target comparison never/);view.load(json(COMPARE));assert.match(host.text(),/target comparison never includes it/);
  assert.equal(NO_DECAY,'This measurement has no decay data (REW sweeps, imports, averages and older records do not).');
});
test('an invalid report replaces the previous one with the reason',()=>{
  const {host,view}=panel();view.load(json(GET));view.load('{');assert.match(view.status.textContent,/not valid JSON/);assert.match(view.status.className,/error-text/);
  assert.equal(host.find('table').length,0);assert.equal(view.report,null);
});
test('a file is read in the page; size and encoding are checked',async()=>{
  const {view}=panel(),file=(bytes,size=bytes.length)=>({name:'measurement (1).json',size,arrayBuffer:async()=>bytes.buffer});
  await view.loadFile(file(new TextEncoder().encode(json(FILE))));assert.equal(view.report.label,'sub seat');
  await view.loadFile(file(new Uint8Array(1),MAX_REPORT_BYTES+1));assert.match(view.status.textContent,/larger than 256 KiB/);
  await view.loadFile(file(new Uint8Array([0xff,0xfe])));assert.match(view.status.textContent,/not UTF-8/);
});
test('lock clears everything, also a file still being read',async()=>{
  const {host,view}=panel();view.input.value=json(GET);view.load(view.input.value);let finish;
  view.loadFile({size:10,arrayBuffer:()=>new Promise(resolve=>{finish=()=>resolve(new TextEncoder().encode(json(FILE)).buffer);})});
  view.setAuthenticated(false);assert.equal(host.hidden,true);assert.equal(view.input.value,'');assert.equal(view.report,null);assert.equal(view.output.children.length,0);
  finish();await settle();assert.equal(view.report,null);assert.equal(view.output.children.length,0);
  view.setAuthenticated(true);assert.equal(host.hidden,false);assert.equal(view.status.textContent,'');
});
test('names in a report stay text, and the module neither stores nor sends anything',()=>{
  const {host,view}=panel();view.load(json({...COMPARE,target_name:'<img src=x>'}));assert.ok(host.text().includes('Target · <img src=x>'));assert.equal(host.find('img').length,0);
  const source=readFileSync(new URL('../measure-report.js',import.meta.url),'utf8');
  assert.doesNotMatch(source,/innerHTML|outerHTML|insertAdjacentHTML|localStorage|sessionStorage|https?:\/\/|fetch\(|\.operation\(/);
  const app=readFileSync(new URL('../app.js',import.meta.url),'utf8');
  assert.match(app,/\$\('stage-calibration'\)\.append\(reportHost,fileOnly\)/);assert.match(app,/reportPanel\?\.setAuthenticated\(authenticated\)/);assert.doesNotMatch(app,/operatorOnly\([^)]*reportHost/);
});
