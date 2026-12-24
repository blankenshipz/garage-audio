// Room modes, boundary nulls (SBIR) and a crossover and subwoofer workbench. Everything is calculated on this page with
// the rules of garage_audio/room_acoustics.py and garage_audio/crossover_advisor.py; a server that offers the same
// operations can calculate it too. Nothing here plays sound or applies a filter, and a null is never boosted.
// Server messages and results are untrusted, so every text goes into the page as textContent, never as markup.
import {signed,frequencyText,timeText,logPosition,sortSnapshots} from './acoustic.js';
import {operationArguments,measurementOf,maskSecrets} from './tuning_audit.js';
const NS='http://www.w3.org/2000/svg';
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const record=value=>!!value&&typeof value==='object'&&!Array.isArray(value);
const list=value=>Array.isArray(value)?value:[];
const words=value=>typeof value==='string'?value.trim():'';
const texts=value=>list(value).map(words).filter(Boolean);
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el;};
const svgNode=(tag,attrs={},text)=>{const el=document.createElementNS(NS,tag);for(const [key,value] of Object.entries(attrs))el.setAttribute(key,String(value));if(text!==undefined)el.textContent=text;return el;};
const button=(text,onclick,className='')=>{const el=node('button',className,text);el.type='button';el.onclick=onclick;return el;};

// ---- numbers and units ----
export const SPEED_OF_SOUND_M_S=343,METERS_PER_FOOT=.3048;
export const feetToMeters=feet=>feet*METERS_PER_FOOT;
export const metersToFeet=meters=>meters/METERS_PER_FOOT;
// Rounds as Python does: an exact tie goes to the even digit. A tie at d decimals is an odd multiple of 2**-(d+1).
function tidy(value,digits=2){
  const size=Math.abs(value);let text=size.toFixed(digits);
  if(size*2**(digits+1)%2===1&&Number(text.at(-1))%2)text=(size*(1-2**-50)).toFixed(digits);
  return Number(text)*(value<0?-1:1)+0;
}
const fixed=(value,digits)=>tidy(value,digits).toFixed(digits);
const short=value=>String(Number(value.toPrecision(6)));
const both=meters=>`${fixed(meters,2)} m (${fixed(metersToFeet(meters),1)} ft)`;
const plain=name=>String(name).replaceAll('_',' ');
const capital=text=>text.charAt(0).toUpperCase()+text.slice(1);
function within(value,name,[low,high],unit=''){
  if(!finite(value)||value<low||value>high)throw new RangeError(`${name} must be a number from ${low} to ${high}${unit}.`);
  return value;
}
const distance=(value,name,[low,high])=>within(value,name,[low,high],` m (${short(tidy(metersToFeet(low),2))} to ${short(tidy(metersToFeet(high),1))} ft)`);

// ---- room modes: analyze_room_modes ----
export const ROOM_LIMITS={room_m:[1,50],boundary_m:[.05,50],max_freq_hz:[20,1000],speed_m_s:[300,400],rt60_s:[.05,10]};
export const DEFAULT_RT60_S=.5,DEFAULT_MAX_FREQ_HZ=300;
export const REPOSITION_ONLY='reposition only — do not boost',CUT_ONLY_CANDIDATE='cut-only EQ candidate';
export const SAFETY_RULE='Never boost a null: modal nulls and SBIR dips are fixed by moving the speaker, sub or listener. Correct peaks with cuts only.';
const DIMENSIONS=['length','width','height'],KINDS=['','axial','tangential','oblique'],MAX_COUNTED_MODES=500000,MAX_LISTED_MODES=5000,CLOSE=.05,STAGGER=1.25;
const BOLT_POLYGON=[[1.1,1.2],[1.3,1.45],[1.55,1.85],[1.7,2.25],[1.65,2.6],[1.45,2.6],[1.25,2.05],[1.1,1.5]];
const apart=(a,b)=>Math.abs(a-b)/Math.min(a,b),isClose=(a,b)=>apart(a,b)<=CLOSE+1e-9;
const kindOf=indices=>KINDS[indices.filter(Boolean).length];
const describeMode=({hz,indices})=>{const kind=kindOf(indices);return {label:`(${indices.join(',')})`,indices,frequency_hz:tidy(hz),kind,axis:kind==='axial'?DIMENSIONS[indices.findIndex(Boolean)]:null};};
function insidePolygon(polygon,x,y){
  let inside=false;
  polygon.forEach(([x1,y1],i)=>{const [x2,y2]=polygon[(i+1)%polygon.length];if(y1>y!==y2>y&&x<x1+(y-y1)*(x2-x1)/(y2-y1))inside=!inside;});
  return inside;
}
function roomRatios(room){
  const [small,middle,large]=[...room].sort((a,b)=>a-b),x=middle/small,y=large/small,bolt=insidePolygon(BOLT_POLYGON,x,y);
  return {normalized:[1,tidy(x,3),tidy(y,3)],middle_to_smallest:tidy(x,3),largest_to_smallest:tidy(y,3),in_bolt_area:bolt,meets_walker_criterion:1.1*x<=y&&y<=4.5*x-4&&x<3&&y<3,
    message:`1 : ${fixed(x,2)} : ${fixed(y,2)} is ${bolt?'inside':'outside'} the approximate Bolt area. This says how evenly the lowest modes are spread, not whether the room sounds good.`};
}
// Modes per 1/3-octave band, for the whole bands from the lowest mode up. The count should never fall.
function bonelloCheck(frequencies,maxFreq){
  const bands=[],failing=[],edge=index=>1000*2**((index-.5)/3);
  if(frequencies.length)for(let index=Math.floor(3*Math.log2(frequencies[0]/1000)+.5);edge(index+1)<=maxFreq;index++){
    const low=edge(index),high=edge(index+1),mode_count=frequencies.filter(hz=>hz>=low&&hz<high).length,previous=bands.at(-1),center_hz=tidy(1000*2**(index/3),1);
    if(previous&&mode_count<previous.mode_count)failing.push({center_hz,mode_count,previous_mode_count:previous.mode_count});
    bands.push({center_hz,low_hz:tidy(low),high_hz:tidy(high),mode_count});
  }
  return {passes:bands.length>1?!failing.length:null,bands,failing_bands:failing};
}
function axialClusters(axial,schroeder){
  const pairs=[];
  axial.forEach((mode,i)=>{
    for(const other of axial.slice(i+1)){
      if(!isClose(mode.hz,other.hz))break;
      const first=describeMode(mode),second=describeMode(other);if(first.axis===second.axis)continue;
      pairs.push({modes:[first.label,second.label],axes:[first.axis,second.axis],frequencies_hz:[first.frequency_hz,second.frequency_hz],difference_pct:tidy(100*apart(mode.hz,other.hz)),
        coincident:first.frequency_hz===second.frequency_hz,below_schroeder:mode.hz<=schroeder});
    }
  });
  return pairs;
}
function ratioWarnings(room){
  const named=DIMENSIONS.map((name,i)=>[name,room[i]]),found=[];
  named.forEach((first,i)=>{for(const second of named.slice(i+1)){
    const [[bigName,big],[smallName,small]]=first[1]>=second[1]?[first,second]:[second,first],ratio=big/small,whole=Math.round(ratio);if(!isClose(ratio,whole))continue;
    const exact=Math.abs(ratio-whole)<=1e-9*Math.max(ratio,whole),relation=`${bigName} is ${exact?'':'about '}${whole===1?`the same as ${smallName}`:`${whole} times ${smallName}`}`;
    found.push({dimensions:[bigName,smallName],ratio:tidy(ratio,3),whole_number:whole,exact,message:`The ${relation}: their axial modes pile up at the same frequencies.`});
  }});
  return found;
}
// The result has the fields of analyze_room_modes. Throws RangeError for a room that cannot be calculated.
export function computeRoomModes(lengthM,widthM,heightM,{maxFreqHz=DEFAULT_MAX_FREQ_HZ,rt60S=null,speedOfSoundMps=SPEED_OF_SOUND_M_S}={}){
  const room=[lengthM,widthM,heightM].map((value,i)=>distance(value,`The room ${DIMENSIONS[i]}`,ROOM_LIMITS.room_m)),[length,width,height]=room;
  within(maxFreqHz,'The highest frequency',ROOM_LIMITS.max_freq_hz,' Hz');within(speedOfSoundMps,'The speed of sound',ROOM_LIMITS.speed_m_s,' m/s');
  const rt60=rt60S??DEFAULT_RT60_S;within(rt60,'RT60',ROOM_LIMITS.rt60_s,' s');
  const volume=length*width*height,surface=2*(length*width+length*height+width*height),waves=maxFreqHz/speedOfSoundMps;
  if(4*Math.PI/3*volume*waves**3+Math.PI/4*surface*waves**2+(length+width+height)/2*waves>MAX_COUNTED_MODES)throw new RangeError('This room has too many modes up to that frequency. Choose a lower limit.');
  // f = c/2 * sqrt((nx/L)^2 + (ny/W)^2 + (nz/H)^2)
  const found=[],limit=(2*maxFreqHz/speedOfSoundMps)**2*(1+1e-12);
  for(let nx=0,x;(x=(nx/length)**2)<=limit;nx++)for(let ny=0,xy;(xy=x+(ny/width)**2)<=limit;ny++)for(let nz=0,total;(total=xy+(nz/height)**2)<=limit;nz++)
    if(total){const hz=speedOfSoundMps/2*Math.sqrt(total);found.push({hz,shown:tidy(hz),indices:[nx,ny,nz]});}
  found.sort((a,b)=>a.shown-b.shown||a.indices[0]-b.indices[0]||a.indices[1]-b.indices[1]||a.indices[2]-b.indices[2]);
  const modes=found.slice(0,MAX_LISTED_MODES).map(describeMode),schroeder=2000*Math.sqrt(rt60/volume),counts={axial:0,tangential:0,oblique:0},same=new Map();
  for(const {indices} of found)counts[kindOf(indices)]++;
  for(const mode of modes)same.set(mode.frequency_hz,[...(same.get(mode.frequency_hz)||[]),mode.label]);
  const clusters=axialClusters(found.filter(({indices})=>kindOf(indices)==='axial'),schroeder),repeated=ratioWarnings(room),ratios=roomRatios(room),bonello=bonelloCheck(found.map(({hz})=>hz).sort((a,b)=>a-b),maxFreqHz);
  const warnings=[...repeated.map(({message})=>message),...clusters.filter(pair=>pair.below_schroeder).map(({modes:[a,b],coincident,frequencies_hz:[low,high]})=>
    `Axial modes ${a} and ${b} ${coincident?'coincide':'are close'} at ${short(low)} Hz${coincident?'':` and ${short(high)} Hz`}.`)];
  if(bonello.failing_bands.length)warnings.push(`The mode count falls from one 1/3-octave band to the next at ${bonello.failing_bands.map(band=>`${short(band.center_hz)} Hz`).join(', ')} (Bonello check).`);
  if(!ratios.in_bolt_area)warnings.push('The room proportions are outside the approximate Bolt area.');
  return {dimensions_m:{length:tidy(length,4),width:tidy(width,4),height:tidy(height,4)},volume_m3:tidy(volume,3),max_freq_hz:maxFreqHz,speed_of_sound_mps:speedOfSoundMps,lowest_mode_hz:tidy(speedOfSoundMps/2/Math.max(...room)),
    mode_count:found.length,mode_counts:counts,modes_truncated:found.length>modes.length,modes,ratios,bonello,schroeder:{frequency_hz:tidy(schroeder),rt60_s:rt60,rt60_source:rt60S===null?'default_estimate':'given'},
    axial_clusters:clusters,degenerate_modes:[...same].filter(([,labels])=>labels.length>1).map(([frequency_hz,labels])=>({frequency_hz,modes:labels})),ratio_warnings:repeated,warnings,safety_rule:SAFETY_RULE};
}

