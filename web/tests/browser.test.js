// Real headless Chromium against the real server with a synthetic audio worker. Opt in:
//   GARAGE_BROWSER_EXECUTABLE=/usr/bin/google-chrome GARAGE_BROWSER_PYTHON=<venv python> node --test web/tests/browser.test.js
// Set GARAGE_BROWSER_SCREENSHOTS=<directory> to keep a picture of every page.
import {test,before,after} from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {existsSync,mkdtempSync,writeFileSync,readFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {STEREO,SUB21,STANDBY} from './fixtures.js';
const executable=process.env.GARAGE_BROWSER_EXECUTABLE,python=process.env.GARAGE_BROWSER_PYTHON||'python3',shots=process.env.GARAGE_BROWSER_SCREENSHOTS;
const skip=executable?false:'set GARAGE_BROWSER_EXECUTABLE';
// A bi-amp host before its first configuration: stereo on the woofer pair, Play refused.
const BIAMP={...STEREO,config:{...STEREO.config,policy_layout:'bi-amp',configuration_required:true}};
const TOKEN='synthetic-browser-token-0123456789',PAGES=['listen','setup','tune','improve','check','calibration','verify','advanced'];
const here=path.dirname(fileURLToPath(import.meta.url)),directory=executable?mkdtempSync(path.join(tmpdir(),'garage-browser-')):null;
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
const worker=fixture=>writeFileSync(path.join(directory,'worker.json'),JSON.stringify(fixture));
const firstLine=(child,stream,pattern)=>new Promise((resolve,reject)=>{let text='';child[stream].on('data',data=>{text+=data;const match=text.match(pattern);if(match)resolve(match[1]);});child.on('exit',code=>reject(new Error(`exited ${code}: ${text}`)));});
let server,browser,socket,port,sequence=0;const waiting=new Map(),errors=[],forbidden=[];
function send(method,params={},sessionId){return new Promise((resolve,reject)=>{const id=++sequence;waiting.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params,sessionId}));});}
before(async()=>{
  if(skip)return;
  worker(STEREO);
  server=spawn(python,['-B',path.join(here,'dashboard_fixture.py'),directory,TOKEN],{stdio:['ignore','pipe','inherit']});port=await firstLine(server,'stdout',/^(\d+)\n/);
  browser=spawn(executable,['--headless=new','--no-sandbox','--disable-gpu','--remote-debugging-port=0',`--user-data-dir=${path.join(directory,'profile')}`,'--host-resolver-rules=MAP 192.168.1.10 127.0.0.1','--no-proxy-server','about:blank'],{stdio:['ignore','ignore','pipe']});
  socket=new WebSocket(await firstLine(browser,'stderr',/DevTools listening on (\S+)/));await new Promise(resolve=>{socket.onopen=resolve;});
  socket.onmessage=({data})=>{const message=JSON.parse(data);
    if(message.id){const {resolve,reject}=waiting.get(message.id);waiting.delete(message.id);message.error?reject(new Error(message.error.message)):resolve(message.result);}
    else if(message.method==='Runtime.exceptionThrown')errors.push(message.params.exceptionDetails.exception?.description||message.params.exceptionDetails.text);
    else if(message.method==='Network.responseReceived'&&message.params.response.status===403)forbidden.push(message.params.response.url);};
});
after(async()=>{if(skip)return;socket?.close();browser?.kill('SIGKILL');
  if(server?.exitCode===null){const ended=new Promise(resolve=>server.once('exit',resolve));server.kill();await ended;}
  rmSync(directory,{recursive:true,force:true,maxRetries:5,retryDelay:200});});
