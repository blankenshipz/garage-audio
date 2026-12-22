// SVG nodes are created explicitly; imported names and metadata never become markup.
export function plotGeometry(series) {
  const clean = series.map(s => ({...s,points:(s.points || []).filter(p => Number.isFinite(p.frequency_hz) && p.frequency_hz > 0 && Number.isFinite(p.db))})).filter(s => s.points.length > 1);
  if (!clean.length) return null;
  const values = clean.flatMap(s => s.points.map(p => p.db));
  const frequencies = clean.flatMap(s => s.points.map(p => p.frequency_hz));
  const fmin = Math.min(20,...frequencies), fmax = Math.max(20000,...frequencies);
  const bottom = Math.floor(Math.min(...values)/10)*10-5, top = Math.ceil(Math.max(...values)/10)*10+5;
  const x = f => 49+Math.log(f/fmin)/Math.log(fmax/fmin)*441;
  const y = db => 205-(db-bottom)/(top-bottom)*180;
  return {clean,fmin,fmax,bottom,top,x,y};
}
const NS='http://www.w3.org/2000/svg';
const svgNode=(tag,attrs={},text)=>{const el=document.createElementNS(NS,tag);Object.entries(attrs).forEach(([k,v])=>el.setAttribute(k,String(v)));if(text!==undefined)el.textContent=text;return el;};
const htmlNode=(tag,text,className)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(className)el.className=className;return el;};
// options: {yLabel, caption}. A series with a dash pattern (e.g. '6 4') also gets a line sample beside its label.
export function renderPlot(container, series, title, {yLabel='dB',caption}={}) {
  container.replaceChildren();
  const geometry = plotGeometry(series);
  if (!geometry) { const empty=document.createElement('p');empty.className='empty';empty.textContent='No verified curve available.';container.append(empty);return; }
  const {clean,fmin,fmax,bottom,top,x,y}=geometry;
  const node=svgNode,dashed=clean.some(s=>s.dash);
  const svg=node('svg',{viewBox:'0 0 520 270',role:'img','aria-label':title});svg.append(node('title',{},title));
  const colors=['#d7b675','#94b5ab','#b79ec6'];
  for(let i=0;i<5;i++){const db=bottom+(top-bottom)*i/4;svg.append(node('line',{x1:49,y1:y(db),x2:490,y2:y(db),stroke:'#343a30','stroke-width':1}));svg.append(node('text',{x:40,y:y(db)+3,fill:'#969d8e','font-size':10,'text-anchor':'end'},db.toFixed(0)));}
  for(const f of [20,50,100,200,500,1000,2000,5000,10000,20000]){if(f<fmin||f>fmax)continue;svg.append(node('line',{x1:x(f),y1:25,x2:x(f),y2:205,stroke:'#292e26','stroke-width':1}));if([20,100,1000,10000,20000].includes(f))svg.append(node('text',{x:x(f),y:224,fill:'#969d8e','font-size':10,'text-anchor':'middle'},f>=1000?`${f/1000}k`:f));}
  clean.forEach((s,i)=>{svg.append(node('path',{d:s.points.map((p,j)=>`${j?'L':'M'}${x(p.frequency_hz).toFixed(2)},${y(p.db).toFixed(2)}`).join(' '),fill:'none',stroke:colors[i%3],'stroke-width':1.8,...(s.dash&&{'stroke-dasharray':s.dash})}));if(dashed)svg.append(node('line',{x1:49+i*148,y1:245.5,x2:73+i*148,y2:245.5,stroke:colors[i%3],'stroke-width':1.8,...(s.dash&&{'stroke-dasharray':s.dash})}));svg.append(node('text',{x:49+i*148+(dashed?30:0),y:249,fill:colors[i%3],'font-size':10},s.label));});
  svg.append(node('text',{x:12,y:14,fill:'#969d8e','font-size':10},yLabel),node('text',{x:503,y:224,fill:'#969d8e','font-size':10},'Hz'));container.append(svg);if(caption)container.append(htmlNode('p',caption,'plot-caption'));
}