// ---- boundary nulls: analyze_sbir, and the odd multiples that analyze_sbir leaves out ----
export const BOUNDARIES=['front_wall','side_wall','floor','ceiling'];
export const SBIR_RANGE_HZ=[20,300];
const snake=name=>name.replace(/[A-Z]/g,letter=>`_${letter.toLowerCase()}`);
const nullSuggestion=name=>name==='floor'||name==='ceiling'
  ?`Change the height of the driver: closer to the ${name} moves this null up in frequency, farther away moves it down.`
  :`Move the speaker: closer to the ${plain(name)} moves this null up in frequency, farther away moves it down.`;
// f_n = (2n - 1) * c / (4 * d). items: [{boundary, distance_m, first: the exact first null}]
function oddNulls(items,[low,high]){
  const nulls=[];
  for(const {boundary,distance_m,first} of items)for(let odd=Math.max(1,2*Math.ceil((low/first+1)/2)-1);odd*first<=high;odd+=2)
    nulls.push({boundary,distance_m,order:(odd+1)/2,harmonic:odd,frequency_hz:tidy(odd*first),action:'reposition_only',do_not_boost:true,guidance:REPOSITION_ONLY,suggestion:nullSuggestion(boundary)});
  return nulls.sort((a,b)=>a.frequency_hz-b.frequency_hz);
}
// distances: metres from the acoustic centre of the driver, {front_wall, side_wall, floor, ceiling}; front_wall_m and
// frontWallM are understood too, and one that is null or undefined is left out. boundaries, coincidences and warnings are
// those of analyze_sbir. nulls has every null in the range, and each one says that it must not be boosted.
export function computeSbirNulls(distances,{minFreqHz=SBIR_RANGE_HZ[0],maxFreqHz=SBIR_RANGE_HZ[1],speedOfSoundMps:speed=SPEED_OF_SOUND_M_S}={}){
  within(speed,'The speed of sound',ROOM_LIMITS.speed_m_s,' m/s');if(!finite(minFreqHz)||!finite(maxFreqHz)||minFreqHz<=0||maxFreqHz<=minFreqHz)throw new RangeError('The frequency range is not valid.');
  const given=new Map();
  for(const [key,value] of Object.entries(record(distances)?distances:{})){
    const name=snake(key).replace(/_m$/,'');if(!BOUNDARIES.includes(name))throw new RangeError('A boundary must be the front wall, side wall, floor or ceiling.');
    if(value!==null&&value!==undefined)given.set(name,distance(value,`The distance to the ${plain(name)}`,ROOM_LIMITS.boundary_m));
  }
  const items=BOUNDARIES.filter(name=>given.has(name)).map(name=>({boundary:name,exact:given.get(name),distance_m:tidy(given.get(name),4),first:speed/(4*given.get(name))}));
  if(!items.length)throw new RangeError('Give the distance to at least one boundary.');
  const coincidences=[];
  items.forEach((a,i)=>{for(const b of items.slice(i+1))if(isClose(a.exact,b.exact))coincidences.push({boundaries:[a.boundary,b.boundary],difference_pct:tidy(100*apart(a.exact,b.exact)),null_hz:[tidy(a.first),tidy(b.first)],
    recommendation:`The ${plain(a.boundary)} and the ${plain(b.boundary)} are almost equally far away, so their nulls add up to one deeper dip. Use asymmetric offsets: make one distance at least ${STAGGER} times the other. Do not boost the dip.`});});
  return {speed_of_sound_mps:speed,boundaries:items.map(({boundary,distance_m,exact,first})=>({boundary,distance_m,null_hz:tidy(first),reinforcement_hz:tidy(speed/(2*exact))})),coincidences,
    warnings:coincidences.map(item=>item.recommendation),safety_rule:SAFETY_RULE,nulls:oddNulls(items,[minFreqHz,maxFreqHz])};
}

// ---- placement: recommend_placement without its subwoofer positions ----
const LISTENER_PCT=38; // of the room length
function listenerAdvice(length,listener){
  const ideal=LISTENER_PCT/100*length,rear=(100-LISTENER_PCT)/100*length;let problem=null;
  let detail=`Start with the ears about ${LISTENER_PCT}% of the room length from the front wall, ${both(ideal)}, or the same distance from the rear wall, ${both(rear)} from the front. These are starting points: measure within 0.3 m around them. Avoid 50% of the length, a null of the first and every other odd length mode, and 25% and 75%, nulls of the second one.`;
  if(listener!==null){
    const share=listener/length,at=`The listener at ${both(listener)}, ${fixed(100*share,0)}% of the length,`,name=[[.5,'middle'],[.25,'quarter point'],[.75,'three-quarter point']].find(([spot])=>Math.abs(share-spot)<=.04)?.[1];
    if(name)problem=`${at} is near the ${name}, a modal null.`;
    else if(Math.min(share,1-share)<.1)problem=`${at} is close to a wall, where every length mode is loudest.`;
    else detail=`${at} avoids the main nulls. ${detail}`;
  }
  return {topic:'listening_position',title:problem?'Move the listening position':`Listen from about ${LISTENER_PCT}% of the room length`,problem,detail};
}
function boundaryAdvice(width,front,side){
  const nullText=meters=>`${fixed(SPEED_OF_SOUND_M_S/4/meters,0)} Hz`,staggered=meters=>[1.6,1/1.6,1.3,1/1.3].map(factor=>meters*factor).find(value=>value>=.3&&value<=.35*width)??null;
  let problem=null;
  if(front!==null&&side!==null){
    if(Math.max(front,side)/Math.min(front,side)>=STAGGER)return {topic:'boundary_offsets',title:'Keep the different wall distances',problem,detail:`Front wall ${both(front)} and side wall ${both(side)} differ enough to stagger their nulls. Keep the height of the driver above the floor different from both.`};
    problem=`Front wall ${both(front)} and side wall ${both(side)} are too alike: their nulls at ${nullText(front)} and ${nullText(side)} ${isClose(front,side)?'coincide':'nearly overlap'}.`;
  }
  const base=front??(side===null?.6:side/1.6>=.3?side/1.6:side*1.6),next=front===null&&side!==null?side:staggered(base);
  const detail=`Use a side wall distance clearly unlike the front wall distance, so that the SBIR nulls are staggered. ${next===null
    ?`This room is too narrow for a good side distance with the front wall at ${both(base)}: change the front distance instead until the two differ by a factor of ${STAGGER} or more.`
    :`For example ${both(base)} to the front wall and ${both(next)} to the side wall: nulls near ${nullText(base)} and ${nullText(next)}.`} Keep the height of the driver above the floor different from both.`;
  return {topic:'boundary_offsets',title:'Use asymmetric wall distances',problem,detail};
}
function speakerAdvice(length,width,front,side,listener){
  let detail='Place left and right at the same distance from their side walls. Start with an equilateral triangle: as far from each other as each is from the listener, 50 to 60 degrees apart. Toe them in to aim at or just behind the head, then less if the treble is too strong.',problem=null;
  const ears=listener??LISTENER_PCT/100*length;
  if(front!==null&&side!==null&&side<width/2&&front<ears){
    const spacing=width-2*side,angle=2*Math.atan(spacing/2/(ears-front))*180/Math.PI;
    detail+=` With the given distances the speakers are ${both(spacing)} and ${fixed(angle,0)} degrees apart.`;if(angle<40||angle>75)problem=`The speakers are too ${angle<40?'close together':'far apart'}: ${fixed(angle,0)} degrees.`;
  }
  return {topic:'speaker_spacing',title:'Speaker spacing and toe-in',problem,detail};
}
// [{priority, topic, title, problem, detail}], the ones with a found problem first. Throws RangeError for a place outside the room.
export function recommendPlacement(lengthM,widthM,heightM,{frontWallM:front=null,sideWallM:side=null,listenerFromFrontM:listener=null}={}){
  [lengthM,widthM,heightM].forEach((value,i)=>distance(value,`The room ${DIMENSIONS[i]}`,ROOM_LIMITS.room_m));
  for(const [name,value,size,across] of [['The distance to the front wall',front,lengthM,'length'],['The distance to the side wall',side,widthM,'width'],['The distance from the front wall to the listener',listener,lengthM,'length']]){
    if(value!==null)distance(value,name,ROOM_LIMITS.boundary_m);if(value!==null&&value>=size)throw new RangeError(`${name} must be less than the room ${across}.`);
  }
  if(front!==null&&listener!==null&&listener<=front)throw new RangeError('The listener must sit in front of the speakers, farther from the front wall than they are.');
  return [listenerAdvice(lengthM,listener),boundaryAdvice(widthM,front,side),speakerAdvice(lengthM,widthM,front,side,listener)].sort((a,b)=>(a.problem===null)-(b.problem===null)).map((item,i)=>({priority:i+1,...item}));
}