async function open(host,{width=1280,hash=''}={}){
  const {browserContextId}=await send('Target.createBrowserContext'),{targetId}=await send('Target.createTarget',{url:'about:blank',browserContextId}),{sessionId}=await send('Target.attachToTarget',{targetId,flatten:true});
  const call=(method,params)=>send(method,params,sessionId);
  await call('Runtime.enable');await call('Network.enable');await call('Page.enable');await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:width<600});
  const evaluate=async expression=>{const result=await call('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(result.exceptionDetails)throw new Error(result.exceptionDetails.exception?.description||expression);return result.result.value;};
  const until=async(expression,label=expression)=>{for(let i=0;i<150;i++){if(await evaluate(expression).catch(()=>false))return;await sleep(100);}throw new Error('Timed out: '+label+'\n'+await evaluate('document.body.innerText.slice(0,800)'));};
  const page={evaluate,until,click:selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`),
    text:selector=>evaluate(`document.querySelector(${JSON.stringify(selector)}).innerText`),
    login:async token=>{await evaluate(`document.querySelector('#token').value=${JSON.stringify(token)};document.querySelector('#login-form').requestSubmit()`);},
    goto:async stage=>{await page.click(`.sidebar nav a[href="#${stage}"]`);await until(`!document.querySelector('#stage-${stage}').hidden`);},
    shot:async name=>{if(!shots)return;const {data}=await call('Page.captureScreenshot',{captureBeyondViewport:false});writeFileSync(path.join(shots,name+'.png'),Buffer.from(data,'base64'));},
    close:()=>send('Target.disposeBrowserContext',{browserContextId})};
  await call('Page.navigate',{url:`http://${host}:${port}/${hash}`});await until(`document.readyState==='complete'&&!!document.querySelector('#stage-listen')`);return page;
}
const operator=async options=>{const page=await open('127.0.0.1',options);await page.until(`document.body.dataset.access==='locked'`);await page.login(TOKEN);await page.until(`document.body.dataset.access==='operator'&&document.body.dataset.deployment==='docker'&&!document.querySelector('#refresh').disabled&&!!document.querySelector('#speakers-human-status').textContent`);return page;};
const visible=`(node=>node.getClientRects().length>0)`;
// Opens every disclosure so nothing hides behind a closed summary.
const controls=filter=>`(()=>{document.querySelectorAll('main details').forEach(d=>d.open=true);return [...document.querySelectorAll('main button,main input,main select,main textarea')].filter(${visible}).filter(${filter}).map(n=>n.id||(n.form?.id||n.closest('section[id]')?.id||'')+'/'+(n.name||n.textContent))})()`;
const stopReachable=`(()=>{const stop=document.querySelector('#speakers-stop'),box=stop.getBoundingClientRect(),hit=document.elementFromPoint(box.x+box.width/2,box.y+box.height/2);return !stop.disabled&&stop.contains(hit)})()`;

test('Listen shows the reported wiring for 2.0, 2.1 and standby',{skip},async()=>{
  worker(STEREO);const page=await operator();
  assert.equal(await page.evaluate('location.hash'),'#listen');
  await page.until(`/Output 4/.test(document.querySelector('#listen-facts').innerText)`);assert.match(await page.text('#music-player-status'),/2\.0/);assert.doesNotMatch(await page.text('#listen'),/Subwoofer/);await page.shot('listen-2.0');
  worker(SUB21);await page.until(`/2\\.1/.test(document.querySelector('#music-player-status').innerText)&&/below 70 Hz/.test(document.querySelector('#listen-facts').innerText)`);
  assert.match(await page.text('#listen-facts'),/Output 5[^]*3:04:0/);await page.shot('listen-2.1');
  worker(STANDBY);await page.until(`/Discovery-only/.test(document.querySelector('#speakers-status').innerText)`);assert.doesNotMatch(await page.text('#listen'),/Output \d/);await page.shot('listen-standby');
  await page.close();
});
test('operator: Stop is reachable on every page, on desktop and phone width',{skip},async()=>{
  worker(STEREO);
  for(const width of [1280,390]){
    const page=await operator({width});
    for(const stage of PAGES){
      await page.goto(stage);assert.equal(await page.evaluate(stopReachable),true,`${stage} at ${width}`);
      await page.evaluate('window.scrollTo(0,document.body.scrollHeight)');assert.equal(await page.evaluate(stopReachable),true,`${stage} scrolled at ${width}`);
      assert.equal(await page.evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`${stage} overflows at ${width}`);await page.evaluate('window.scrollTo(0,0)');await page.shot(`${stage}-${width}`);
    }
    await page.click('#speakers-stop');await page.until(`/^Stop sent/.test(document.querySelector('#speaker-stop-feedback').innerText)`);
    await page.close();
  }
  assert.match(readFileSync(path.join(directory,'calls.log'),'utf8'),/audio\.stop/);
});
test('Docker mode shows no control that can never be used',{skip},async()=>{
  // Every entry waits for something the operator can supply. Anything else disabled is a defect.
  const WAITS=[/^(spotify-|ma-)/,             // Music Assistant to be connected
    /^(profile-edit|peq-)/,                    // a saved profile (selected below)
    /^improve\/Save recommendation/,           // an analyzed proposal and a baseline
    /^(import-submit|before-select|after-select)$/, // a measurement session (created below)
    /^correction-(analyze|propose)$/,          // a selected session
    /^tone-switch$/];                          // an earlier sound to switch back to
  const found={},defects={};
  for(const [name,fixture] of Object.entries({STEREO,SUB21,STANDBY,BIAMP})){
    worker(fixture);const page=await operator();await page.until(`!document.querySelector('#audio-config-layout').disabled&&!document.querySelector('#correction-refresh').disabled`);
    for(const stage of PAGES){
      await page.goto(stage);const disabled=await page.evaluate(controls('n=>n.disabled||n.matches(":disabled")'));
      found[`${name} ${stage}`]=disabled;const rest=disabled.filter(id=>!WAITS.some(pattern=>pattern.test(id)));if(rest.length)defects[`${name} ${stage}`]=rest;
    }
    for(const id of ['volume','mute-button','sub-trim','sub-submit','speakers-setup','speakers-enable'])if(await page.evaluate(`${visible}(document.getElementById('${id}'))`))defects[`${name} ${id}`]='legacy control visible';
    await page.close();
  }
  assert.deepEqual(defects,{});
  // The waiting controls do come alive once their input exists.
  worker(STEREO);const page=await operator(),enabled=id=>page.until(`!document.getElementById('${id}').matches(':disabled')`,id+' enabled');
  await page.goto('tune');await page.evaluate(`(()=>{const s=document.querySelector('#audio-config-layout');s.value='powered-sub-2.1';s.onchange();})()`);await enabled('audio-config-sub');
  await page.goto('improve');await page.evaluate(`[...document.querySelectorAll('#candidate-workspace button')].find(b=>/starter/.test(b.textContent)).click()`);
  await page.until(`!!document.querySelector('.profile-item button:enabled')`);await page.click('.profile-item button');for(const id of ['profile-edit-submit','peq-submit'])await enabled(id);
  await page.goto('calibration');await page.evaluate(`document.querySelector('[data-workflow-op="calibration.plan"]').form.requestSubmit()`);for(const id of ['import-submit','before-select','after-select'])await enabled(id);
  await page.goto('verify');await page.click('#correction-refresh');await page.until(`document.querySelector('#correction-before').options.length>1`);
  await page.evaluate(`(()=>{const s=document.querySelector('#correction-before');s.selectedIndex=1;s.onchange();})()`);await enabled('correction-analyze');
  await page.close();
});
test('Tune: an unconfigured bi-amp host needs an explicit tweeter corner before anything is sent',{skip},async()=>{
  worker(BIAMP);const calls=path.join(directory,'calls.log'),log=()=>(existsSync(calls)?readFileSync(calls,'utf8'):'').split('\n').filter(line=>/^audio\.config\.(?!get)/.test(line)),before=log().length;
  for(const width of [1280,390]){
    const page=await operator({width});await page.goto('tune');await page.until(`!document.querySelector('#audio-config-layout').disabled`);
    assert.match(await page.text('#audio-config-required'),/Play is refused until a configuration for this layout is applied/);
    assert.deepEqual(await page.evaluate(`[...document.querySelectorAll('#audio-configuration form input,#audio-configuration form select')].filter(${visible}).map(n=>[n.name,n.value])`),
      [['layout','bi-amp'],['high_left',''],['high_right',''],['low_left','3'],['low_right','4'],['tweeter_highpass_hz',''],['woofer_lowpass_hz',''],['crossover_type',''],['headroom_db','-6']]);
    assert.deepEqual(await page.evaluate(`[...document.querySelector('#audio-config-layout').options].filter(o=>!o.disabled).map(o=>o.value)`),['bi-amp']);
    await page.evaluate(`(()=>{document.querySelector('#audio-config-high_left').value='1';document.querySelector('#audio-config-high_right').value='2';})()`);
    for(const button of ['#audio-config-apply-now','#audio-configuration form button[type=submit]']){
      await page.evaluate(`document.querySelector('#audio-config-error').hidden=true`);await page.click(button);
      await page.until(`${visible}(document.querySelector('#audio-config-error'))`);assert.match(await page.text('#audio-config-error'),/Tweeter high-pass \(Hz\) is required\. Nothing was applied/);
      assert.equal(await page.evaluate('document.activeElement.id'),'audio-config-tweeter_highpass_hz');
      assert.deepEqual(await page.evaluate(`['aria-invalid','aria-describedby'].map(name=>document.activeElement.getAttribute(name))`),['true','audio-config-biamp-warning audio-config-error']);
    }
    assert.equal(await page.evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`overflows at ${width}`);
    assert.equal(log().length,before);await page.shot(`tune-bi-amp-${width}`);
    // A poll later the typed values are still there.
    if(width===1280)await sleep(6000);assert.equal(await page.evaluate(`document.querySelector('#audio-config-high_left').value`),'1');
    await page.close();
  }
  // With a corner the request goes out; this synthetic worker refuses it, so nothing follows.
  const page=await operator();await page.goto('tune');await page.until(`!document.querySelector('#audio-config-layout').disabled`);
  await page.evaluate(`(()=>{for(const [id,value] of [['high_left','1'],['high_right','2'],['tweeter_highpass_hz','2500']])document.querySelector('#audio-config-'+id).value=value;})()`);
  await page.click('#audio-config-apply-now');await page.until(`/No configuration success is inferred/.test(document.querySelector('#audio-configuration [role=status]').innerText)`);
  assert.deepEqual(log().slice(before),['audio.config.propose']);await page.close();
});
test('Chat stays hidden while locked and old #connect links open Listen',{skip},async()=>{
  worker(STEREO);const page=await open('127.0.0.1',{hash:'#connect'});
  assert.equal(await page.evaluate(`document.querySelector('#nav-chat').hidden&&document.querySelector('#stage-connect').hidden&&!document.querySelector('#stage-listen').hidden`),true);await page.close();
});
test('Chat explains a missing key, then streams a reply, cancels and keeps its history',{skip},async()=>{
  worker(STEREO);const page=await operator(),log=`document.querySelector('#chat-messages').innerText`;
  await page.goto('connect');await page.until(`/Configure an AI provider key to enable agent replies/.test(document.querySelector('#chat-policy-text').innerText)`);
  assert.equal(await page.evaluate(`document.querySelector('#chat-save').disabled`),true);await page.shot('chat-unconfigured');
  writeFileSync(path.join(directory,'agent.json'),JSON.stringify({ANTHROPIC_API_KEY:'synthetic-0123456789'}));
  await page.click('#refresh');await page.until(`/^Agent ready \\(anthropic \\/ claude-opus-5-6\\)/.test(document.querySelector('#chat-policy-text').innerText)&&!document.querySelector('#chat-save').disabled`);
  const send=message=>page.evaluate(`(()=>{document.querySelector('#chat-message').value=${JSON.stringify(message)};document.querySelector('#chat-form').requestSubmit();})()`);
  await send('Which rooms?');await page.until(`/Done: room_list[^]*You have/.test(${log})&&!/yet/.test(${log})&&!document.querySelector('#chat-cancel').hidden`,'partial reply');await page.shot('chat-streaming');
  await page.until(`/You have no rooms yet\\./.test(${log})&&document.querySelector('#chat-cancel').hidden`);
  await page.until(`!document.querySelector('#chat-save').disabled`);await send('wait');await page.until(`/Waiting/.test(${log})&&!document.querySelector('#chat-cancel').hidden`);await page.click('#chat-cancel');
  await page.until(`/Last run cancelled/.test(document.querySelector('#chat-run-state').innerText)`);
  await page.click('#chat-reload');await page.until(`/Which rooms[^]*Done: room_list[^]*no rooms yet[^]*wait[^]*stopped early[^]*Waiting/.test(${log})`,'history');await page.shot('chat-history');
  await page.goto('setup');await page.click('#setup-refresh');await page.until(`/Agent ready/.test(document.querySelector('#setup-readiness').innerText)`);await page.shot('setup-agent');await page.close();rmSync(path.join(directory,'agent.json'));
});
test('Chat: a turn lists its changes; the conversation is renamed, exported, cleared and deleted',{skip},async()=>{
  worker(STEREO);writeFileSync(path.join(directory,'agent.json'),JSON.stringify({ANTHROPIC_API_KEY:'synthetic-0123456789'}));
  for(const width of [1280,390]){
    const page=await operator({width}),feedback=pattern=>page.until(`${pattern}.test(document.querySelector('#chat-feedback').innerText)&&!document.querySelector('#chat-rename').disabled`);
    await page.goto('connect');await page.until(`!document.querySelector('#chat-new').disabled`);await page.click('#chat-new');await feedback('/^New conversation/');
    await page.evaluate(`(()=>{document.querySelector('#chat-message').value='change';document.querySelector('#chat-form').requestSubmit();})()`);
    await page.until(`!!document.querySelector('.chat-changes')&&/2 messages/.test(document.querySelector('#chat-session-meta').innerText)&&/2 change calls/.test(document.querySelector('.chat-mutations')?.innerText)`);
    assert.match(await page.text('.chat-changes'),/Changes made · 2 \(1 failed\)[^]*Created a room[^]*Synthetic room[^]*OK[^]*Set the volume[^]*Failed/);
    assert.equal(await page.evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`overflows at ${width}`);
    await page.evaluate(`document.querySelector('.chat-changes').scrollIntoView({behavior:'instant',block:'end'})`);await page.shot(`chat-changes-${width}`);
    await page.evaluate(`(()=>{window.prompt=()=>'Renamed here';window.confirm=()=>true;window.saved=[];const create=URL.createObjectURL;URL.createObjectURL=blob=>{window.saved.push(blob);return create.call(URL,blob);};HTMLAnchorElement.prototype.click=function(){window.savedAs=this.download;};})()`);
    await page.click('#chat-rename');await feedback('/^Conversation renamed/');assert.match(await page.evaluate(`document.querySelector('#chat-session').selectedOptions[0].text`),/^Renamed here · 2 messages/);
    await page.click('#chat-export');await feedback('/exported/');const file=JSON.parse(await page.evaluate('window.saved[0].text()'));
    assert.equal(file.session.title,'Renamed here');assert.deepEqual(file.tool_calls.map(call=>call.tool),['room_create','audio_volume_set']);assert.match(await page.evaluate('window.savedAs'),/^garage-conversation-[a-f0-9]{8}-[\d-]{10}\.json$/);
    await page.click('#chat-clear');await feedback('/^History cleared/');assert.equal(await page.evaluate(`document.querySelectorAll('.chat-changes,.chat-message').length`),0);
    await page.click('#chat-delete');await page.until(`/^Conversation deleted/.test(document.querySelector('#chat-feedback').innerText)`);await page.close();
  }
  rmSync(path.join(directory,'agent.json'));
});
test('viewer: reads and Stop work, changes are hidden, and the token unlocks them',{skip},async()=>{
  worker(STEREO);forbidden.length=0;const page=await open('192.168.1.10');
  await page.until(`document.body.dataset.access==='viewer'&&/Output 4/.test(document.querySelector('#listen-facts').innerText)`);
  assert.equal(await page.evaluate(`document.querySelector('#login-panel').hidden`),true);assert.equal(await page.text('#access-label'),'View only');
  for(const stage of PAGES){
    await page.goto(stage);assert.equal(await page.evaluate(stopReachable),true,stage);
    if(stage!=='listen')assert.match(await page.text(`#stage-${stage}`),/Unlock with the access token to change settings/);
    const forms=await page.evaluate(`(()=>{document.querySelectorAll('main details').forEach(d=>d.open=true);return [...document.querySelectorAll('main form')].filter(${visible}).map(f=>f.id||f.innerText)})()`);
    assert.deepEqual(forms.filter(id=>id!=='ma-enrollment-form'),[],stage);await page.shot(`viewer-${stage}`);
  }
  await page.click('#speakers-stop');await page.until(`/^Stop sent/.test(document.querySelector('#speaker-stop-feedback').innerText)`);
  await sleep(1500);assert.deepEqual(forbidden,[],'a viewer page must not call operator operations');
  await page.click('#unlock-button');await page.until(`!document.querySelector('#login-panel').hidden`);await page.shot('viewer-unlock');
  await page.login('wrong-token');await page.until(`/not accepted/.test(document.querySelector('#login-error').innerText)`);assert.equal(await page.evaluate(`document.body.dataset.access`),'viewer');
  await page.login(TOKEN);await page.until(`document.body.dataset.access==='operator'`);
  await page.goto('tune');await page.until(`${visible}(document.querySelector('#audio-config-layout'))&&!document.querySelector('#audio-config-layout').disabled`);
  await page.until(`!document.querySelector('#refresh').disabled`);await page.click('#sign-out');await page.until(`document.body.dataset.access==='viewer'`);
  await page.close();
});
test('repeated wrong tokens show a clear wait message',{skip},async()=>{
  worker(STEREO);const page=await open('127.0.0.1');
  for(let i=0;i<7&&!/Too many failed attempts/.test(await page.text('#login-error'));i++){await page.login('wrong-token');await sleep(400);}
  assert.match(await page.text('#login-error'),/Too many failed attempts\. Wait \d+ seconds?, then try again/);await page.close();
});
test('no page raised a script error',{skip},()=>assert.deepEqual(errors,[]));
