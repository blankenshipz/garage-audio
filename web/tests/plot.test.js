import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {El} from './dom.js';
import {renderPlot,bandGeometry,renderBandChart,renderTable,cellText} from '../plot.js';
const points=level=>[20,200,2000].map(frequency_hz=>({frequency_hz,db:level}));
const curves=host=>host.find('path').filter(el=>el.attributes.fill==='none');

test('renderPlot without options keeps the dB label, solid lines and no caption',()=>{
  const host=new El('div');renderPlot(host,[{label:'A',points:points(-3)}],'Title');
  assert.equal(host.children.length,1);assert.ok(host.find('text').some(el=>el.textContent==='dB'));
  assert.equal(curves(host)[0].attributes['stroke-dasharray'],undefined);
});
test('renderPlot draws a dash pattern on the curve and its label sample, a y label and a caption',()=>{
  const host=new El('div');renderPlot(host,[{label:'Measured',points:points(-3)},{label:'Target',points:points(0),dash:'6 4'}],'Title',{yLabel:'dB SPL',caption:'<b>text</b>'});
  assert.deepEqual(curves(host).map(el=>el.attributes['stroke-dasharray']),[undefined,'6 4']);
  assert.equal(host.find('line').filter(el=>el.attributes['stroke-dasharray']==='6 4').length,1);
  assert.ok(host.find('text').some(el=>el.textContent==='dB SPL'));assert.equal(host.withClass('plot-caption')[0].textContent,'<b>text</b>');
});
test('bandGeometry spaces octaves evenly and starts a linear axis at zero',()=>{
  const g=bandGeometry([63,125,250,500],[.2,.41,null,NaN]);
  assert.ok(Math.abs((g.x(250)-g.x(125))-(g.x(500)-g.x(250)))<1e-9);assert.ok(g.x(63)>49&&g.x(500)<500);
  assert.equal(g.bottom,0);assert.ok(g.top>=.41);assert.equal(g.y(0),205);assert.ok(g.y(.4)<g.y(.2));assert.deepEqual(g.ticks,[0,.2,.4,.6]);
});
test('bandGeometry in log mode covers whole decades; zero cannot be placed',()=>{
  const g=bandGeometry([100,1000],[0,.03,5],{log:true});
  assert.deepEqual(g.ticks,[.01,.1,1,10]);assert.ok(Math.abs((g.y(.1)-g.y(1))-(g.y(1)-g.y(10)))<1e-9);
  assert.deepEqual(bandGeometry([100],[1],{log:true}).ticks,[1,10]);
});
test('bandGeometry handles a single band and refuses nothing to draw',()=>{
  assert.equal(bandGeometry([1000],[.3]).x(1000),274.5);assert.ok(bandGeometry([63,125],[0]).top>0);
  for(const args of [[[],[1]],[[100],[null]],[[0,100],[1]],[[100],[0],{log:true}]])assert.equal(bandGeometry(...args),null);
});
test('renderBandChart breaks the line at null, never drawing it as zero, and marks limited values hollow',()=>{
  const host=new El('div');
  renderBandChart(host,{title:'T',bands:[63,125,250,500],series:[{label:'T20',values:[.5,null,.3,.2],limited:[true,true,false,false]}],limitedLabel:'Hollow: bound',format:v=>`${v} s`});
  assert.equal(curves(host)[0].attributes.d.match(/M/g).length,2);assert.equal(curves(host)[0].attributes.d.match(/L/g).length,1);
  const chart=host.children[0];assert.equal(chart.withClass('marker').length,3);assert.equal(chart.withClass('hollow').length,1);
  assert.deepEqual(chart.find('g').map(el=>el.children[0].textContent),['T20 · 63 Hz · ≤ 0.5 s','T20 · 250 Hz · 0.3 s','T20 · 500 Hz · 0.2 s']);
  assert.match(host.withClass('chart-legend')[0].text(),/T20[^]*Hollow: bound/);
});
test('renderBandChart draws noise floors as faint dashes without markers, and the reference line',()=>{
  const host=new El('div');
  renderBandChart(host,{title:'T',bands:[100,200],log:true,series:[{label:'H2',values:[.5,.6],slot:0},{label:'H2 floor',values:[.1,.1],slot:0,noise:true}],reference:{value:5,label:'5 %'}});
  const [floor]=host.withClass('noise-floor');assert.equal(floor.attributes['stroke-dasharray'],'3 4');assert.ok(floor.attributes['stroke-opacity']<1);
  assert.equal(host.children[0].withClass('marker').length,2);assert.equal(host.withClass('reference').length,1);assert.ok(host.find('text').some(el=>el.textContent==='5 %'));
  assert.doesNotMatch(host.text(),/Hollow/);
});
test('renderBandChart in log mode draws a measured zero at the bottom; only null is a gap',()=>{
  const host=new El('div'),draw=values=>renderBandChart(host,{title:'T',bands:[100,200,400],log:true,series:[{label:'H2',values}],reference:{value:5,label:'5 %'},format:v=>`${v} %`});
  draw([.5,0,.2]);const [curve]=curves(host);assert.equal(curve.attributes.d.match(/M/g).length,1);
  assert.equal(host.children[0].withClass('marker').length,3);assert.match(curve.attributes.d,/L[\d.]+,205\.00L/);
  assert.equal(host.find('g')[1].children[0].textContent,'H2 · 200 Hz · 0 %');
  draw([.5,null,.2]);assert.equal(curves(host)[0].attributes.d.match(/M/g).length,2);assert.equal(host.children[0].withClass('marker').length,2);
  draw([0,.00001,0]);assert.equal(curves(host)[0].attributes.d.match(/,205\.00/g).length,3);
});
test('renderBandChart says so when every value is null, also with a reference line',()=>{
  const host=new El('div');renderBandChart(host,{title:'T',bands:[100],series:[{label:'H2',values:[null]}],reference:{value:5,label:'5 %'},empty:'Nothing.'});
  assert.equal(host.find('svg').length,0);assert.equal(host.text(),'Nothing.');
});
test('renderTable is a labelled disclosure; null is not measurable and limited values are upper bounds',()=>{
  const host=new El('div');renderTable(host,{caption:'Cap',columns:['Band','T20'],rows:[['63 Hz',null],['125 Hz',{value:.5,limited:true}],['250 Hz',{value:null,limited:true}],['500 Hz',0]]});
  assert.equal(host.children[0].tag,'details');assert.equal(host.find('caption')[0].textContent,'Cap');
  assert.deepEqual(host.find('th').map(el=>el.attributes.scope),['col','col','row','row','row','row']);
  assert.deepEqual(host.find('td').map(el=>el.textContent),['not measurable','≤ 0.5','not measurable','0']);assert.equal(cellText(NaN),'not measurable');
});
test('plot.js builds nodes only: no markup parsing, storage or external source',()=>{
  const source=readFileSync(new URL('../plot.js',import.meta.url),'utf8').replace("'http://www.w3.org/2000/svg'",'');
  assert.doesNotMatch(source,/innerHTML|outerHTML|insertAdjacentHTML|localStorage|sessionStorage|https?:\/\//);
});