// ---- chart ----
export const MODES_FRAME={width:520,left:96,right:500,top:32,row:26};
export const MODES_FREQUENCY_TICKS=[20,30,50,100,200,300];
const MODE_COLOR='#2a9d8f',NULL_COLOR='#c08f2c',OTHER_COLOR='#a1a49b';
const modesX=hz=>logPosition(hz,...SBIR_RANGE_HZ,MODES_FRAME.left,MODES_FRAME.right);
const onChart=item=>finite(item?.frequency_hz)&&item.frequency_hz>=SBIR_RANGE_HZ[0]&&item.frequency_hz<=SBIR_RANGE_HZ[1];
const ordinal=n=>`${n}${n%100>10&&n%100<14?'th':['th','st','nd','rd'][n%10]||'th'}`;
const nullName=item=>`${capital(plain(item.boundary??'boundary'))}, ${ordinal(item.harmonic??1)} quarter-wave`;
const modeMark=mode=>({hz:mode.frequency_hz,text:`${capital(String(mode.kind))} mode ${mode.label}, ${frequencyText(mode.frequency_hz)}: a peak here is a ${CUT_ONLY_CANDIDATE}`});
const nullMark=item=>({hz:item.frequency_hz,text:`${nullName(item)} null, ${frequencyText(item.frequency_hz)}: ${REPOSITION_ONLY}`});
const chartRows=(modes,nulls,showAll)=>[
  ...DIMENSIONS.map(axis=>({name:capital(axis),type:'axial',marks:modes.filter(mode=>mode.kind==='axial'&&mode.axis===axis).map(modeMark)})),
  ...(showAll?['tangential','oblique'].map(kind=>({name:capital(kind),type:kind,marks:modes.filter(mode=>mode.kind===kind).map(modeMark)})):[]),
  ...[...new Set(nulls.map(item=>item.boundary))].map(name=>({name:`${capital(plain(name))} null`,type:'sbir',marks:nulls.filter(item=>item.boundary===name).map(nullMark)}))];
// modes and sbirNulls: the lists, or the whole results of computeRoomModes and computeSbirNulls. One row per axis and
// boundary, so that nothing depends on color alone. options: {schroederHz, showAll: also tangential and oblique, title}.
export function renderRoomModesSvg(modes,sbirNulls=[],{schroederHz=modes?.schroeder?.frequency_hz,showAll=false,title='Axial room modes and boundary nulls, 20 to 300 Hz'}={}){
  const rows=chartRows(list(record(modes)?modes.modes:modes).filter(onChart),list(record(sbirNulls)?sbirNulls.nulls:sbirNulls).filter(onChart),showAll);
  const {width,left,right,top,row}=MODES_FRAME,bottom=top+rows.length*row,height=bottom+38,ink={fill:'#a1a49b','font-size':11};
  const svg=svgNode('svg',{viewBox:`0 0 ${width} ${height}`,role:'img','aria-label':title,class:'room-modes-chart'});svg.append(svgNode('title',{},title));
  for(const f of MODES_FREQUENCY_TICKS){const x=modesX(f).toFixed(2);svg.append(svgNode('line',{x1:x,x2:x,y1:top,y2:bottom,stroke:'#292e26','stroke-width':1,class:'grid-frequency'}),svgNode('text',{x,y:bottom+16,...ink,'text-anchor':'middle',class:'tick-frequency'},f));}
  svg.append(svgNode('text',{x:right,y:height-5,...ink,'text-anchor':'end'},'Hz'));
  rows.forEach(({name,type,marks},i)=>{
    const middle=top+(i+.5)*row;
    svg.append(svgNode('line',{x1:left,x2:right,y1:middle,y2:middle,stroke:'#343a30','stroke-width':1,class:'row-line'}),svgNode('text',{x:left-8,y:middle+4,...ink,'text-anchor':'end',class:'row-label'},name));
    for(const {hz,text} of marks){
      const x=modesX(hz),at=x.toFixed(2),axial=type==='axial';
      const mark=type==='sbir'?svgNode('polygon',{points:`${(x-5).toFixed(2)},${middle-5} ${(x+5).toFixed(2)},${middle-5} ${at},${middle+5}`,fill:NULL_COLOR,stroke:'#1c1e1c','stroke-width':1,class:'sbir-null'})
        :svgNode('line',{x1:at,x2:at,y1:middle-(axial?9:6),y2:middle+(axial?9:6),stroke:axial?MODE_COLOR:OTHER_COLOR,'stroke-width':axial?2:1,class:`mode mode-${type}`});
      mark.append(svgNode('title',{},text));svg.append(mark);
    }
  });
  if(finite(schroederHz)&&schroederHz>0){
    const inside=onChart({frequency_hz:schroederHz}),above=schroederHz>SBIR_RANGE_HZ[1],x=inside?modesX(schroederHz):above?right:left,at=x.toFixed(2);
    if(inside)svg.append(svgNode('line',{x1:at,x2:at,y1:top-6,y2:bottom,stroke:'#eeeee4','stroke-width':1.5,'stroke-dasharray':'5 4',class:'schroeder-line'}));
    svg.append(svgNode('text',{x:at,y:top-12,fill:'#eeeee4','font-size':11,'text-anchor':x>(left+right)/2?'end':'start',class:'schroeder-label'},`Schroeder ${frequencyText(schroederHz)}${inside?'':above?' →':' ←'}`));
  }
  return svg;
}
// The chart with a readout that follows the pointer to the nearest mark.
function modesChart(room,sbir,showAll){
  const host=node('div','plot report-plot room-modes-plot'),svg=renderRoomModesSvg(room,sbir,{showAll}),{width,left,right,top}=MODES_FRAME,[low,high]=SBIR_RANGE_HZ;
  const marks=[...room.modes.filter(mode=>onChart(mode)&&(showAll||mode.kind==='axial')).map(modeMark),...list(sbir?.nulls).filter(onChart).map(nullMark)];
  const idle='Point at the chart to read the nearest mode or null.',readout=node('p','plot-caption room-modes-readout',idle),cursor=svgNode('line',{x1:left,x2:left,y1:top,y2:top+chartRows(room.modes,list(sbir?.nulls).filter(onChart),showAll).length*MODES_FRAME.row,stroke:'#eeeee4','stroke-width':1,visibility:'hidden',class:'cursor'});svg.append(cursor);
  svg.onpointermove=event=>{
    const box=svg.getBoundingClientRect();if(!box.width||!marks.length)return;
    const at=Math.min(right,Math.max(left,(event.clientX-box.left)/box.width*width)),frequency=low*(high/low)**((at-left)/(right-left)),off=mark=>Math.abs(Math.log(mark.hz/frequency)),nearest=marks.reduce((a,b)=>off(b)<off(a)?b:a);
    for(const name of ['x1','x2'])cursor.setAttribute(name,modesX(nearest.hz).toFixed(2));cursor.setAttribute('visibility','visible');readout.textContent=marks.filter(mark=>mark.hz===nearest.hz).map(mark=>mark.text).join(' · ');
  };
  svg.onpointerleave=()=>{cursor.setAttribute('visibility','hidden');readout.textContent=idle;};
  host.append(svg,readout);return host;
}

// ---- crossover: advise_crossover, advise_subwoofer_alignment and audit_crossover_plan ----
export const TOPOLOGIES=['2.0','2.1','2.2','biamp-2way','biamp-2way-sub'];
export const SLOPES={LR2:['LinkwitzRiley',2],LR4:['LinkwitzRiley',4],LR8:['LinkwitzRiley',8],BW2:['Butterworth',2],BW4:['Butterworth',4]}; // 6 dB per octave and order
export const CROSSOVER_LIMITS={tweeter_floor_hz:800,tweeter_fs_factor:2,tweeter_max_hz:8000,main_sub_hz:80,trim_floor_db:-24,stored_delay_ms:20,distance_m:100,min_tweeter_slope_db:12};
const TOPOLOGY_LABELS={'2.0':'2.0 · passive speakers','2.1':'2.1 · speakers and one sub','2.2':'2.2 · speakers and two subs','biamp-2way':'Bi-amp 2-way','biamp-2way-sub':'Bi-amp 2-way and sub'};
const NYQUIST_HZ=24000,MAX_DEPTH=32;
export const isBiamp=topology=>topology==='biamp-2way'||topology==='biamp-2way-sub';
export const hasSub=topology=>topology==='2.1'||topology==='2.2'||topology==='biamp-2way-sub';
const slopeName=slope=>{const name=typeof slope==='string'?slope.trim().toUpperCase():'';return Object.hasOwn(SLOPES,name)?name:null;};
// Twice the resonance, and never below 800 Hz. An unknown resonance leaves the 800 Hz policy floor.
export const computeTweeterFloorHz=tweeterFsHz=>finite(tweeterFsHz)&&tweeterFsHz>0?Math.max(CROSSOVER_LIMITS.tweeter_floor_hz,CROSSOVER_LIMITS.tweeter_fs_factor*tweeterFsHz):CROSSOVER_LIMITS.tweeter_floor_hz;
// Second-order halves are 180 degrees apart at the crossover, so one of them is inverted. null for an unsupported slope.
export function recommendPolarity(slope){const name=slopeName(slope);return name===null?null:SLOPES[name][1]===2?'inverted':'normal';}
// The closer source waits for the farther one. delay_source: main, sub or none. No delay is ever negative.
export function computeSubwooferDelayMs(mainDistanceM,subDistanceM,{speedOfSoundMps:speed=SPEED_OF_SOUND_M_S}={}){
  for(const [value,name] of [[mainDistanceM,'main speaker'],[subDistanceM,'subwoofer']])if(!finite(value)||value<=0||value>CROSSOVER_LIMITS.distance_m)throw new RangeError(`The distance to the ${name} must be above 0 and at most ${CROSSOVER_LIMITS.distance_m} m.`);
  within(speed,'The speed of sound',ROOM_LIMITS.speed_m_s,' m/s');
  const main=mainDistanceM/speed*1000,sub=subDistanceM/speed*1000,delay_ms=tidy(Math.abs(main-sub),4),delay_source=delay_ms===0?'none':subDistanceM<mainDistanceM?'sub':'main';
  return {delay_source,delay_ms,total_delay_ms:{main:delay_source==='main'?delay_ms:0,sub:delay_source==='sub'?delay_ms:0},main_time_of_flight_ms:tidy(main,4),sub_time_of_flight_ms:tidy(sub,4)};
}

