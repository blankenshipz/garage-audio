// Acoustic history: saved room measurements, drift from the reference, and a before/after comparison.
// It reads and pins snapshots; it never plays sound or changes the DSP. Labels, tags, notes and
// explanations are untrusted, so every text goes into the page as textContent, never as markup.
import {renderTable} from './plot.js';
const NS='http://www.w3.org/2000/svg';
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el;};
const svgNode=(tag,attrs={},text)=>{const el=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));if(text!==undefined)el.textContent=text;return el;};
const button=(text,onclick,className='')=>{const el=node('button',className,text);el.type='button';el.onclick=onclick;return el;};

// ---- text ----
export function signed(value,digits=1,unit=' dB'){
  if(!finite(value))return '—';
  const rounded=Number(value.toFixed(digits));
  return `${rounded>0?'+':rounded<0?'−':''}${Math.abs(rounded).toFixed(digits)}${unit}`;
}
export function frequencyText(hz){return !finite(hz)?'—':hz>=1000?`${Number((hz/1000).toFixed(2))} kHz`:`${Number(hz.toFixed(1))} Hz`;}
export function timeText(value){const at=new Date(value);return typeof value!=='string'||Number.isNaN(at.getTime())?String(value??'Time not recorded'):at.toLocaleString();}
// The stored metrics win. Without them the bands still tell the average and the spread.
export function snapshotLevels(snapshot){
  const metrics=snapshot?.metrics||{},levels=(Array.isArray(snapshot?.bands)?snapshot.bands:[]).map(band=>band?.db).filter(finite);
  const average=finite(metrics.avg_spl_db)?metrics.avg_spl_db:levels.length?levels.reduce((sum,db)=>sum+db,0)/levels.length:null;
  const spread=finite(metrics.spread_db)?metrics.spread_db:levels.length?levels.reduce((a,b)=>Math.max(a,b))-levels.reduce((a,b)=>Math.min(a,b)):null;
  return {average,spread};
}
const METRICS={max_band_shift_db:'Largest band shift',channel_imbalance_db:'Left/right balance',sub_level_drop_db:'Subwoofer level',headroom_drop_db:'Headroom',smoothness_regression_pct:'Smoothness'};
export function metricLabel(metric){return Object.hasOwn(METRICS,metric)?METRICS[metric]:String(metric??'Unknown metric');}
const metricUnit=metric=>String(metric).endsWith('_pct')?' %':' dB';

// ---- history, drift and defaults ----
export function isReference(snapshot,referenceId){return !!snapshot&&(snapshot.pinned_reference===true||!!referenceId&&snapshot.id===referenceId);}
export function sortSnapshots(snapshots){
  return (Array.isArray(snapshots)?snapshots:[]).filter(snapshot=>snapshot&&typeof snapshot==='object'&&typeof snapshot.id==='string')
    .sort((a,b)=>String(b.recorded_at??'').localeCompare(String(a.recorded_at??''))); // stable: equal times keep the server's order
}
// Reference against the newest. When the newest is the reference itself, the one before it is "before",
// so that time always runs from before to after. Without a pin the earliest stands in, as in acoustic.drift.
export function defaultSelection(snapshots,referenceId){
  if(snapshots.length<2)return null;
  const newest=snapshots[0],reference=snapshots.find(snapshot=>isReference(snapshot,referenceId))||snapshots.at(-1);
  return {before:(reference===newest?snapshots[1]:reference).id,after:newest.id};
}
export function driftView(drift,count){
  if(count<2||drift?.status==='insufficient_data')return {state:'none',label:'No baseline yet'};
  if(drift?.status==='drift_detected')return {state:'drift',label:'Drift detected'};
  if(drift?.status==='nominal')return {state:'nominal',label:'Nominal'};
  return {state:'unknown',label:'Drift unknown'};
}
// Built from IDs, known metric names and numbers only: a snapshot label or note must not become an instruction.
export function handoffPrompt(kind,drift){
  const id=value=>/^[a-f0-9]{32}$/.test(value)?` ${value}`:'';
  const findings=(drift?.findings||[]).filter(finding=>Object.hasOwn(METRICS,finding?.metric)&&finite(finding.delta)&&finite(finding.threshold))
    .map(({metric,severity,delta,threshold})=>`- ${METRICS[metric]} (${metric}): ${signed(delta,1,metricUnit(metric))}, threshold ${threshold}${metricUnit(metric)}, ${severity==='critical'?'critical':'warning'}`);
  const facts=[`The dashboard reports room drift: acoustic snapshot${id(drift?.snapshot_id)} moved away from the reference snapshot${id(drift?.reference_id)}.`,...(findings.length?['Findings:',...findings]:[])];
  return [...facts,'',kind==='tune'
    ?'Start a guided room-tuning session to correct this. Tell me the first step and what I need to prepare. Ask me before you play any sound or apply any change.'
    :'Diagnose the likely causes and tell me what to check first. Do not change or play anything.'].join('\n');
}

