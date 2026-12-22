import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {sessionAccess,chatAvailable,deploymentMode,loginErrorText,operatorOnly} from '../access.js';
import {GarageAPI} from '../api.js';
const html=readFileSync(new URL('../index.html',import.meta.url),'utf8'),css=readFileSync(new URL('../style.css',import.meta.url),'utf8');
test('a session is view-only unless the server says can_mutate true',()=>{
  assert.deepEqual(sessionAccess({role:'viewer',access_mode:'trusted-lan',can_mutate:false}),{level:'viewer',canMutate:false,accessMode:'trusted-lan'});
  assert.equal(sessionAccess({role:'automation',access_mode:'token',can_mutate:true}).level,'operator');
  for(const session of [{},{can_mutate:'true'},{role:'automation'}])assert.equal(sessionAccess(session).level,'viewer');
  assert.equal(sessionAccess(null).level,'locked');
});
test('chat is offered when the server reports an agent, configured or not',()=>{
  for(const inference_enabled of [true,false])assert.equal(chatAvailable({agent:{inference_enabled}}),true);
  for(const status of [null,{},{agent:{}},{agent:{inference_enabled:'yes'}}])assert.equal(chatAvailable(status),false);
  assert.match(html,/href="#connect" id="nav-chat" hidden/);
});
test('throttled login says to wait, with the server delay when given',async()=>{
  const api=new GarageAPI(async()=>({ok:false,status:429,headers:new Headers({'Retry-After':'32'}),json:async()=>({ok:false,error:{code:'login_throttled',message:'x'}})}));
  await assert.rejects(api.login('synthetic'),error=>{assert.equal(error.retryAfter,32);assert.match(loginErrorText(error),/Too many failed attempts\. Wait 32 seconds, then try again/);return true;});
  assert.match(loginErrorText({code:'login_throttled'}),/Wait a minute/);assert.match(loginErrorText({status:401,message:'x'}),/not accepted/);
});
test('legacy controls need an explicit legacy-native server, and viewers never see operator controls',()=>{
  assert.equal(deploymentMode({deployment_mode:'docker'}),'docker');assert.equal(deploymentMode({deployment_mode:'other'}),null);assert.equal(deploymentMode(null),null);
  assert.match(css,/body:not\(\[data-deployment="legacy-native"\]\) \[data-legacy\]/);assert.match(css,/body\[data-access="viewer"\] \[data-operator\]/);
  assert.match(html,/master-card" data-legacy/);assert.match(html,/id="speakers-legacy-details" data-legacy hidden/);
  const set=[];operatorOnly({setAttribute:name=>set.push(name)},null,undefined);assert.deepEqual(set,['data-operator']);
});
test('Listen is the default page and Stop sits outside every page',()=>{
  assert.match(html,/class="brand" href="#listen"/);assert.match(html,/<a href="#listen" class="active">Listen/);
  assert.ok(html.indexOf('id="speakers-stop"')<html.indexOf('<main>'));
  // webserver.py hides the login panel on the trusted-LAN page by matching this exact text.
  assert.ok(html.includes('<section id="login-panel"'));assert.match(html,/id="unlock-button"/);
});
test('controls the server never allows are gone from the page',()=>{
  for(const gone of ['media-url','data-playback="play"','data-playback="next"','data-playback="previous"'])assert.ok(!html.includes(gone),gone);
});