const GAIN_KEY=/^(?:gains?|gain_db|trim|trims?_db)$|_(?:gain|trim)_db$/,DELAY_KEY=/^(?:delay|delay_ms|fine_delay_trim_ms)$|_delay_ms$/;
const clip=value=>snake(String(value).slice(0,40));
// Every [path, key, value] of an object, and every leaf below a value. Both throw when the nesting has no end.
function* entriesOf(value,path='',depth=0){
  if(depth>MAX_DEPTH)throw new RangeError('nested too deeply');
  if(value&&typeof value==='object')for(const [key,item] of Object.entries(value)){const at=path?`${path}.${clip(key)}`:clip(key);if(!Array.isArray(value))yield [at,clip(key),item];yield* entriesOf(item,at,depth+1);}
}
function* leavesOf(value,path,depth=0){
  if(depth>MAX_DEPTH)throw new RangeError('nested too deeply');
  if(value&&typeof value==='object')for(const [key,item] of Object.entries(value))yield* leavesOf(item,`${path}.${clip(key)}`,depth+1);else yield [path,value];
}
// {hz, order} of a DSP filter that is a high-pass, or null. A part that cannot be read is null.
function highpassOf(filter){
  const parameters=filter?.parameters,type=parameters?.type;if(typeof type!=='string'||!/highpass/i.test(type))return null;
  const combo=filter.type==='BiquadCombo'&&['LinkwitzRileyHighpass','ButterworthHighpass'].includes(type)&&Number.isInteger(parameters.order)&&parameters.order>0&&(type.startsWith('Butter')||parameters.order%2===0);
  return {hz:finite(parameters.freq)?parameters.freq:null,order:filter.type==='Biquad'?{Highpass:2,HighpassFO:1}[type]??null:combo?parameters.order:null};
}
// Checks a summary {topology, slope, tweeter_fs_hz, tweeter_hpf_hz, main_sub_hz, trim_db, total_delay_ms, ...}, or a whole
// plan of advise_crossover, against the fixed limits. Keys may be camelCase. It never throws: what cannot be read is a
// violation. crossover_hz or crossovers.tweeter_hz alone does not count as a tweeter high-pass: it must be named.
// {ok, safe, topology, slope, tweeterFloorHz, recommendedPolarity, violations: [{code, message}], warnings: [text]}.
export function validateCrossoverSummary(config){
  const violations=[],warnings=[],add=(code,message)=>{if(violations.length<100&&!violations.some(item=>item.message===message))violations.push({code,message});};
  const view={topology:null,slope:null,tweeterFloorHz:CROSSOVER_LIMITS.tweeter_floor_hz,recommendedPolarity:null};
  try{
    if(!record(config))add('invalid_config','The settings could not be read');else checkCrossover(Object.fromEntries(Object.entries(config).map(([key,value])=>[snake(key),value])),view,add,warnings);
  }catch{add('invalid_config','The settings could not be read completely');}
  return {ok:!violations.length,safe:!violations.length,...view,violations,warnings};
}
function checkCrossover(plan,view,add,warnings){
  const {tweeter_floor_hz:policy,tweeter_max_hz:highest,trim_floor_db:deepest,stored_delay_ms:longest,min_tweeter_slope_db:gentlest}=CROSSOVER_LIMITS;
  const crossovers=record(plan.crossovers)?plan.crossovers:{},checks=record(plan.safety_checks)?plan.safety_checks:{},given=value=>value!==undefined&&value!==null;
  if(TOPOLOGIES.includes(plan.topology))view.topology=plan.topology;else add('unsupported_topology',`The topology must be one of: ${TOPOLOGIES.join(', ')}`);
  view.slope=slopeName(plan.slope);if(!view.slope)add('unsupported_slope',`The slope must be one of: ${Object.keys(SLOPES).join(', ')}`);
  if(view.topology!=='2.0')view.recommendedPolarity=recommendPolarity(plan.slope);
  const resonances=[plan.tweeter_fs_hz,plan.drivers?.tweeter?.fs_hz].filter(given);
  for(const fs of resonances)if(finite(fs)&&fs>0)view.tweeterFloorHz=Math.max(view.tweeterFloorHz,computeTweeterFloorHz(fs));else add('invalid_tweeter_fs','The tweeter resonance must be a number above 0 Hz');
  const floor=view.tweeterFloorHz,below=(hz,name)=>{
    if(!finite(hz)||hz<=0||hz>=NYQUIST_HZ)add('invalid_tweeter_hpf',`${name} must be above 0 and below ${NYQUIST_HZ} Hz`);
    else if(hz<floor)add('tweeter_hpf_below_floor',`${name} of ${short(hz)} Hz is below the protection floor of ${short(floor)} Hz`);
  };
  // Without a known topology the tweeter rules still apply to whatever the settings say about a tweeter.
  const corner=plan.tweeter_hpf_hz,claimed=[crossovers.tweeter_hz,checks.tweeter_hpf_hz].filter(given),filters=record(plan.camilladsp_filters)?plan.camilladsp_filters:null;
  if(isBiamp(view.topology)||given(corner)||claimed.length){
    if(given(corner))below(corner,'The tweeter high-pass');for(const hz of claimed)below(hz,'The tweeter crossover');
    if(finite(corner)&&corner>highest)warnings.push(`A tweeter crossover above ${highest} Hz is outside what the crossover advisor accepts.`);
  }
  if(isBiamp(view.topology)){
    if(!resonances.length)warnings.push(`The tweeter resonance (fs) is not known, so only the ${policy} Hz policy floor applies. Look it up: the high-pass must be at least twice that frequency.`);
    if(view.slope&&6*SLOPES[view.slope][1]<24)warnings.push(`${view.slope} is only ${6*SLOPES[view.slope][1]} dB/octave, the least allowed for a tweeter. LR4 (24 dB/octave) keeps much more bass away from it.`);
    const highpasses=filters||given(plan.bands)?list(plan.bands?.tweeter).map(name=>typeof name==='string'&&filters&&Object.hasOwn(filters,name)?highpassOf(filters[name]):null).filter(Boolean):null;
    if(highpasses?highpasses.length===0:!given(corner))add('missing_tweeter_hpf','The tweeter has no high-pass filter. It can be destroyed without one');
    for(const {hz,order} of highpasses||[]){below(hz,'The tweeter high-pass filter');if(order===null||6*order<gentlest)add('tweeter_hpf_too_gentle',`The tweeter high-pass filter is not a known type of at least ${gentlest} dB/octave`);}
  }
  const mainSub=plan.main_sub_hz??crossovers.main_sub_hz,tweeterHz=corner??crossovers.tweeter_hz;
  if(given(mainSub)&&(!finite(mainSub)||mainSub<=0||mainSub>=NYQUIST_HZ))add('invalid_main_sub',`The main/sub crossover must be above 0 and below ${NYQUIST_HZ} Hz`);
  else if(hasSub(view.topology)&&!given(mainSub))warnings.push('The main/sub crossover is not given.');
  else if(isBiamp(view.topology)&&hasSub(view.topology)&&finite(tweeterHz)&&mainSub>=tweeterHz)add('invalid_main_sub','The main/sub crossover must be below the tweeter crossover');
  for(const [path,key,value] of entriesOf(plan)){
    if(GAIN_KEY.test(key)&&given(value))for(const [place,gain] of leavesOf(value,path)){
      if(!finite(gain))add('invalid_trim',`${place} must be a number`);else if(gain>0)add('positive_trim',`${place} of ${signed(gain,2)} is a boost; only cuts (0 dB or less) are allowed`);
      else if(gain<deepest)warnings.push(`${place} of ${signed(gain)} is below the ${signed(deepest,0)} that a stored configuration accepts. Lower the amplifier gain instead.`);
    }
    if(DELAY_KEY.test(key)&&given(value))for(const [place,delay] of leavesOf(value,path)){
      if(!finite(delay))add('invalid_delay',`${place} must be a number`);else if(delay<0)add('negative_delay',`${place} of ${short(delay)} ms is negative; delay the other channel instead`);
      else if(delay>longest)warnings.push(`A stored configuration accepts at most ${longest} ms of delay; ${place} needs ${short(delay)} ms.`);
    }
    if(key==='scale'&&given(value)&&value!=='dB')add('invalid_trim',`${path} must be dB`);
  }
  for(const key of ['cut_only_trims','limiter_required'])if(key in checks&&checks[key]!==true)add('safety_check_off',`safety_checks.${key} must be true`);
  if('tweeter_hpf_floor_hz' in checks&&!(finite(checks.tweeter_hpf_floor_hz)&&checks.tweeter_hpf_floor_hz>=policy))add('tweeter_hpf_below_floor',`The tweeter floor of the plan is not at least ${policy} Hz`);
}
const trimBand=topology=>isBiamp(topology)?'tweeter':hasSub(topology)?'sub':'main';
// A plan in the form of advise_crossover from the settings of the workbench, for an audit. Nothing is applied.
export function buildCrossoverPlan(config){
  const {topology,tweeter_hpf_hz:tweeterHz,main_sub_hz:subHz,trim_db:trim,tweeter_fs_hz:fs,total_delay_ms:delays}=config,slope=slopeName(config.slope),[family,order]=SLOPES[slope]||[],polarity=recommendPolarity(slope);
  const filters={},bands={main:[]},crossovers={},trims={},add=(band,name,type,parameters)=>{filters[name]={type,parameters};(bands[band]??=[]).push(name);};
  const pass=(band,name,kind,freq)=>add(band,name,'BiquadCombo',{type:`${family}${kind}`,freq,order});
  if(hasSub(topology)&&finite(subHz)){crossovers.main_sub_hz=subHz;pass('main','main_highpass','Highpass',subHz);pass('sub','sub_lowpass','Lowpass',subHz);}
  if(isBiamp(topology)&&finite(tweeterHz)){crossovers.tweeter_hz=tweeterHz;pass('tweeter','tweeter_highpass','Highpass',tweeterHz);pass('main','main_lowpass','Lowpass',tweeterHz);}
  for(const band of ['main',...(isBiamp(topology)?['tweeter']:[]),...(hasSub(topology)?['sub']:[])]){
    trims[band]=band===trimBand(topology)&&finite(trim)?trim:0;add(band,`${band}_trim`,'Gain',{gain:trims[band],inverted:band!=='main'&&polarity==='inverted',mute:false});
    if(delays?.[band])add(band,`${band}_delay`,'Delay',{delay:delays[band],unit:'ms',subsample:true});
  }
  return {topology,slope,sample_rate_hz:48000,crossovers,trims_db:trims,camilladsp_filters:filters,bands,...(finite(fs)&&{tweeter_fs_hz:fs}),
    safety_checks:{tweeter_hpf_floor_hz:computeTweeterFloorHz(fs),cut_only_trims:!(trim>0),limiter_required:true,...(crossovers.tweeter_hz&&{tweeter_hpf_hz:tweeterHz})}};
}