const FRAME={left:49,right:500,top:26,bottom:205};
// The bottom of a log axis for a measured zero, which has no logarithm; in percent the smallest value the text shows.
const LOG_FLOOR=.001;
const usable=(value,log)=>typeof value==='number'&&Number.isFinite(value)&&(log?value>0:value>=0);
const hz=f=>f>=1000?`${Number((f/1000).toFixed(2))}k`:String(Number(f.toFixed(1)));
// Layout of values per frequency band: bands on a log-frequency axis with half a band of room at both
// ends, values from zero up or, with log, over whole decades. null when nothing can be drawn.
export function bandGeometry(bands,values,{log=false}={}) {
  const clean=values.filter(value=>usable(value,log)),{left,right,top:high,bottom:low}=FRAME;
  if(!bands.length||!clean.length||bands.some(f=>!usable(f,true)))return null;
  const sorted=[...new Set(bands)].sort((a,b)=>a-b),span=Math.log(sorted.at(-1)/sorted[0]),slot=(right-left)/sorted.length;
  const x=f=>span?left+slot/2+Math.log(f/sorted[0])/span*(right-left-slot):(left+right)/2;
  const peak=Math.max(...clean);let bottom=0,top,ticks;
  if(log){
    const first=Math.floor(Math.log10(Math.min(...clean))),last=Math.max(first+1,Math.ceil(Math.log10(peak)));
    ticks=Array.from({length:last-first+1},(_,i)=>Number(`1e${first+i}`));bottom=ticks[0];top=ticks.at(-1);
  }else{
    const raw=(peak||1)/4,decade=10**Math.floor(Math.log10(raw)),step=[1,2,5,10].find(n=>n*decade>=raw*(1-1e-9))*decade,count=Math.max(1,Math.ceil(peak/step-1e-9));
    ticks=Array.from({length:count+1},(_,i)=>Number((i*step).toPrecision(6)));top=ticks.at(-1);
  }
  const share=log?value=>Math.log(value/bottom)/Math.log(top/bottom):value=>value/top;
  return {x,y:value=>low-share(value)*(low-high),slot,bottom,top,ticks};
}
const BAND_COLORS=['#c08f2c','#2a9d8f','#a074c4'],SHAPES=['circle','square','triangle'],SURFACE='#161916';
function marker(shape,x,y,color,hollow) {
  const attrs={fill:hollow?SURFACE:color,stroke:color,'stroke-width':1.6,class:hollow?'marker hollow':'marker'};
  if(shape==='square')return svgNode('rect',{x:(x-3.5).toFixed(2),y:(y-3.5).toFixed(2),width:7,height:7,...attrs});
  if(shape==='triangle')return svgNode('path',{d:`M${x.toFixed(2)},${(y-4.5).toFixed(2)}l4.5,8h-9z`,...attrs});
  return svgNode('circle',{cx:x.toFixed(2),cy:y.toFixed(2),r:4,...attrs});
}
function legend(entries) {
  const list=htmlNode('ul',undefined,'chart-legend');
  for(const {label,shape,color,dash,hollow,line=true} of entries){
    const item=htmlNode('li'),sample=svgNode('svg',{viewBox:'0 0 30 12',width:30,height:12,'aria-hidden':'true'});
    if(line)sample.append(svgNode('line',{x1:1,y1:6,x2:29,y2:6,stroke:color,'stroke-width':1.8,...(dash&&{'stroke-dasharray':dash})}));
    if(shape)sample.append(marker(shape,15,6,color,hollow));
    item.append(sample,htmlNode('span',label));list.append(item);
  }
  return list;
}
// bands: frequencies in Hz. series: {label, values (one per band, null leaves a gap), limited (true: upper
// bound, hollow marker), slot (colour and marker), noise (faint dashed line without markers)}.
export function renderBandChart(container,{title,bands,series,yLabel='',xLabel='Hz',log=false,reference,limitedLabel,caption,empty='No band could be measured.',format=String}) {
  container.replaceChildren();
  // Smaller values share the floor with zero, so that zero is never drawn above them. Labels keep the real value.
  const place=value=>log&&usable(value,false)?Math.max(value,LOG_FLOOR):value;
  const geometry=series.some(s=>s.values.some(value=>usable(value,false)))?bandGeometry(bands,[...series.flatMap(s=>s.values.map(place)),...(reference?[reference.value]:[])],{log}):null;
  if(!geometry){container.append(htmlNode('p',empty,'empty'));return;}
  const {x,y,slot,ticks}=geometry,{left,right,top,bottom}=FRAME,label={fill:'#a1a49b','font-size':11};
  const svg=svgNode('svg',{viewBox:'0 0 520 244',role:'img','aria-label':title});svg.append(svgNode('title',{},title),svgNode('text',{x:12,y:14,...label},yLabel),svgNode('text',{x:right,y:240,...label,'text-anchor':'end'},xLabel));
  for(const tick of ticks)svg.append(svgNode('line',{x1:left,y1:y(tick),x2:right,y2:y(tick),stroke:'#343a30','stroke-width':1}),svgNode('text',{x:left-7,y:y(tick)+4,...label,'text-anchor':'end'},String(tick)));
  // At least 38 units between frequency labels, so that they never touch.
  const every=Math.max(1,Math.ceil(38/slot));bands.forEach((f,i)=>{if(i%every===0)svg.append(svgNode('text',{x:x(f).toFixed(2),y:222,...label,'text-anchor':'middle'},hz(f)));});
  if(reference)svg.append(svgNode('line',{x1:left,y1:y(reference.value),x2:right,y2:y(reference.value),stroke:'#efa797','stroke-width':1.2,class:'reference'}),svgNode('text',{x:right,y:y(reference.value)-4,...label,'text-anchor':'end'},reference.label));
  const marks=series.filter(s=>!s.noise),spread=Math.min(7,slot/4),entries=[];let anyLimited=false;
  series.forEach((s,index)=>{
    const n=(s.slot??index)%3,color=BAND_COLORS[n],shape=SHAPES[n],shift=s.noise?0:(marks.indexOf(s)-(marks.length-1)/2)*spread,points=[];let path='',open=false;
    bands.forEach((f,i)=>{const value=s.values[i];if(!usable(value,false)){open=false;return;}
      const point=[x(f)+shift,y(place(value))];path+=`${open?'L':'M'}${point[0].toFixed(2)},${point[1].toFixed(2)}`;open=true;points.push([point,value,f,s.limited?.[i]===true]);});
    svg.append(svgNode('path',{d:path,fill:'none',stroke:color,'stroke-width':s.noise?1.2:1.8,...(s.noise&&{'stroke-dasharray':'3 4','stroke-opacity':.65,class:'noise-floor'})}));
    entries.push({label:s.label,color,...(s.noise?{dash:'3 4'}:{shape})});
    if(s.noise)return;
    for(const [[px,py],value,f,limited] of points){
      anyLimited||=limited;const group=svgNode('g');group.append(svgNode('title',{},`${s.label} · ${hz(f)} Hz · ${limited?'≤ ':''}${format(value)}`),svgNode('circle',{cx:px.toFixed(2),cy:py.toFixed(2),r:10,fill:'transparent'}),marker(shape,px,py,color,limited));svg.append(group);
    }
  });
  if(anyLimited)entries.push({label:limitedLabel||'Hollow: upper bound',shape:'circle',color:'#a1a49b',hollow:true,line:false});
  container.append(svg,legend(entries));if(caption)container.append(htmlNode('p',caption,'plot-caption'));
}
// A cell is text, a number, null (not measurable, never 0) or {value, limited, format}.
export function cellText(cell) {
  const {value,limited=false,format=String}=cell!==null&&typeof cell==='object'?cell:{value:cell};
  if(value===null||value===undefined||typeof value==='number'&&!Number.isFinite(value))return 'not measurable';
  return `${limited?'≤ ':''}${format(value)}`;
}
// The numbers behind a chart, in a closed disclosure. The first cell of a row is its heading.
export function renderTable(container,{caption,columns,rows}) {
  const details=htmlNode('details',undefined,'chart-table'),scroll=htmlNode('div',undefined,'chart-table-scroll'),table=htmlNode('table'),head=htmlNode('thead'),body=htmlNode('tbody'),line=htmlNode('tr');
  scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',caption);
  const heading=(text,scope)=>{const cell=htmlNode('th',text);cell.setAttribute('scope',scope);return cell;};
  line.append(...columns.map(column=>heading(column,'col')));head.append(line);
  body.append(...rows.map(cells=>{const row=htmlNode('tr');row.append(...cells.map((cell,i)=>i?htmlNode('td',cellText(cell)):heading(cellText(cell),'row')));return row;}));
  table.append(htmlNode('caption',caption),head,body);scroll.append(table);details.append(htmlNode('summary','Show as table'),scroll);container.replaceChildren(details);
}