// ---- chart math ----
export const FRAME={left:49,right:500,levelTop:26,levelBottom:176,deltaTop:206,deltaBottom:286};
const WIDTH=520,HEIGHT=326;
// Ticks at 1, 2 or 5 times a power of ten that enclose both values.
export function niceTicks(low,high,count=4){
  if(!(high>low)){low-=5;high+=5;}
  const raw=(high-low)/count,decade=10**Math.floor(Math.log10(raw)),step=[1,2,5,10].find(n=>n*decade>=raw*(1-1e-9))*decade;
  const first=Math.floor(low/step+1e-9),last=Math.ceil(high/step-1e-9);
  return Array.from({length:last-first+1},(_,i)=>Number(((first+i)*step).toPrecision(12)));
}
export function logPosition(frequency,low,high,left,right){return left+Math.log(frequency/low)/Math.log(high/low)*(right-left);}
export function linearPosition(value,bottomValue,topValue,bottom,top){return bottom-(value-bottomValue)/(topValue-bottomValue)*(bottom-top);}
// bands: {freq_hz, before_db, after_db, delta_db} of acoustic.compare. Levels and delta get a panel each, both in dB
// over one frequency axis: levels near 80 dB and deltas near 0 dB on one scale would flatten every curve.
// null when no band can be drawn.
export function computeAcousticChartGeometry(bands){
  const points=(Array.isArray(bands)?bands:[]).filter(band=>finite(band?.freq_hz)&&band.freq_hz>0&&[band.before_db,band.after_db,band.delta_db].some(finite)).sort((a,b)=>a.freq_hz-b.freq_hz);
  if(!points.length)return null;
  const fmin=Math.min(20,points[0].freq_hz),fmax=Math.max(20000,points.at(-1).freq_hz),{left,right}=FRAME;
  const levels=points.flatMap(point=>[point.before_db,point.after_db]).filter(finite),deltas=points.map(point=>point.delta_db).filter(finite).map(Math.abs);
  const levelTicks=levels.length?niceTicks(levels.reduce((a,b)=>Math.min(a,b)),levels.reduce((a,b)=>Math.max(a,b))):niceTicks(0,0);
  const upper=niceTicks(0,Math.max(1,...deltas),2),deltaTicks=[...upper.slice(1).reverse().map(tick=>-tick),...upper];
  const frequencyTicks=[];
  for(let decade=Math.floor(Math.log10(fmin));decade<=Math.ceil(Math.log10(fmax));decade++)for(const n of [1,2,5]){const f=Number(`${n}e${decade}`);if(f>=fmin&&f<=fmax)frequencyTicks.push(f);}
  return {points,fmin,fmax,frequencyTicks,levelTicks,deltaTicks,
    x:frequency=>logPosition(frequency,fmin,fmax,left,right),
    yLevel:db=>linearPosition(db,levelTicks[0],levelTicks.at(-1),FRAME.levelBottom,FRAME.levelTop),
    yDelta:db=>linearPosition(db,deltaTicks[0],deltaTicks.at(-1),FRAME.deltaBottom,FRAME.deltaTop)};
}
// A missing level leaves a gap; it is never drawn as zero.
export function buildCurvePath(points,key,x,y){
  let path='',open=false;
  for(const point of points){
    if(!finite(point[key])){open=false;continue;}
    path+=`${open?'L':'M'}${x(point.freq_hz).toFixed(2)},${y(point[key]).toFixed(2)}`;open=true;
  }
  return path;
}
export function nearestBand(points,frequency){
  return points.reduce((best,point)=>Math.abs(Math.log(point.freq_hz/frequency))<Math.abs(Math.log(best.freq_hz/frequency))?point:best);
}
const SERIES=[{key:'before_db',label:'Before',color:'#c08f2c',dash:'6 4'},{key:'after_db',label:'After',color:'#2a9d8f'},{key:'delta_db',label:'Delta (after − before)',color:'#a074c4'}];
const MARKED_BANDS=32,TABLE_ROWS=64;
const level=value=>finite(value)?`${value.toFixed(1)} dB`:'—';
export function renderAcousticChart(container,bands,title='Before and after frequency response, with the difference below'){
  container.replaceChildren();
  const geometry=computeAcousticChartGeometry(bands);
  if(!geometry){container.append(node('p','empty','These snapshots share no band that can be drawn.'));return null;}
  const {points,x,yLevel,yDelta,frequencyTicks,levelTicks,deltaTicks,fmin,fmax}=geometry,{left,right,levelTop,levelBottom,deltaTop,deltaBottom}=FRAME,ink={fill:'#a1a49b','font-size':11};
  const svg=svgNode('svg',{viewBox:`0 0 ${WIDTH} ${HEIGHT}`,role:'img','aria-label':title});svg.append(svgNode('title',{},title));
  for(const f of frequencyTicks){
    for(const [y1,y2] of [[levelTop,levelBottom],[deltaTop,deltaBottom]])svg.append(svgNode('line',{x1:x(f).toFixed(2),x2:x(f).toFixed(2),y1,y2,stroke:'#292e26','stroke-width':1}));
    const decade=Math.log10(f);if(f===20||f===20000||Number.isInteger(decade))svg.append(svgNode('text',{x:x(f).toFixed(2),y:303,...ink,'text-anchor':'middle'},f>=1000?`${f/1000}k`:f));
  }
  for(const [ticks,y] of [[levelTicks,yLevel],[deltaTicks,yDelta]])for(const tick of ticks){
    const zero=y===yDelta&&tick===0;
    svg.append(svgNode('line',{x1:left,x2:right,y1:y(tick).toFixed(2),y2:y(tick).toFixed(2),stroke:zero?'#a1a49b':'#343a30','stroke-width':zero?1.2:1,class:zero?'zero-line':'grid-line'}));
    svg.append(svgNode('text',{x:left-7,y:(y(tick)+4).toFixed(2),...ink,'text-anchor':'end'},y===yDelta&&tick>0?`+${tick}`:String(tick).replace('-','−')));
  }
  svg.append(svgNode('text',{x:8,y:14,...ink},'Level, dB'),svgNode('text',{x:8,y:197,...ink},'Delta, dB'),svgNode('text',{x:right,y:320,...ink,'text-anchor':'end'},'Hz'));
  for(const {key,label,color,dash} of SERIES){
    const y=key==='delta_db'?yDelta:yLevel,name=key.replace('_db','');
    svg.append(svgNode('path',{d:buildCurvePath(points,key,x,y),fill:'none',stroke:color,'stroke-width':2,'stroke-linejoin':'round',class:`curve curve-${name}`,'aria-label':label,...(dash&&{'stroke-dasharray':dash})}));
    // Few bands need their measured points shown; one band has no line at all.
    if(points.length<=MARKED_BANDS)for(const point of points)if(finite(point[key]))svg.append(svgNode('circle',{cx:x(point.freq_hz).toFixed(2),cy:y(point[key]).toFixed(2),r:points.length===1?4:2.5,fill:color,class:`marker marker-${name}`}));
  }
  const cursor=svgNode('line',{y1:levelTop,y2:deltaBottom,x1:left,x2:left,stroke:'#eeeee4','stroke-width':1,visibility:'hidden',class:'cursor'});svg.append(cursor);
  const legend=node('ul','chart-legend');
  for(const {label,color,dash} of SERIES){
    const item=node('li'),sample=svgNode('svg',{viewBox:'0 0 30 12',width:30,height:12,'aria-hidden':'true'});
    sample.append(svgNode('line',{x1:1,x2:29,y1:6,y2:6,stroke:color,'stroke-width':2,...(dash&&{'stroke-dasharray':dash})}));item.append(sample,node('span','',label));legend.append(item);
  }
  const idle='Point at the chart to read one band.',readout=node('p','plot-caption acoustic-readout',idle);
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect();if(!box.width)return;
    const at=Math.min(right,Math.max(left,(event.clientX-box.left)/box.width*WIDTH)),band=nearestBand(points,fmin*(fmax/fmin)**((at-left)/(right-left)));
    for(const name of ['x1','x2'])cursor.setAttribute(name,x(band.freq_hz).toFixed(2));cursor.setAttribute('visibility','visible');
    readout.textContent=`${frequencyText(band.freq_hz)}: before ${level(band.before_db)}, after ${level(band.after_db)}, delta ${signed(band.delta_db)}`;
  };
  svg.onpointerleave=()=>{cursor.setAttribute('visibility','hidden');readout.textContent=idle;};
  container.append(svg,legend,readout);return geometry;
}