// ---- messages for the agent ----
// Built from checked numbers, known names and fixed text only.
export function placementPrompt({room,distances={},listenerM=null,rt60S=null}){
  try{computeRoomModes(...room,{rt60S});}catch{return null;}
  const places=[...BOUNDARIES.filter(name=>finite(distances[name])).map(name=>`- Speaker to ${plain(name)}: ${both(distances[name])}`),...(finite(listenerM)?[`- Listener to front wall: ${both(listenerM)}`]:[])];
  return ['Help me optimize the speaker placement in this room.',`Room: length ${both(room[0])}, width ${both(room[1])}, height ${both(room[2])}.`,...(places.length?['Distances now:',...places]:['I have not measured the speaker distances yet. Ask me for them.']),
    ...(finite(rt60S)?[`RT60: ${short(rt60S)} s.`]:[]),'Work out the room modes, the Schroeder frequency and the SBIR nulls, and suggest what to move first and by how much.',
    'Keep these limits:','- A null or dip is reposition only. Never boost it.','- A modal peak may be lowered with cut-only EQ (0 dB or less), after placement.','Do not apply anything and do not play any sound.'].join('\n');
}
export function crossoverPrompt(config){
  const {topology,tweeter_fs_hz:fs,tweeter_hpf_hz:tweeterHz,main_sub_hz:subHz,trim_db:trim,main_distance_m:main,sub_distance_m:sub}=config,slope=slopeName(config.slope),biamp=isBiamp(topology);
  if(!TOPOLOGIES.includes(topology)||!slope)return null;
  const hertz=value=>finite(value)&&value>0?`${short(value)} Hz`:'not known yet; ask me';
  return [`Help me design ${biamp?'a bi-amp crossover':'the crossover'} for the speaker topology ${topology}.`,`- Slope: ${slope}`,...(biamp?[`- Tweeter resonance (fs): ${hertz(fs)}`,`- Tweeter crossover: ${hertz(tweeterHz)}`]:[]),
    ...(hasSub(topology)?[`- Main/sub crossover: ${hertz(subHz)}`,`- Listener to main speaker: ${finite(main)&&main>0?both(main):'not measured yet'}`,`- Listener to subwoofer: ${finite(sub)&&sub>0?both(sub):'not measured yet'}`]:[]),...(finite(trim)?[`- Trim: ${signed(trim)}`]:[]),
    'Keep these limits, and correct my values if they break one:',...(biamp?[`- The tweeter high-pass is always there, at ${short(computeTweeterFloorHz(fs))} Hz or higher: the higher of 800 Hz and twice the tweeter resonance.`]:[]),
    '- Cut-only: every trim and EQ gain is 0 dB or less.','- Every delay is 0 ms or more; the closer source gets it.',...(topology==='2.0'?[]:[`- Start with ${recommendPolarity(slope)} polarity for ${slope}, and check it with a measurement.`]),'- Keep the limiter and the speaker protection as they are.',
    'Show me the plan with every filter, trim, polarity and delay. Do not apply anything and do not play any sound.'].join('\n');
}

// ---- answers of the server ----
const near=(a,b)=>finite(a)&&Math.abs(a-b)<=.001;
// The local result with the modes of the server, or null when the answer is malformed or for another room.
export function servedRoom(answer,local){
  const served=record(answer?.room)?answer.room:answer,modes=served?.modes,hz=served?.schroeder?.frequency_hz;
  if(!Array.isArray(modes)||!modes.length||modes.length>MAX_LISTED_MODES||!finite(hz)||hz<=0)return null;
  if(record(served.dimensions_m)&&!DIMENSIONS.every(name=>near(served.dimensions_m[name],local.dimensions_m[name])))return null;
  if(!modes.every(mode=>finite(mode?.frequency_hz)&&mode.frequency_hz>0&&KINDS.indexOf(mode.kind)>0&&typeof mode.label==='string'&&(mode.kind!=='axial'||DIMENSIONS.includes(mode.axis))))return null;
  const count=kind=>modes.filter(mode=>mode.kind===kind).length;
  return {...local,modes,mode_count:finite(served.mode_count)?served.mode_count:modes.length,mode_counts:{axial:count('axial'),tangential:count('tangential'),oblique:count('oblique')},
    schroeder:{...local.schroeder,frequency_hz:hz},warnings:Array.isArray(served.warnings)?texts(served.warnings):local.warnings};
}
// The same for the nulls. The label "do not boost" is set here, whatever the server says.
export function servedSbir(answer,local){
  const served=record(answer?.sbir)?answer.sbir:answer,boundaries=served?.boundaries;
  if(!Array.isArray(boundaries)||boundaries.length!==local.boundaries.length)return null;
  const items=local.boundaries.map(({boundary,distance_m})=>{const item=boundaries.find(other=>other?.boundary===boundary);return finite(item?.null_hz)&&item.null_hz>=1&&(item.distance_m===undefined||near(item.distance_m,distance_m))?{boundary,distance_m,first:item.null_hz}:null;});
  return items.includes(null)?null:{...local,boundaries:local.boundaries.map((item,i)=>({...item,null_hz:items[i].first,reinforcement_hz:2*items[i].first})),warnings:Array.isArray(served.warnings)?texts(served.warnings):local.warnings,nulls:oddNulls(items,SBIR_RANGE_HZ)};
}
const CLASSES={room_mode_peak:'Room mode peak',sbir_null:'SBIR null',modal_null:'Modal null',unexplained_peak:'Unexplained peak',unexplained_dip:'Unexplained dip'};
// What may be done with a feature of classify_measurement_features. Only a clear peak of a room mode may be cut.
export function featureAdvice(feature){
  const peak=feature?.kind==='peak'&&feature.do_not_boost!==true&&!(feature.relative_db<0);
  return !peak?{state:'warn',text:REPOSITION_ONLY}:feature.classification==='room_mode_peak'?{state:'ok',text:CUT_ONLY_CANDIDATE}:{state:'unknown',text:'inspect first — do not boost'};
}
const errorText=error=>maskSecrets([words(error?.message)||'The server did not answer.',...list(error?.requirements).filter(item=>typeof item==='string')].join(' '));

// ---- panel ----
const LOCKED='Unlock with the access token to use the server or ask the agent. The calculations on this page work without it.';
const READ_ONLY='Read-only. Unlock with the access token to use the server or ask the agent. The calculations on this page work without it.';
const LOCAL_ROOM='This server does not offer room calculations yet. The results are calculated on this page with the same formulas.';
const LOCAL_CROSSOVER='This server does not offer crossover design yet. The results are calculated on this page with the same rules.';
const NO_CLASSIFY='This server cannot explain a measurement yet. The tables show what the predictions allow: cut a modal peak, move away from a null.';
const OTHER_ARGUMENTS='This server expects other arguments for this. Update the dashboard, or ask the agent.';
const NOT_UNDERSTOOD='The answer was not understood.';
const BUSY_CHAT='Chat cannot take a message now. The agent may still be working; open Chat to see.';
const OPERATIONS=['room.modes','room.sbir','room.classify','crossover.topologies','crossover.design','crossover.audit'],MAX_ROWS=60;
const pill=(text,state='')=>node('span',`rc-badge ${state}`.trim(),text);
const badges=(items,name)=>{const ul=node('ul','room-crossover-badges');ul.setAttribute('aria-label',name);ul.append(...items.map(({state,text})=>{const item=node('li');item.append(pill(text,state));return item;}));return ul;};
const facts=entries=>{const dl=node('dl','room-crossover-facts');for(const [name,value] of entries){const item=node('div');item.append(node('dt','',name),node('dd','',value));dl.append(item);}return dl;};
const bullets=(items,className='room-crossover-notes')=>{const ul=node('ul',className);ul.append(...items.map(text=>node('li','',text)));return ul;};
// cells: text, or a node such as a badge.
function table(caption,columns,rows,className=''){
  const wrap=node('div','chart-table'),scroll=node('div','chart-table-scroll'),el=node('table',className),head=node('thead'),line=node('tr'),body=node('tbody');scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',caption);
  line.append(...columns.map(text=>{const cell=node('th','',text);cell.setAttribute('scope','col');return cell;}));head.append(line);
  body.append(...rows.map(cells=>{const row=node('tr');row.append(...cells.map((value,i)=>{const cell=node(i?'td':'th');if(!i)cell.setAttribute('scope','row');if(typeof value==='string')cell.textContent=value;else cell.append(value);return cell;}));return row;}));
  el.append(node('caption','',caption),head,body);scroll.append(el);wrap.append(scroll);return wrap;
}
const DISTANCE_FIELDS=['length','width','height',...BOUNDARIES,'listener','main_distance','sub_distance'];
export class RoomCrossoverPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{}}){
    Object.assign(this,{api,host,onHandoff,onUnauthorized});
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.unit='m';this.meters={};this.fields={};this.unitSelects=[];this.sequence=0;this.roomSequence=0;this.classifySequence=0;this.crossoverSequence=0;
    const heading=node('div','card-heading'),title=node('h2','','Room placement & crossover workbench');title.id='room-crossover-title';
    this.badge=node('span','pill room-crossover-badge');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    this.access=node('p','hint room-crossover-access');this.notice=node('p','room-crossover-notice');this.notice.setAttribute('role','status');this.notice.tabIndex=-1;
    this.chatHint=node('p','hint');host.setAttribute('aria-labelledby','room-crossover-title');
    host.append(heading,node('p','hint','See where the room and the walls disturb the bass, and check a crossover against the speaker-safety limits. These are predictions, not measurements. Nothing here plays sound or applies a filter.'),this.access,this.notice,this.buildRoom(),this.buildCrossover(),this.chatHint);
    this.clear();
  }
  // distances get a unit in their caption, which follows the unit choice.
  field(text,tag,id,{type,onEdit,...properties}={}){
    const label=node('label'),caption=node('span','',text),input=node(tag);input.id=`room-crossover-${id.replaceAll('_','-')}`;if(type)input.type=type;for(const [name,value] of Object.entries(properties))input[name]=value;
    label.append(caption,input);if(onEdit){input.oninput=onEdit;input.onchange=onEdit;}return this.fields[id]={label,caption,text,input};
  }
  number(id,text,onEdit,properties={}){return this.field(text,'input',id,{type:'number',step:'any',inputMode:'decimal',value:'',onEdit,...properties});}
  distanceField(id,text,done){return this.number(id,text,()=>{const value=this.read(id);this.meters[id]=value===null?null:this.unit==='ft'?feetToMeters(value):value;done();},{min:0});}
  unitField(id){
    const {label,input}=this.field('Unit','select',id);input.append(...[['m','Metres'],['ft','Feet']].map(([value,text])=>{const option=node('option','',text);option.value=value;return option;}));
    input.value='m';input.onchange=()=>this.setUnit(input.value);this.unitSelects.push(input);return label;
  }
  buildRoom(){
    const section=node('section','room-crossover-section'),inputs=node('div','room-crossover-inputs'),row=node('div','room-crossover-actions'),edit=()=>this.dropRoom();
    inputs.append(this.unitField('unit'),...[['length','Room length'],['width','Room width'],['height','Room height'],['front_wall','Speaker to front wall'],['side_wall','Speaker to side wall'],['floor','Driver to floor (optional)'],['ceiling','Driver to ceiling (optional)'],['listener','Front wall to listener (optional)']].map(([id,text])=>this.distanceField(id,text,edit).label),
      this.number('rt60','RT60, seconds (optional)',edit,{min:ROOM_LIMITS.rt60_s[0],max:ROOM_LIMITS.rt60_s[1],placeholder:`${DEFAULT_RT60_S} assumed`}).label);
    const all=this.field('Also show tangential and oblique modes','input','all_modes',{type:'checkbox'});all.label.className='room-crossover-check';this.showAll=all.input;this.showAll.onchange=()=>this.renderRoom();
    this.serverRoomButton=button('Calculate on the server',()=>this.calculateRoom(),'primary');this.askPlacement=button('Ask agent to optimize speaker placement',()=>this.handoff(this.roomPrompt));row.append(this.serverRoomButton,this.askPlacement);
    this.roomNote=node('p','hint');this.roomStatus=node('p','hint');this.roomStatus.setAttribute('role','status');this.roomView=node('div','room-crossover-room');
    this.classifyBox=node('section','room-crossover-workbench');this.measurement=this.field('Measurement','select','measurement',{onEdit:()=>this.dropClassification()});
    this.classifyButton=button('Explain peaks and dips',()=>this.classify());this.classifyView=node('div');this.classifyView.setAttribute('role','status');const classifyRow=node('div','room-crossover-actions');classifyRow.append(this.classifyButton);
    this.classifyBox.append(node('h4','','Explain a saved measurement'),this.measurement.label,classifyRow,this.classifyView);
    section.append(node('h3','','Room modes & boundary nulls'),node('p','hint','The front wall is the one behind the speakers; the length runs from it to the rear wall. Measure from the front of the driver.'),this.roomNote,inputs,all.label,row,this.roomStatus,this.roomView,this.classifyBox);return section;
  }
  buildCrossover(){
    const section=node('section','room-crossover-section'),inputs=node('div','room-crossover-inputs'),row=node('div','room-crossover-actions'),edit=()=>this.dropCrossover();
    const choice=(id,text,entries,value)=>{const field=this.field(text,'select',id,{onEdit:edit});this.options(field.input,entries,value);return field;};
    this.topology=choice('topology','Speaker topology',TOPOLOGIES.map(id=>[id,TOPOLOGY_LABELS[id]]),'biamp-2way');this.slope=choice('slope','Crossover slope',Object.entries(SLOPES).map(([id,[,order]])=>[id,`${id} · ${6*order} dB/octave`]),'LR4');
    inputs.append(this.topology.label,this.slope.label,this.number('tweeter_fs','Tweeter resonance fs, Hz',edit,{min:0,placeholder:'From the data sheet'}).label,this.number('tweeter_hz','Tweeter crossover, Hz',edit,{min:CROSSOVER_LIMITS.tweeter_floor_hz,max:CROSSOVER_LIMITS.tweeter_max_hz,value:'2500'}).label,
      this.number('main_sub','Main/sub crossover, Hz',edit,{min:20,max:500,value:String(CROSSOVER_LIMITS.main_sub_hz)}).label,this.number('trim','Trim, dB (0 or less)',edit,{max:0,placeholder:'0'}).label,this.unitField('crossover_unit'),
      this.distanceField('main_distance','Listener to main speaker',edit).label,this.distanceField('sub_distance','Listener to subwoofer',edit).label);
    this.designButton=button('Design on the server',()=>this.design(),'primary');this.auditButton=button('Audit on the server',()=>this.audit());this.askCrossover=button('Ask agent to design bi-amp crossover',()=>this.handoff(crossoverPrompt(this.crossoverConfig())));row.append(this.designButton,this.auditButton,this.askCrossover);
    this.crossoverNote=node('p','hint');this.crossoverView=node('div','room-crossover-check-view');this.crossoverStatus=node('p','hint');this.crossoverStatus.setAttribute('role','status');this.serverView=node('div','room-crossover-server');
    section.append(node('h3','','Crossover & subwoofer alignment'),this.crossoverNote,inputs,this.crossoverView,row,this.crossoverStatus,this.serverView);return section;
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
  // Forgets everything from the server, and makes every answer that is still on its way arrive too late. What was typed
  // here stays: it never came from the server, and unlocking must not lose it.
  clear(){
    this.sequence++;this.capabilities=null;this.snapshots=[];this.options(this.topology.input,TOPOLOGIES.map(id=>[id,TOPOLOGY_LABELS[id]]),this.topology.input.value);this.options(this.measurement.input,[],'');
    this.say('');this.dropRoom();this.dropCrossover();
  }
  say(message,error=false){this.notice.textContent=message;this.notice.className=error?'room-crossover-notice error-text':'room-crossover-notice';this.notice.setAttribute('role',error?'alert':'status');this.notice.hidden=!message;}
  options(select,entries,value){
    select.replaceChildren(...entries.map(([id,text])=>{const option=node('option','',text);option.value=id;return option;}));
    select.value=entries.some(([id])=>id===value)?value:entries[0]?.[0]??'';
  }
  // null for an empty field, NaN for something that is not a number.
  read(id){const {input}=this.fields[id];if(input.validity?.badInput)return NaN;const text=String(input.value??'').trim();return text===''?null:Number(text);}
  // The same distances in the other unit. The metres are kept, so going back and forth changes nothing.
  setUnit(unit){
    this.unit=unit==='ft'?'ft':'m';for(const select of this.unitSelects)select.value=this.unit;
    for(const id of DISTANCE_FIELDS)if(finite(this.meters[id]))this.fields[id].input.value=String(Number((this.unit==='ft'?metersToFeet(this.meters[id]):this.meters[id]).toFixed(4)));
    this.renderRoom();this.renderCrossover();this.updateControls();
  }
  length(meters){return this.unit==='ft'?`${fixed(metersToFeet(meters),2)} ft`:`${fixed(meters,2)} m`;}

  // capabilities: the result of the operation of that name. Without it the last known list is used.
  async refresh(capabilities=null){
    if(!this.operator)return;
    if(record(capabilities))this.capabilities=capabilities;
    const sequence=++this.sequence;this.updateControls();
    const [topologies,history]=await Promise.allSettled([this.offers('crossover.topologies')?this.api.operation('crossover.topologies',{}):null,this.offers('room.classify')&&this.offers('acoustic.history')?this.api.operation('acoustic.history',{include_bands:true}):null]);
    if(sequence!==this.sequence)return;
    if([topologies,history].some(answer=>answer.reason?.status===401)){this.onUnauthorized();return;}
    // Only names that this page can check are offered. Without a usable list all of them are.
    const named=list(topologies.value?.topologies??topologies.value).map(item=>record(item)?item.id??item.topology??item.name:item),usable=TOPOLOGIES.filter(id=>named.includes(id)),before=this.topology.input.value;
    this.options(this.topology.input,(usable.length?usable:TOPOLOGIES).map(id=>[id,TOPOLOGY_LABELS[id]]),before);if(this.topology.input.value!==before)this.dropCrossover();
    if(Array.isArray(history.value?.snapshots)){
      const chosen=this.measurement.input.value;this.snapshots=sortSnapshots(history.value.snapshots).filter(measurementOf);
      this.options(this.measurement.input,this.snapshots.map(snapshot=>[snapshot.id,`${words(snapshot.label)||'Unnamed snapshot'} · ${timeText(snapshot.recorded_at)}`]),chosen);if(this.measurement.input.value!==chosen)this.dropClassification();
    }
    this.updateControls();
  }
  // Runs one request. Resolves with {result} or {error}, or null when it came too late or the session ended.
  async ask(operation,args,late){
    let result,error;try{result=await this.api.operation(operation,args);}catch(reason){error=reason||{};}
    if(late())return null;
    if(error?.status===401){this.onUnauthorized();return null;}
    return error?{error}:{result};
  }

  // ---- room ----
  // {room, distances, listener, rt60, analysis, sbir, placement}, or {problem} with what is missing or wrong.
  roomInput(){
    const size=DIMENSIONS.map(name=>this.meters[name]??null),distances=Object.fromEntries(BOUNDARIES.filter(name=>(this.meters[name]??null)!==null).map(name=>[name,this.meters[name]])),listener=this.meters.listener??null,rt60=this.read('rt60');
    if(size.includes(null))return {problem:'Enter the length, width and height of the room to see its modes.',empty:true};
    try{
      const analysis=computeRoomModes(...size,{rt60S:rt60}),placement=recommendPlacement(...size,{frontWallM:distances.front_wall??null,sideWallM:distances.side_wall??null,listenerFromFrontM:listener});
      for(const name of ['floor','ceiling'])if(distances[name]>=size[2])throw new RangeError(`The distance to the ${name} must be less than the room height.`);
      return {room:size,distances,listener,rt60,analysis,sbir:Object.keys(distances).length?computeSbirNulls(distances):null,placement};
    }catch(error){return {problem:error.message};}
  }
  get roomPrompt(){const input=this.roomInput();return input.problem?null:placementPrompt({room:input.room,distances:input.distances,listenerM:input.listener,rt60S:input.rt60});}
  // An answer of the server belongs to one set of numbers. A change of any of them makes it stale.
  dropRoom(){this.roomSequence++;this.calculating=false;this.servedRoom=null;this.servedSbir=null;this.roomMessage='';this.dropClassification();this.renderRoom();this.updateControls();}
  dropClassification(){this.classifySequence++;this.classifying=false;this.classification=null;this.classifyMessage='';this.renderClassification();this.updateControls();}
  roomGroups([length,width,height]){return {options:[{length_m:length,width_m:width,height_m:height},{length,width,height,units:'m'},{dimensions_m:{length,width,height}}]};}
  wallGroups(distances){return Object.entries(distances).map(([name,value])=>({options:[{[`${name}_m`]:value},{[name]:value,units:'m'}]}));}
  async calculateRoom(){
    const input=this.roomInput(),modes=this.offers('room.modes'),walls=this.offers('room.sbir');if(!this.operator||this.calculating||input.problem||!modes&&!walls)return;
    const rt60=input.rt60===null?[]:[{options:[{rt60_s:input.rt60}]}];
    const requests=[modes&&['room.modes',operationArguments(this.spec('room.modes'),[this.roomGroups(input.room),...rt60,{required:false,options:[{max_freq_hz:DEFAULT_MAX_FREQ_HZ}]}])],
      walls&&input.sbir&&['room.sbir',operationArguments(this.spec('room.sbir'),this.wallGroups(input.distances))]].filter(Boolean);
    if(!requests.length)return;
    const sequence=++this.roomSequence,late=()=>sequence!==this.roomSequence;this.calculating=true;this.servedRoom=null;this.servedSbir=null;this.roomMessage='Asking the server…';this.renderRoom();this.updateControls();
    const answers=await Promise.all(requests.map(([name,args])=>args?this.ask(name,args,late):{error:{message:OTHER_ARGUMENTS}}));if(late())return;
    this.calculating=false;const problems=[];
    if(answers.includes(null))this.roomMessage='';else{
      requests.forEach(([name],i)=>{
        const {result,error}=answers[i],served=error?null:name==='room.modes'?servedRoom(result,input.analysis):servedSbir(result,input.sbir);
        if(served)this[name==='room.modes'?'servedRoom':'servedSbir']=served;else problems.push(error?errorText(error):NOT_UNDERSTOOD);
      });
      this.roomMessage=problems.length?`The server could not calculate ${problems.length<requests.length?'all of this':'this'}, so the page did. ${[...new Set(problems)].join(' ')}`:'';
    }
    this.renderRoom();this.updateControls();
  }
  async classify(){
    if(!this.offers('room.classify')||this.classifying)return;
    const snapshot=this.snapshots.find(item=>item.id===this.measurement.input.value),measurement=measurementOf(snapshot),input=this.roomInput(),show=message=>{this.classifying=false;this.classifyMessage=message;this.renderClassification();this.updateControls();};
    this.classification=null;if(!measurement)return show('Choose a saved measurement first.');
    const {freqs_hz,db}=measurement,known=!input.problem,optional=group=>({...group,required:false});
    const args=operationArguments(this.spec('room.classify'),[{options:[{measurement:{freqs_hz,db}},{freqs_hz,db},{snapshot_id:snapshot.id}]},...(known?[optional(this.roomGroups(input.room)),...(input.distances.front_wall?this.wallGroups(input.distances).map(optional):[])]:[])]);
    if(!args)return show(OTHER_ARGUMENTS);
    const sequence=++this.classifySequence;this.classifying=true;this.classifyMessage='Comparing the measurement with the predictions…';this.renderClassification();this.updateControls();
    const answer=await this.ask('room.classify',args,()=>sequence!==this.classifySequence);if(sequence!==this.classifySequence)return;if(!answer)return show('');
    const result=record(answer.result?.classification)?answer.result.classification:answer.result;
    if(answer.error)return show(`The measurement could not be explained. ${errorText(answer.error)}`);
    if(!Array.isArray(result?.features))return show(`The measurement could not be explained. ${NOT_UNDERSTOOD}`);
    this.classification=result;show('');
  }
  renderRoom(){
    const input=this.roomInput();this.roomView.replaceChildren();this.roomStatus.textContent=this.roomMessage;this.roomStatus.hidden=!this.roomMessage;
    if(input.problem){this.roomView.append(node('p',input.empty?'empty':'hint error-text',input.problem));return;}
    const room=this.servedRoom||input.analysis,sbir=this.servedSbir||input.sbir,all=this.showAll.checked===true,{schroeder,ratios,bonello,mode_counts:counts}=room,source=served=>served?'server':'this page';
    const shown=room.modes.filter(mode=>all||mode.kind==='axial'),nulls=sbir?.nulls||[],verdict=bonello.passes===null?'Not enough whole bands':bonello.passes?'Even':`Uneven at ${bonello.failing_bands.map(band=>frequencyText(band.center_hz)).join(', ')}`;
    this.roomView.append(modesChart(room,sbir,all),node('p','hint',`Lines are modes, triangles are nulls. Modes: calculated by ${source(this.servedRoom)}.${sbir?` Nulls: calculated by ${source(this.servedSbir)}.`:''}`),
      facts([['Schroeder frequency',frequencyText(schroeder.frequency_hz)],['RT60',`${short(schroeder.rt60_s)} s, ${schroeder.rt60_source==='given'?'given':'assumed'}`],['Volume',`${fixed(room.volume_m3,1)} m³`],['Lowest mode',frequencyText(room.lowest_mode_hz)],
        ['Modes to 300 Hz',`${counts.axial} axial, ${counts.tangential} tangential, ${counts.oblique} oblique`],['Proportions',`${ratios.normalized.map(value=>fixed(value,2)).join(' : ')}, ${ratios.in_bolt_area?'inside':'outside'} the Bolt area`],['Mode spacing (Bonello)',verdict]]));
    if(room.warnings.length){this.roomView.append(node('h4','','Mode spacing and clusters'),bullets(room.warnings.slice(0,12).map(maskSecrets)));if(room.warnings.length>12)this.roomView.append(node('p','hint',`${room.warnings.length-12} more are not listed.`));}
    this.roomView.append(node('h4','',all?'Room modes':'Axial room modes'),table(all?'Room modes to 300 Hz':'Axial modes to 300 Hz',['Frequency','Mode','Kind','If it measures as a peak'],shown.slice(0,MAX_ROWS).map(mode=>[frequencyText(mode.frequency_hz),mode.label,mode.axis?`${mode.kind}, ${mode.axis}`:mode.kind,pill(CUT_ONLY_CANDIDATE,'ok')]),'room-crossover-modes'));
    if(shown.length>MAX_ROWS)this.roomView.append(node('p','hint',`The lowest ${MAX_ROWS} of ${shown.length} are listed.`));
    this.roomView.append(node('h4','','Boundary nulls (SBIR)'));
    if(nulls.length)this.roomView.append(table('Nulls from 20 to 300 Hz',['Frequency','Boundary','Distance','What to do'],nulls.slice(0,MAX_ROWS).map(item=>[frequencyText(item.frequency_hz),nullName(item),this.length(item.distance_m),pill(item.guidance,'warn')]),'room-crossover-nulls'));
    else this.roomView.append(node('p','hint',sbir?'No null falls between 20 and 300 Hz.':'Enter the distance to the front wall or side wall to see the nulls.'));
    if(nulls.length>MAX_ROWS)this.roomView.append(node('p','hint',`The lowest ${MAX_ROWS} of ${nulls.length} are listed.`));
    this.roomView.append(node('h4','','What to move'),this.suggestions(input.placement,sbir),node('p','room-crossover-rule',SAFETY_RULE));
  }
  suggestions(placement,sbir){
    const ol=node('ol','room-crossover-suggestions'),add=(title,problem,detail)=>{const item=node('li',problem?'problem':'');item.append(node('strong','',title));if(problem)item.append(node('p','room-crossover-problem',problem));item.append(node('p','',detail));ol.append(item);};
    for(const warning of texts(sbir?.warnings))add('Stagger the boundary distances',null,maskSecrets(warning));
    for(const {title,problem,detail} of placement)add(title,problem,detail);
    const named=[...new Map(list(sbir?.nulls).map(item=>[item.boundary,item])).values()];
    if(named.length)add('Move a null out of the way',null,named.map(item=>`${capital(plain(item.boundary))}: ${item.suggestion}`).join(' '));
    return ol;
  }
  renderClassification(){
    this.classifyView.replaceChildren();if(this.classifyMessage)this.classifyView.append(node('p','hint',this.classifyMessage));
    if(!this.classification)return;
    const features=this.classification.features.filter(record);if(!features.length)this.classifyView.append(node('p','hint','No clear peak or dip stands out.'));
    else this.classifyView.append(table('Peaks and dips of the measurement',['Frequency','Level','Probable cause','What to do','Why'],features.slice(0,MAX_ROWS).map(feature=>{const {state,text}=featureAdvice(feature);
      return [frequencyText(feature.frequency_hz),signed(feature.relative_db),Object.hasOwn(CLASSES,String(feature.classification))?CLASSES[feature.classification]:'Unknown',pill(text,state),maskSecrets(words(feature.guidance)||'—')];}),'room-crossover-features'));
    const notes=texts(this.classification.notes);if(notes.length)this.classifyView.append(bullets(notes.slice(0,12).map(maskSecrets)));
  }

  // ---- crossover ----
  // Only what the topology uses, so that a hidden field cannot decide anything.
  crossoverConfig(){
    const topology=this.topology.input.value,config={topology,slope:this.slope.input.value},put=(name,value)=>{if(value!==null&&value!==undefined)config[name]=value;};
    put('trim_db',this.read('trim'));
    if(isBiamp(topology)){put('tweeter_fs_hz',this.read('tweeter_fs'));put('tweeter_hpf_hz',this.read('tweeter_hz'));}
    if(hasSub(topology)){put('main_sub_hz',this.read('main_sub'));put('main_distance_m',this.meters.main_distance);put('sub_distance_m',this.meters.sub_distance);}
    return config;
  }
  // {config, delay, delayProblem, result}. The delay is part of what is checked.
  checkedCrossover(){
    const config=this.crossoverConfig(),{main_distance_m:main,sub_distance_m:sub}=config;let delay=null,delayProblem='';
    if(main!==undefined&&sub!==undefined)try{delay=computeSubwooferDelayMs(main,sub);config.total_delay_ms=delay.total_delay_ms;}catch(error){delayProblem=error.message;}
    return {config,delay,delayProblem,result:validateCrossoverSummary(config)};
  }
  dropCrossover(){this.crossoverSequence++;this.designing=false;this.auditing=false;this.plan=null;this.auditResult=null;this.crossoverMessage='';this.renderCrossover();this.updateControls();}
  async design(){
    if(!this.offers('crossover.design')||this.designing||this.auditing)return;
    const {config,result}=this.checkedCrossover(),{topology,slope,tweeter_fs_hz:fs,tweeter_hpf_hz:tweeterHz,main_sub_hz:subHz}=config,finish=message=>{this.designing=false;this.crossoverMessage=message;this.renderServer();this.updateControls();};
    this.plan=null;this.auditResult=null;if(!result.safe)return finish('Safety limit: correct the violations above first. Nothing was sent.');
    const args=operationArguments(this.spec('crossover.design'),[{options:[{topology}]},{options:[{slope}]},...(isBiamp(topology)?[{options:[{requested_tweeter_hz:tweeterHz},{tweeter_hz:tweeterHz}]},...(fs===undefined?[]:[{options:[{tweeter_driver:{fs_hz:fs}},{tweeter_fs_hz:fs}]}])]:[]),
      ...(subHz===undefined?[]:[{options:[{requested_main_sub_hz:subHz},{main_sub_hz:subHz}]}])]);
    if(!args)return finish(OTHER_ARGUMENTS);
    const sequence=++this.crossoverSequence,late=()=>sequence!==this.crossoverSequence;this.designing=true;this.crossoverMessage='Asking the server for a design…';this.renderServer();this.updateControls();
    const answer=await this.ask('crossover.design',args,late);if(late())return;if(!answer)return finish('');
    const plan=[answer.result?.plan,answer.result?.crossover,answer.result?.design,answer.result].find(record);
    if(answer.error)return finish(`The server made no design; the check above is from this page. ${errorText(answer.error)}`);
    if(!plan||!record(plan.crossovers))return finish(`The server made no design; the check above is from this page. ${NOT_UNDERSTOOD}`);
    if(plan.topology!==topology||slopeName(plan.slope)!==slope)return finish('The server answered with a design for other settings, so it is not shown.');
    this.plan=fs===undefined?plan:{...plan,tweeter_fs_hz:fs};finish(''); // the floor of this tweeter counts, whatever the plan says
    if(this.offers('crossover.audit'))await this.audit();
  }
  // Audits the design of the server when there is one, else the settings of the form.
  async audit(){
    if(!this.offers('crossover.audit')||this.designing||this.auditing)return;
    const plan=this.plan||buildCrossoverPlan(this.checkedCrossover().config),args=operationArguments(this.spec('crossover.audit'),[{options:[{plan},{crossover_plan:plan},{config:plan}]}]),finish=message=>{this.auditing=false;this.crossoverMessage=message;this.renderServer();this.updateControls();};
    this.auditResult=null;if(!args)return finish(OTHER_ARGUMENTS);
    const sequence=++this.crossoverSequence,late=()=>sequence!==this.crossoverSequence;this.auditing=true;this.crossoverMessage='The server is checking the plan…';this.renderServer();this.updateControls();
    const answer=await this.ask('crossover.audit',args,late);if(late())return;if(!answer)return finish('');
    const result=record(answer.result?.audit)?answer.result.audit:answer.result;
    if(answer.error)return finish(`The server did not check the plan; the check above is from this page. ${errorText(answer.error)}`);
    if(typeof result?.safe!=='boolean')return finish(`The server did not check the plan; the check above is from this page. ${NOT_UNDERSTOOD}`);
    this.auditResult=result;finish('');
  }
  warningBox(title,messages){const box=node('div','room-crossover-warning');box.setAttribute('role','alert');box.append(node('strong','',title),bullets(messages,''));return box;}
  renderCrossover(){
    const {config,delay,delayProblem,result}=this.checkedCrossover(),{topology,slope}=config,biamp=isBiamp(topology),sub=hasSub(topology),broken=(...codes)=>result.violations.some(({code})=>codes.includes(code));
    for(const id of ['tweeter_fs','tweeter_hz'])this.fields[id].label.hidden=!biamp;for(const id of ['main_sub','crossover_unit','main_distance','sub_distance'])this.fields[id].label.hidden=!sub;
    const floor=frequencyText(result.tweeterFloorHz),polarity=result.recommendedPolarity,band=biamp&&sub?'tweeter and sub':biamp?'tweeter':'sub',items=[];
    if(biamp)items.push(broken('missing_tweeter_hpf')?{state:'warn',text:'Violation: no tweeter high-pass'}:broken('tweeter_hpf_below_floor','invalid_tweeter_hpf')?{state:'warn',text:`Violation: tweeter high-pass below ${floor}`}:{state:'ok',text:`Tweeter high-pass ≥ ${floor}`});
    items.push(broken('positive_trim')?{state:'warn',text:'Violation: trim is a boost'}:broken('invalid_trim')?{state:'warn',text:'Trim not verified'}:{state:'ok',text:`Cut-only trim · ${signed(config.trim_db??0)}`});
    if(sub)items.push(broken('negative_delay','invalid_delay')||delayProblem?{state:'warn',text:'Delay not verified'}:delay?{state:'ok',text:'Delay ≥ 0 ms'}:{state:'unknown',text:'Delay needs both distances'});
    this.crossoverView.replaceChildren(badges(items,'Speaker-safety checks of these settings'));
    if(!result.safe)this.crossoverView.append(this.warningBox('Safety violation: do not use these settings.',result.violations.map(({message})=>`${message}.`)));
    this.crossoverView.append(facts([...(biamp?[['Tweeter protection floor',`${floor} · the higher of 800 Hz and 2 × fs`]]:[]),['Recommended polarity',polarity===null?'No active crossover':`${capital(polarity)} ${band} with ${slope}`],
      ...(sub?[['Subwoofer alignment',!delay?'—':delay.delay_source==='none'?'No delay needed':`Delay the ${delay.delay_source==='sub'?'subwoofer':'main speakers'} by ${fixed(delay.delay_ms,2)} ms`],['Travel time',delay?`Main ${fixed(delay.main_time_of_flight_ms,2)} ms, sub ${fixed(delay.sub_time_of_flight_ms,2)} ms`:'—']]:[])]));
    if(delayProblem)this.crossoverView.append(node('p','hint error-text',delayProblem));
    if(result.warnings.length)this.crossoverView.append(bullets(result.warnings));
    this.crossoverView.append(node('p','hint','A starting point for ideal drivers at equal distance. Check polarity and delay with a measurement at the listening position, and keep the limiter as the last filter of every output.'));
    this.renderServer();
  }
  renderServer(){
    this.serverView.replaceChildren();this.crossoverStatus.textContent=this.crossoverMessage;this.crossoverStatus.hidden=!this.crossoverMessage;const {plan,auditResult:audit}=this;
    if(plan){
      const result=validateCrossoverSummary(plan),trims=record(plan.trims_db)?Object.entries(plan.trims_db):[],junctions=record(plan.junctions)?Object.values(plan.junctions).filter(record):[];
      this.serverView.append(node('h4','','Design of the server'),badges([result.safe?{state:'ok',text:'Within the limits checked on this page'}:{state:'warn',text:'Violation: do not use this design'}],'Check of the design'));
      if(!result.safe)this.serverView.append(this.warningBox('Safety violation: do not use this design.',result.violations.map(({message})=>`${maskSecrets(message)}.`)));
      this.serverView.append(facts([...(finite(plan.crossovers.tweeter_hz)?[['Tweeter crossover',frequencyText(plan.crossovers.tweeter_hz)]]:[]),...(finite(plan.crossovers.main_sub_hz)?[['Main/sub crossover',frequencyText(plan.crossovers.main_sub_hz)]]:[]),
        ...trims.map(([name,value])=>[`${capital(plain(maskSecrets(name)))} trim`,signed(value)]),...junctions.filter(item=>['normal','inverted'].includes(item.recommended_polarity)).map(item=>[`${capital(maskSecrets(words(item.polarity_band)||'band'))} polarity`,capital(item.recommended_polarity)])]));
      const notes=[...texts(plan.warnings),...texts(plan.notes)];if(notes.length)this.serverView.append(bullets(notes.slice(0,20).map(maskSecrets)));this.serverView.append(node('p','hint','A preview. Nothing was applied.'));
    }
    if(audit){
      const problems=texts(audit.violations),safe=audit.safe===true&&!list(audit.violations).length;this.serverView.append(node('h4','',plan?'Audit of this design by the server':'Audit of these settings by the server'),badges([safe?{state:'ok',text:'The server found no violation'}:{state:'warn',text:'The server found a violation'}],'Audit by the server'));
      if(!safe)this.serverView.append(this.warningBox('Safety violation: do not use this plan.',problems.length?problems.map(maskSecrets):['The server gave no reason.']));
      const warnings=texts(audit.warnings);if(warnings.length)this.serverView.append(bullets(warnings.slice(0,20).map(maskSecrets)));
    }
  }
  async handoff(prompt){
    if(!this.operator||!this.chat.ready||!prompt)return;
    if(await this.onHandoff(prompt)===false)this.say(BUSY_CHAT,true);
  }

  // One place decides what can be pressed. Nodes stay, so a status read never moves the focus.
  updateControls(){
    const {operator}=this,chat=operator&&this.chat.ready,offers=name=>this.offers(name),input=this.roomInput(),room=offers('room.modes')||offers('room.sbir'),crossover=offers('crossover.design')||offers('crossover.audit'),busy=this.designing||this.auditing;
    this.access.textContent=operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=operator;
    this.roomNote.textContent=!operator||!this.operations?'':[...(room?[]:[LOCAL_ROOM]),...(offers('room.classify')?[]:[NO_CLASSIFY])].join(' ');this.roomNote.hidden=!this.roomNote.textContent;
    this.crossoverNote.textContent=operator&&this.operations&&!crossover?LOCAL_CROSSOVER:'';this.crossoverNote.hidden=!this.crossoverNote.textContent;
    this.serverRoomButton.hidden=!room;this.serverRoomButton.disabled=!!this.calculating||!!input.problem||!offers('room.modes')&&!input.sbir;this.serverRoomButton.setAttribute('aria-busy',String(!!this.calculating));
    this.classifyBox.hidden=!offers('room.classify');this.classifyButton.disabled=!!this.classifying||!this.snapshots.length;this.classifyButton.setAttribute('aria-busy',String(!!this.classifying));
    this.designButton.hidden=!offers('crossover.design');this.auditButton.hidden=!offers('crossover.audit');for(const [el,active] of [[this.designButton,this.designing],[this.auditButton,this.auditing]]){el.disabled=!!busy;el.setAttribute('aria-busy',String(!!active));}
    this.askPlacement.disabled=!chat||!!input.problem;this.askCrossover.disabled=!chat;
    this.chatHint.textContent=!operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Asking the agent sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';
    for(const id of DISTANCE_FIELDS)this.fields[id].caption.textContent=`${this.fields[id].text}, ${this.unit}`;
    const [text,state]=!operator?['Locked · calculated here','unknown']:OPERATIONS.some(offers)?['Server checks ready','ok']:['Calculated on this page','unknown'];this.badge.textContent=text;this.badge.className=`pill room-crossover-badge ${state}`;
  }
}