// ---- panel ----
const VERDICTS={improved:'Improved',regressed:'Regressed',neutral:'Neutral'};
const LOCKED='Unlock with the access token to read the acoustic history.';
const READ_ONLY='Read-only. Unlock with the access token to read the acoustic history, pin a reference or ask the agent.';
const UNAVAILABLE='This server does not offer acoustic history. Update the server to use this panel; everything else on this page works without it.';
const errorText=error=>[error?.message||'The server did not answer.',...(error?.requirements||[])].join(' ');
export class AcousticPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{}}){
    this.api=api;this.host=host;this.onHandoff=onHandoff;this.onUnauthorized=onUnauthorized;
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.sequence=0;this.compareSequence=0;this.pinning=false;this.actions=[];
    const heading=node('div','card-heading'),title=node('h2','','Acoustic history & room drift');title.id='acoustic-title';
    this.badge=node('span','pill acoustic-drift-badge');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    this.access=node('p','hint acoustic-access');this.notice=node('p','acoustic-notice');this.notice.setAttribute('role','status');this.notice.tabIndex=-1;
    this.reload=button('Refresh history',()=>this.refresh(),'text-button');this.reload.id='acoustic-refresh';
    this.drift=node('div','acoustic-drift');
    this.comparison=node('section','acoustic-section');this.output=node('div');
    const choices=node('div','form-grid');this.before=this.picker('Before','acoustic-before');this.after=this.picker('After','acoustic-after');choices.append(this.before.label,this.after.label);
    this.comparison.append(node('h3','','Before and after'),choices,this.output);
    this.history=node('section','acoustic-section');this.list=node('ul','acoustic-list');this.list.tabIndex=0;this.list.setAttribute('aria-label','Saved acoustic snapshots, newest first');
    this.count=node('p','hint');this.history.append(node('h3','','Snapshots'),this.count,this.list);
    host.setAttribute('aria-labelledby','acoustic-title');
    host.append(heading,node('p','hint','Saved room measurements compared with your reference. Reading, comparing and pinning never play sound or change the speakers.'),this.access,this.notice,this.drift,this.comparison,this.history,this.reload);
    this.clear();
  }
  picker(text,id){const label=node('label','',text),select=node('select');select.id=id;select.onchange=()=>this.choose();label.append(select);return {label,select};}
  get operator(){return this.authenticated&&this.canMutate;}
  // Called on every status read, so it touches the page only when something changed.
  setAccess({authenticated,canMutate,chat={ready:false,hint:''}}){
    const operator=!!authenticated&&!!canMutate,changed=operator!==this.operator||!!authenticated!==this.authenticated;
    if(!changed&&chat.ready===this.chat.ready&&chat.hint===this.chat.hint)return;
    this.authenticated=!!authenticated;this.canMutate=!!canMutate;this.chat=chat;
    if(changed)this.clear();else this.updateControls();
  }
  // Also makes every answer that is still on its way arrive too late.
  clear(){this.sequence++;this.compareSequence++;this.pinning=false;this.data=null;this.driftData=null;this.driftError='';this.result=null;this.selection=null;this.chosen=false;this.unavailable=false;this.unsupported=false;this.say('');this.render();}
  say(message,error=false){this.notice.textContent=message;this.notice.className=error?'acoustic-notice error-text':'acoustic-notice';this.notice.hidden=!message;}
  fail(error,message){if(error?.status===401){this.onUnauthorized();return;}this.say(message,true);}
  // capabilities: the result of the operation of that name. Without it the panel just tries.
  async refresh(capabilities=null){
    if(!this.operator)return;
    const sequence=++this.sequence,operations=capabilities?.operations;
    if(operations&&!Object.hasOwn(operations,'acoustic.history')){this.markUnavailable();return;}
    this.reload.setAttribute('aria-busy','true');
    const [history,drift]=await Promise.allSettled([this.api.operation('acoustic.history',{include_bands:true}),this.api.operation('acoustic.drift',{})]);
    if(sequence!==this.sequence)return;
    this.reload.setAttribute('aria-busy','false');
    if(history.status==='rejected'||!Array.isArray(history.value?.snapshots)){
      const error=history.reason;
      if(!operations&&!this.data&&(error?.status===404||['invalid_arguments','unknown_operation','not_found'].includes(error?.code))){this.markUnavailable();return;}
      this.fail(error,`The acoustic history could not be read. ${error?errorText(error):'The answer was not understood.'}`);
      if(!this.data){this.unavailable=true;this.render();} // an earlier history stays on the page
      return;
    }
    this.say('');this.setData({history:history.value,drift:drift.status==='fulfilled'?drift.value:null,driftError:drift.status==='rejected'?errorText(drift.reason):''});
    if(drift.reason?.status===401){this.onUnauthorized();return;}
    await this.compare();
  }
  markUnavailable(){this.data=null;this.driftData=null;this.result=null;this.selection=null;this.unavailable=true;this.unsupported=true;this.reload.setAttribute('aria-busy','false');this.say(UNAVAILABLE);this.render();}
  setData({history,drift=null,driftError='',comparison=null}){
    this.unavailable=false;this.unsupported=false;this.data={reference_id:history?.reference_id??null,total:history?.total,snapshots:sortSnapshots(history?.snapshots)};
    this.driftData=drift;this.driftError=driftError;
    const {snapshots,reference_id:reference}=this.data,known=id=>snapshots.some(snapshot=>snapshot.id===id);
    if(!this.chosen||!known(this.selection?.before)||!known(this.selection?.after)){this.chosen=false;this.selection=defaultSelection(snapshots,reference);}
    this.result=comparison;this.render();
  }
  async choose(){this.selection={before:this.before.select.value,after:this.after.select.value};this.chosen=true;this.result=null;await this.compare();}
  async compare(){
    const sequence=++this.compareSequence;
    if(!this.selection||!this.operator){this.renderComparison();return;}
    const {before,after}=this.selection;
    if(before===after){this.result={message:'Choose two different snapshots.'};this.renderComparison();return;}
    this.result={message:'Comparing…'};this.renderComparison();
    let result;try{result=await this.api.operation('acoustic.compare',{before_id:before,after_id:after});if(!result||typeof result!=='object')throw new Error('The answer was not understood.');}
    catch(error){if(sequence!==this.compareSequence)return;if(error?.status===401){this.onUnauthorized();return;}result={message:`These snapshots could not be compared. ${errorText(error)}`,error:true};}
    if(sequence!==this.compareSequence)return;
    this.result=result;this.renderComparison();
  }
  async pin(snapshot){
    if(!this.operator||this.pinning)return;
    this.pinning=true;this.say('Pinning the reference…');this.updateControls();
    try{await this.api.operation('acoustic.pin_reference',{snapshot_id:snapshot.id});}
    catch(error){if(this.operator&&this.pinning){this.pinning=false;this.updateControls();this.fail(error,`The reference was not confirmed. ${errorText(error)}`);}return;}
    if(!this.operator||!this.pinning)return; // locked meanwhile
    this.pinning=false;this.chosen=false; // the comparison follows the new baseline
    await this.refresh();
    if(this.operator&&this.data?.reference_id===snapshot.id){this.say(`“${snapshot.label}” is now the golden reference.`);this.notice.focus?.();} // its button is gone
  }
  async handoff(kind){
    if(!this.operator||!this.chat.ready||!this.driftData)return;
    if(await this.onHandoff(handoffPrompt(kind,this.driftData))===false)this.say('Chat cannot take a message now. The agent may still be working; open Chat to see.',true);
  }
  // One place decides what can be pressed. Nodes stay, so a status read never moves the focus.
  updateControls(){
    this.access.textContent=this.operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=this.operator;
    this.reload.hidden=!this.operator||this.unsupported; // asking again would only log another refusal
    for(const {select} of [this.before,this.after])select.disabled=!this.operator;
    for(const {el,chat} of this.actions)el.disabled=!this.operator||this.pinning||!!chat&&!this.chat.ready;
    if(this.chatHint){this.chatHint.textContent=!this.operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';}
  }
  render(){
    this.actions=[];this.chatHint=null;this.renderDrift();this.renderSelection();this.renderComparison();this.renderHistory();this.updateControls();
  }
  renderDrift(){
    const drift=this.driftData,view=this.data?driftView(drift,this.data.snapshots.length):this.unavailable?{state:'unknown',label:'Not available'}:{state:'unknown',label:this.operator?'Reading…':'Locked'};
    this.badge.textContent=view.label;this.badge.className=`pill acoustic-drift-badge ${view.state}`;this.drift.replaceChildren();
    if(!this.data)return;
    const {snapshots,reference_id:reference}=this.data;
    if(view.state==='none'){
      this.drift.append(node('p','hint',!snapshots.length?'No snapshot saved yet. Measure the room and ask your agent to record the result.':snapshots.length===1?'One snapshot saved. Pin it as the reference if the room sounds right, then record a later measurement to see drift.':isReference(snapshots[0],reference)?'The newest snapshot is the reference. Record a later measurement to see drift.':drift?.summary||'Drift needs a reference and a later measurement.'));
      return;
    }
    if(view.state==='unknown'){this.drift.append(node('p','hint',`Drift could not be read. ${this.driftError}`.trim()));return;}
    if(view.state==='nominal')this.drift.append(node('p','hint',drift.summary||'Every check is within its threshold.'));
    if(view.state==='drift'){
      const findings=Array.isArray(drift.findings)?drift.findings.filter(finding=>finding&&typeof finding==='object'):[],list=node('ul','acoustic-findings');
      for(const finding of findings){
        const critical=finding.severity==='critical',unit=metricUnit(finding.metric),item=node('li',`acoustic-finding ${critical?'critical':'warning'}`);
        item.append(node('span','acoustic-severity',critical?'Critical':'Warning'),node('strong','',metricLabel(finding.metric)),
          node('span','acoustic-delta',`${signed(finding.delta,1,unit)} · threshold ${finite(finding.threshold)?`${finding.threshold}${unit}`:'—'}`),node('p','',finding.explanation||''));list.append(item);
      }
      const row=node('div','acoustic-actions');
      for(const [text,kind] of [['Ask agent to diagnose','diagnose'],['Start guided tuning','tune']]){const el=button(text,()=>this.handoff(kind));this.actions.push({el,chat:true});row.append(el);}
      this.chatHint=node('p','hint');this.drift.append(list,row,this.chatHint);
    }
    if(drift.reference_is_pinned===false)this.drift.append(node('p','hint','No reference is pinned, so the earliest snapshot stands in. Pin a known good one below.'));
  }
  renderSelection(){
    const snapshots=this.data?.snapshots||[];this.comparison.hidden=!this.data||!snapshots.length;
    for(const [{label,select},value] of [[this.before,this.selection?.before],[this.after,this.selection?.after]]){
      label.hidden=!this.selection;
      select.replaceChildren(...snapshots.map(snapshot=>{const option=node('option','',`${snapshot.label} · ${timeText(snapshot.recorded_at)}${isReference(snapshot,this.data.reference_id)?' · reference':''}`);option.value=snapshot.id;return option;}));
      select.value=value||'';
    }
  }
  renderComparison(){
    const result=this.result;this.output.replaceChildren();
    if(!this.selection){this.output.append(node('p','hint','A comparison needs two snapshots.'));return;}
    if(!result)return;
    if(result.message){this.output.append(node('p',result.error?'hint error-text':'hint',result.message));return;}
    const known=Object.hasOwn(VERDICTS,result.verdict),head=node('div','acoustic-verdict');
    head.append(node('span',`pill acoustic-verdict-pill ${known?result.verdict:'neutral'}`,known?VERDICTS[result.verdict]:'No verdict'),node('p','',result.summary||''));
    const facts=node('dl','acoustic-metrics');
    for(const [name,value] of [['Smoothness improvement',signed(result.smoothness_improvement_pct,0,' %')],['Largest shift',finite(result.max_shift_db)?`${signed(result.max_shift_db)} at ${frequencyText(result.max_shift_hz)}`:'—'],['RMS delta',level(result.rms_delta_db)],['Mean delta',signed(result.mean_delta_db)]]){const item=node('div');item.append(node('dt','',name),node('dd','',value));facts.append(item);}
    const plot=node('div','plot report-plot acoustic-plot'),table=node('div'),geometry=renderAcousticChart(plot,result.bands);this.output.append(head,facts,plot);
    if(geometry){
      const {points}=geometry,step=Math.ceil(points.length/TABLE_ROWS);
      renderTable(table,{caption:`Before, after and delta${step>1?` · one in ${step} of ${points.length} bands`:''}`,columns:['Frequency','Before','After','Delta'],rows:points.filter((_,i)=>i%step===0).map(band=>[frequencyText(band.freq_hz),level(band.before_db),level(band.after_db),signed(band.delta_db)])});this.output.append(table);
    }
  }
  renderHistory(){
    this.history.hidden=!this.data;this.list.replaceChildren();if(!this.data)return;
    const {snapshots,reference_id:reference,total}=this.data;this.list.hidden=!snapshots.length;
    this.count.textContent=!snapshots.length?'The history is empty.':`${finite(total)&&total>snapshots.length?`${snapshots.length} of ${total}`:snapshots.length} saved, newest first.`;
    for(const snapshot of snapshots){
      const golden=isReference(snapshot,reference),item=node('li',`acoustic-snapshot${golden?' reference':''}`),body=node('div'),head=node('div','acoustic-snapshot-head'),{average,spread}=snapshotLevels(snapshot);
      head.append(node('strong','',snapshot.label||'Unnamed snapshot'));if(golden)head.append(node('span','badge acoustic-golden','Golden Reference'));
      const time=node('time','',timeText(snapshot.recorded_at));if(snapshot.recorded_at)time.setAttribute('datetime',String(snapshot.recorded_at));
      const facts=node('p','acoustic-facts');facts.append(time,node('span','',`Layout ${snapshot.topology||'not recorded'}`),node('span','',`Average SPL ${level(average)}`),node('span','',`Spread ${level(spread)}`));body.append(head,facts);
      if(Array.isArray(snapshot.tags)&&snapshot.tags.length){const tags=node('ul','acoustic-tags');tags.setAttribute('aria-label','Tags');tags.append(...snapshot.tags.map(tag=>node('li','',String(tag))));body.append(tags);}
      if(snapshot.notes)body.append(node('p','acoustic-notes',snapshot.notes));
      item.append(body);
      if(!golden){const el=button('Pin as Reference',()=>this.pin(snapshot));el.setAttribute('aria-label',`Pin as Reference: ${snapshot.label||'unnamed snapshot'}`);this.actions.push({el});item.append(el);}
      this.list.append(item);
    }
  }
}
