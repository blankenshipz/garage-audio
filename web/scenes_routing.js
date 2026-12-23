// Listening scenes and source routing. Scenes can be previewed, applied and reverted; routing rules are only
// inspected and simulated, in this page. Nothing here starts playback. Scene names, descriptions, rule names,
// notes and server messages are untrusted, so every text goes into the page as textContent, never as markup.
import {signed,frequencyText} from './acoustic.js';
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const record=value=>!!value&&typeof value==='object'&&!Array.isArray(value);
const whole=(value,low,high)=>Number.isInteger(value)&&value>=low&&value<=high;
const list=value=>Array.isArray(value)?value:[];
const words=value=>typeof value==='string'?value.trim():'';
const node=(tag,className,text)=>{const el=document.createElement(tag);if(className)el.className=className;if(text!==undefined)el.textContent=text;return el;};
const button=(text,onclick,className='')=>{const el=node('button',className,text);el.type='button';el.onclick=onclick;return el;};

// ---- listening scenes ----
export const PLAY_CAP_MINUTES=240; // the device worker enforces it; no scene or rule can extend it
export const SCENE_ID=/^[a-z0-9][a-z0-9_-]{0,39}$/;
export const BUILTIN_SCENES=['reference','late_night','speech_podcast','garage_party','background_ambient'];
const FILTER_TYPES={Peaking:'Peak',Lowshelf:'Low shelf',Highshelf:'High shelf'},CHANNELS={mains:'Mains',sub:'Subwoofer'};
export const validSceneId=id=>typeof id==='string'&&SCENE_ID.test(id);
export const sceneKind=scene=>scene.kind==='builtin'||scene.kind===undefined&&BUILTIN_SCENES.includes(scene.id)?'builtin':'custom';
export const sceneName=scene=>words(scene?.name)||String(scene?.id??'Unnamed scene');
// The entries this page can show. One without a valid ID cannot be applied or named to the agent.
export function usableScenes(scenes){
  const seen=new Set();
  return list(scenes).filter(scene=>record(scene)&&validSceneId(scene.id)&&!seen.has(scene.id)&&seen.add(scene.id));
}
// Active first, then built-in, then custom; otherwise the server's order.
export function sortScenes(scenes,activeId=null){
  const rank=scene=>scene.id===activeId?0:sceneKind(scene)==='builtin'?1:2;
  return usableScenes(scenes).sort((a,b)=>rank(a)-rank(b));
}
export function filterScenes(scenes,kind='all'){return kind==='all'?scenes:scenes.filter(scene=>sceneKind(scene)===kind);}
// Filters per channel. null: the payload does not say, which is not the same as "no filter".
export function sceneFilters(scene){
  if(!record(scene?.filters))return null;
  const channels={};
  for(const channel of Object.keys(CHANNELS)){
    const filters=scene.filters[channel]??[];if(!Array.isArray(filters)||!filters.every(record))return null;
    channels[channel]=filters.map(({type='Peaking',freq,q,gain})=>({type,freq,q,gain,boost:finite(gain)&&gain>0}));
  }
  return channels;
}
export function filterText({type,freq,q,gain,boost}){
  return `${Object.hasOwn(FILTER_TYPES,type)?FILTER_TYPES[type]:'Unknown filter type'} · ${frequencyText(freq)} · ${signed(gain)} · Q ${finite(q)?q:'—'}${boost?' · boost, not allowed':''}`;
}
// state: ok, info (nothing to check), unknown (not reported) or warn (outside the limits; Apply stays off).
export function sceneSafety(scene){
  const channels=sceneFilters(scene),filters=channels?Object.values(channels).flat():[],trim=scene?.sub_trim_db??null,ceiling=scene?.max_volume_pct??null,minutes=scene?.duration_minutes??null;
  const boosted=filters.some(filter=>filter.boost)||finite(trim)&&trim>0;
  const known=!!channels&&filters.every(({type,freq,gain})=>Object.hasOwn(FILTER_TYPES,type)&&finite(freq)&&finite(gain))&&(trim===null||finite(trim));
  const touchesLimiter=record(scene)&&Object.keys(scene).some(key=>/limiter|protection|headroom/i.test(key));
  return [
    {id:'cut_only',...(boosted?{state:'warn',badge:'Not cut-only',text:'This scene contains a boost. Scenes may only cut, so do not use it.'}
      :known?{state:'ok',badge:'Cut-only EQ',text:'EQ and subwoofer trim only cut; nothing is boosted.'}
      :{state:'unknown',badge:'EQ not verified',text:'The EQ of this scene is incomplete or not understood, so cut-only is not verified.'})},
    {id:'limiter',...(touchesLimiter?{state:'warn',badge:'Limiter setting',text:'This scene carries a limiter, protection or headroom setting. A scene must not have one.'}
      :{state:'ok',badge:'Limiter preserved',text:'The limiter and the speaker protection stay as they are; a scene has no setting for them.'})},
    {id:'play_cap',...(minutes===null?{state:'info',badge:'4 h play cap',text:`No duration of its own. The play cap of ${PLAY_CAP_MINUTES} min (4 hours) applies.`}
      :whole(minutes,1,PLAY_CAP_MINUTES)?{state:'ok',badge:`${minutes} min`,text:`The scene lasts ${minutes} min, inside the play cap of ${PLAY_CAP_MINUTES} min (4 hours).`}
      :{state:'warn',badge:'Duration outside cap',text:`The duration is not valid. It must be 1 to ${PLAY_CAP_MINUTES} min (the 4-hour play cap).`})},
    {id:'volume',...(ceiling===null?{state:'info',badge:'No volume ceiling',text:'No volume ceiling of its own; the volume stays as it is.'}
      :whole(ceiling,1,100)?{state:'ok',badge:`Volume ceiling ${ceiling}%`,text:`A volume above ${ceiling}% is lowered to it when the scene is applied; it is never raised.`}
      :{state:'warn',badge:'Volume ceiling invalid',text:'The volume ceiling is not valid. It must be 1 to 100%.'})}];
}
export function sceneBlocked(scene){return sceneSafety(scene).some(check=>check.state==='warn');}
export function activeView(active,scenes=[]){
  if(!record(active))return {state:'none',label:'No scene active',detail:'No scene is active. The speakers use your own settings.'};
  const name=sceneName(usableScenes(scenes).find(scene=>scene.id===active.id)||active),since=finite(active.applied_at)?`, applied ${new Date(active.applied_at*1000).toLocaleString()}`:'';
  const expired=active.expired===true?' Its duration has ended; nothing is reverted by itself.':'';
  if(active.matches_configuration===false)return {state:'changed',label:'Changed since',detail:`“${name}” was the last scene${since}, but the sound settings were changed afterwards.${expired}`};
  if(active.matches_configuration!==true)return {state:'unconfirmed',label:'Active · not confirmed',detail:`“${name}” is the last scene${since}. The audio service did not confirm that it is still in place.${expired}`};
  return {state:active.expired===true?'expired':'active',label:active.expired===true?'Active · time ended':'Active',detail:`“${name}” is active${since}.${expired}`};
}
export function sceneBadges(scene,active=null){
  const badges=[{type:sceneKind(scene),text:sceneKind(scene)==='builtin'?'Built-in':'Custom'}];
  if(record(active)&&active.id===scene.id){const view=activeView(active);badges.unshift({type:`active ${view.state}`,text:view.label});}
  return [...badges,...sceneSafety(scene).filter(check=>check.id!=='limiter'||check.state==='warn').map(check=>({type:check.state,text:check.badge}))];
}

// ---- source routing: the semantics of garage_audio/source_routing.py ----
export const SOURCES=['spotify','airplay','music_assistant','line_in','optical','bluetooth','any'];
export const DAYS=['mon','tue','wed','thu','fri','sat','sun'];
export const SOURCE_LABELS={spotify:'Spotify',airplay:'AirPlay',music_assistant:'Music Assistant',line_in:'Line input',optical:'Optical input',bluetooth:'Bluetooth',any:'Any source'};
const DAY_LABELS={mon:'Mon',tue:'Tue',wed:'Wed',thu:'Thu',fri:'Fri',sat:'Sat',sun:'Sun'};
const ACTIONS=['scene_id','max_volume_pct','default_volume_pct','max_play_minutes','cut_only_trim_db','notes'],CAPS=['max_volume_pct','max_play_minutes','cut_only_trim_db'];
const RULE_ID=/^[a-z0-9][a-z0-9_-]{0,63}$/,HHMM=/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/,DAY_MINUTES=1440,WEEK_MINUTES=7*DAY_MINUTES,MAX_RULES=32;
const minute=hhmm=>Number(hhmm.slice(0,2))*60+Number(hhmm.slice(3));
const choice=(value,allowed)=>{const text=words(value).toLowerCase();return allowed.includes(text)?text:null;};
const general=value=>String(Number(value.toPrecision(6))); // Python's format "g"
const given=value=>value!==null&&value!==undefined;
export const compareRules=(a,b)=>a.priority-b.priority||(a.id<b.id?-1:a.id>b.id?1:0);
// A normalized copy, or {error}. Nothing is clamped: a rule outside the limits is not used at all.
export function normalizeRule(rule){
  if(!record(rule))return {error:'not a rule'};
  const {enabled=true,priority=100}=rule,source=choice(rule.source,SOURCES);
  if(typeof rule.id!=='string'||!RULE_ID.test(rule.id))return {error:'the id is not valid'};
  if(!words(rule.name))return {error:'the name is missing'};
  if(typeof enabled!=='boolean')return {error:'enabled is not true or false'};
  if(!whole(priority,1,1000))return {error:'the priority is not a whole number from 1 to 1000'};
  if(!source)return {error:'the source is not known'};
  let window=null;
  if(given(rule.window)){
    const {start_hhmm,end_hhmm,days=null}=rule.window;
    if(![start_hhmm,end_hhmm].every(time=>typeof time==='string'&&HHMM.test(time))||start_hhmm===end_hhmm)return {error:'the time window is not valid'};
    const chosen=days===null?null:list(days).map(day=>choice(day,DAYS));
    if(chosen&&(!chosen.length||chosen.includes(null)))return {error:'the days of the time window are not valid'};
    window={start_hhmm,end_hhmm,days:chosen&&DAYS.filter(day=>chosen.includes(day))};
  }
  if(!record(rule.actions))return {error:'the actions are missing'};
  const actions=Object.fromEntries(ACTIONS.filter(field=>given(rule.actions[field])).map(field=>[field,rule.actions[field]]));
  if(!Object.keys(actions).length)return {error:'the actions are missing'};
  if('scene_id' in actions&&!validSceneId(actions.scene_id))return {error:'the scene id is not valid'};
  for(const [field,high] of [['max_volume_pct',100],['default_volume_pct',100],['max_play_minutes',PLAY_CAP_MINUTES]])if(field in actions&&!whole(actions[field],1,high))return {error:`${field} is not a whole number from 1 to ${high}`};
  if((actions.default_volume_pct??0)>(actions.max_volume_pct??100))return {error:'the default volume is above the volume limit'};
  if('cut_only_trim_db' in actions){const trim=actions.cut_only_trim_db;if(!finite(trim)||trim< -24||trim>0)return {error:'cut_only_trim_db is not from -24 to 0 dB; a rule can only cut'};actions.cut_only_trim_db=trim||0;}
  if('notes' in actions&&typeof actions.notes!=='string')return {error:'the notes are not text'};
  return {rule:{id:rule.id,name:words(rule.name),enabled,priority,source,window,actions}};
}
// {rules: in the order in which they are tried, rejected: [{id, reason}]}
export function normalizeRules(payload){
  const rules=[],rejected=[],seen=new Set();
  for(const item of list(payload)){
    const {rule,error}=normalizeRule(item),reason=error||(seen.has(rule.id)?'another rule has the same id':rules.length>=MAX_RULES?`there are more than ${MAX_RULES} rules`:'');
    if(reason){rejected.push({id:typeof item?.id==='string'?item.id:'(no id)',reason});continue;}
    seen.add(rule.id);rules.push(rule);
  }
  return {rules:rules.sort(compareRules),rejected};
}
export const isOvernight=window=>!!window&&window.start_hhmm>window.end_hhmm;
// The minutes of the week, from Monday 00:00, in which a rule applies. Days name the day on which a window starts.
export function ruleCoverage(rule){
  const covered=new Uint8Array(WEEK_MINUTES);if(!rule.window)return covered.fill(1);
  const start=minute(rule.window.start_hhmm),length=(minute(rule.window.end_hhmm)-start+DAY_MINUTES)%DAY_MINUTES;
  for(const day of rule.window.days||DAYS){
    const from=DAYS.indexOf(day)*DAY_MINUTES+start;
    for(let i=0;i<length;i++)covered[(from+i)%WEEK_MINUTES]=1; // Sunday night continues on Monday
  }
  return covered;
}
const sourceCovers=(rule,other)=>rule.source==='any'||rule.source===other.source;
const sameActions=(a,b)=>ACTIONS.every(field=>a[field]===b[field]);
function conflictOf(first,second,one,two){
  if(!sourceCovers(first,second)&&!sourceCovers(second,first)||!one.some((bit,i)=>bit&&two[i]))return null;
  const high=first.id,low=second.id,base={rule_ids:[high,low],higher_rule_id:high,lower_rule_id:low,sources:[...new Set([first.source,second.source])]};
  if(first.priority===second.priority)return {kind:'priority_tie',severity:sameActions(first.actions,second.actions)?'info':'warning',...base,
    summary:`${high} and ${low} overlap and both have priority ${first.priority}; ${high} wins only because its id sorts first`,recommendation:`Give ${high} and ${low} different priorities`};
  if(sourceCovers(first,second)&&two.every((bit,i)=>!bit||one[i]))return {kind:'shadowed_rule',severity:'warning',...base,
    summary:`${low} (priority ${second.priority}) never wins: ${high} (priority ${first.priority}) always applies when it does`,
    recommendation:`Give ${low} a priority number below ${first.priority}, narrow ${high}, or disable ${low}. Until then ${low} only adds its limits, when safety caps are merged`};
  return null;
}
// Pairs of enabled rules, in order. A rule that only several others together shadow is not reported.
export function detectConflicts(payload){
  const rules=normalizeRules(payload).rules.filter(rule=>rule.enabled),coverage=rules.map(ruleCoverage);
  return rules.flatMap((first,i)=>rules.slice(i+1).map((second,j)=>conflictOf(first,second,coverage[i],coverage[i+1+j]))).filter(Boolean);
}
// What this page finds, plus what only the server reports.
export function mergeConflicts(own,reported){
  const key=conflict=>`${conflict.kind}|${[...conflict.rule_ids].sort().join('|')}`,seen=new Set(own.map(key)),merged=[...own];
  for(const item of list(reported)){
    if(!record(item)||!Array.isArray(item.rule_ids)||!item.rule_ids.length||!item.rule_ids.every(id=>typeof id==='string'))continue;
    const conflict={kind:String(item.kind??''),severity:item.severity==='info'?'info':'warning',rule_ids:item.rule_ids,summary:words(item.summary),recommendation:words(item.recommendation),reported:true};
    if(!seen.has(key(conflict))){seen.add(key(conflict));merged.push(conflict);}
  }
  return merged;
}
const CONFLICTS={priority_tie:'Priority tie',shadowed_rule:'Shadowed rule'};
export const conflictLabel=kind=>Object.hasOwn(CONFLICTS,kind)?CONFLICTS[kind]:'Conflict';
// The strictest cap of every matching rule. Changes `actions` and returns what was changed.
function mergeCaps(actions,matched){
  const clamps=[];
  for(const field of CAPS){
    const having=matched.filter(rule=>field in rule.actions);if(!having.length)continue;
    const to=Math.min(...having.map(rule=>rule.actions[field])),rule_ids=having.filter(rule=>rule.actions[field]===to).map(rule=>rule.id);
    if(actions[field]!==to){clamps.push({field,from:actions[field]??null,to,rule_ids,reason:'the strictest limit of all matching rules applies'});actions[field]=to;}
    if(field==='max_volume_pct'&&(actions.default_volume_pct??0)>to){clamps.push({field:'default_volume_pct',from:actions.default_volume_pct,to,rule_ids,reason:'the default volume cannot be above the volume limit'});actions.default_volume_pct=to;}
  }
  return clamps;
}
// A dry run of source_routing.evaluate_source. null when the question itself is not valid.
export function evaluateRules(payload,source,at_time,day,merge_safety_caps=true){
  if(!SOURCES.includes(source)||!DAYS.includes(day)||typeof at_time!=='string'||!HHMM.test(at_time))return null;
  const at=DAYS.indexOf(day)*DAY_MINUTES+minute(at_time);
  const matched_rules=normalizeRules(payload).rules.filter(rule=>rule.enabled&&['any',source].includes(rule.source)&&ruleCoverage(rule)[at]);
  const winning_rule=matched_rules[0]??null,effective_actions={...winning_rule?.actions};
  const safety_clamps=merge_safety_caps&&matched_rules.length>1?mergeCaps(effective_actions,matched_rules):[],when=`${source} on ${day} at ${at_time}`;
  const explanation=!winning_rule?`No enabled rule matches ${when}.`
    :`Rule ${winning_rule.id} (priority ${winning_rule.priority}) applies to ${when}${matched_rules.length>1?`, first of ${matched_rules.length} matching rules.`:'; no other rule matches.'}`
      +safety_clamps.map(({field,from,to,rule_ids})=>` ${field} is ${general(to)} instead of ${from===null?'unset':general(from)} because of ${rule_ids.join(', ')}.`).join('');
  return {source,at_time,day,merge_safety_caps,matched_rules,winning_rule,effective_actions,safety_clamps,explanation};
}
export function windowTags(window){
  if(!window)return ['Always'];
  return [`${window.start_hhmm}–${window.end_hhmm}`,window.days?window.days.map(day=>DAY_LABELS[day]).join(', '):'Every day',...(isOvernight(window)?['Overnight · ends the next day']:[])];
}
const FIELD_LABELS={max_volume_pct:'Volume limit',default_volume_pct:'Default volume',max_play_minutes:'Play time',cut_only_trim_db:'Level cut'};
const fieldText=(field,value)=>!given(value)?'not set':field==='cut_only_trim_db'?signed(value):field==='max_play_minutes'?`${value} min`:`${value}%`;
// The first payload that carries routing rules: {rules, conflicts, evaluations}, or null.
export function routingPayload(...payloads){
  for(const payload of payloads)if(record(payload)&&Array.isArray(payload.rules))return {rules:payload.rules,conflicts:list(payload.conflicts),
    evaluations:[...list(payload.evaluations),payload.evaluation].map(item=>words(item?.explanation)).filter(Boolean)};
  return null;
}
// Read operations a server may offer for the reports of "garage-audio routing list" and "conflicts".
// None is called unless the server lists it and it needs no argument.
const ROUTING_OPERATIONS={rules:['routing_list','routing.list','source_routing_list','source_routing.list'],conflicts:['routing_conflicts','routing.conflicts','source_routing_conflicts','source_routing.conflicts']};
export function routingOperation(operations,kind){
  return record(operations)?ROUTING_OPERATIONS[kind].find(name=>Object.hasOwn(operations,name)&&!list(operations[name]?.required).length)??null:null;
}

// ---- messages for the agent ----
// Built from a checked ID, known field names and numbers only: a scene name or description must not become an
// instruction. null when the ID is not valid.
export function customizePrompt(scene){
  if(!validSceneId(scene?.id))return null;
  const channels=sceneFilters(scene),facts=[];
  for(const [channel,filters] of Object.entries(channels||{}))for(const {type,freq,q,gain,boost} of filters)
    if(Object.hasOwn(FILTER_TYPES,type)&&[freq,q,gain].every(finite)&&!boost)facts.push(`- filters.${channel}: ${type}, freq ${freq}, q ${q}, gain ${gain}`);
  if(finite(scene.sub_trim_db)&&scene.sub_trim_db<=0)facts.push(`- sub_trim_db: ${scene.sub_trim_db}`);
  const ceiling=whole(scene.max_volume_pct,1,100)?scene.max_volume_pct:null;if(ceiling)facts.push(`- max_volume_pct: ${ceiling}`);
  if(whole(scene.duration_minutes,1,PLAY_CAP_MINUTES))facts.push(`- duration_minutes: ${scene.duration_minutes}`);
  return [`Help me customize the listening scene ${scene.id}.`,...(facts.length?['Its settings now:',...facts]:[]),'',
    'Read it with scene_list first, then ask me what I want to be different.','Keep these limits:',
    '- Keep the EQ and the subwoofer trim cut-only: no gain above 0 dB.','- Keep the limiter and the speaker protection as they are.',
    ceiling?`- Respect the volume ceiling: max_volume_pct stays at ${ceiling} or lower.`:'- Respect the volume ceiling: do not raise the volume, and suggest a ceiling if one makes sense.',
    `- Respect the 4-hour play cap: duration_minutes is at most ${PLAY_CAP_MINUTES}.`,
    `Save the result as a new custom scene with its own id; do not overwrite ${scene.id}.`,'Ask me before you apply anything, and do not start playback.'].join('\n');
}
export const SCENES_PROMPT=['Help me set up listening scenes for these speakers. The dashboard cannot show any scene.','Check first whether scene_list works, and tell me what is missing if it does not. Do not change or play anything yet.',
  `Any scene must be cut-only, keep the limiter, have a sensible volume ceiling and respect the 4-hour play cap (${PLAY_CAP_MINUTES} min). Ask me before you save or apply anything.`].join('\n');
export const ROUTING_PROMPT=['Help me set up source routing rules: which listening scene and limits suit each source at which time of the week.','Ask me which sources I use and when it must be quiet, then propose rules with a scene, a volume limit and a play time.',
  `Rules may only cut the level, and the play time is at most ${PLAY_CAP_MINUTES} min (the 4-hour play cap).`,'If you have no tool that stores routing rules, give me the "garage-audio routing" commands to run myself.','Ask me before you save anything. Do not apply a scene, change the volume or start playback.'].join('\n');

// ---- panel ----
const LOCKED='Unlock with the access token to see the scenes and routing rules.';
const READ_ONLY='Read-only. Unlock with the access token to see, preview and apply scenes or to ask the agent.';
const UNAVAILABLE='This server does not offer listening scenes. Update the server to use them; everything else on this page works without them.';
const BUSY_CHAT='Chat cannot take a message now. The agent may still be working; open Chat to see.';
const INVARIANTS=['Cut-only EQ','Limiter preserved',`4-hour play cap (${PLAY_CAP_MINUTES} min)`,'Volume ceiling only lowers'];
const errorText=error=>[words(error?.message)||'The server did not answer.',...list(error?.requirements).filter(item=>typeof item==='string')].join(' ');
const facts=entries=>{const dl=node('dl','scenes-routing-facts');for(const [name,value] of entries){const item=node('div');item.append(node('dt','',name),node('dd','',value));dl.append(item);}return dl;};
const bullets=(items,className='scenes-routing-notes')=>{const ul=node('ul',className);ul.append(...items.map(item=>node('li','',item)));return ul;};
const pill=(text,type='')=>node('span',`sr-badge ${type}`.trim(),text);
export class ScenesRoutingPanel {
  // onHandoff(prompt) sends to Chat and returns false when Chat cannot take a message now.
  // onChanged() runs after a scene was applied or reverted; now() is the clock the simulator starts with.
  constructor(api,{host,onHandoff=()=>false,onUnauthorized=()=>{},onChanged=()=>{},now=()=>new Date()}){
    this.api=api;this.host=host;this.onHandoff=onHandoff;this.onUnauthorized=onUnauthorized;this.onChanged=onChanged;
    this.authenticated=false;this.canMutate=false;this.chat={ready:false,hint:''};this.sequence=0;this.epoch=0;this.pending=null;this.actions=[];this.cards=new Map();
    const heading=node('div','card-heading'),title=node('h2','','Listening scenes & source routing');title.id='scenes-routing-title';
    this.badge=node('span','pill scenes-routing-badge');this.badge.setAttribute('role','status');heading.append(title,this.badge);
    const safety=bullets(INVARIANTS,'scenes-routing-safety');safety.setAttribute('aria-label','Speaker-safety limits that always apply');
    this.access=node('p','hint scenes-routing-access');this.notice=node('p','scenes-routing-notice');this.notice.setAttribute('role','status');this.notice.tabIndex=-1;
    this.reload=button('Refresh scenes and rules',()=>this.refresh(),'text-button');this.reload.id='scenes-routing-refresh';

    this.scenes=node('section','scenes-routing-section');this.current=node('p','scenes-routing-current');this.revertHint=node('p','hint');
    this.revertButton=button('Revert to Previous',()=>this.revert());this.revertButton.id='scenes-routing-revert';
    this.kind=this.picker('Show','scenes-routing-kind',[['all','All scenes'],['builtin','Built-in scenes'],['custom','Custom scenes']],()=>this.render());
    const bar=node('div','scenes-routing-bar');bar.append(this.kind.label,this.revertButton);
    this.sceneNotes=node('div');this.sceneList=node('ul','scenes-routing-list');this.sceneList.setAttribute('aria-label','Listening scenes');
    this.scenes.append(node('h3','','Listening scenes'),this.current,bar,this.revertHint,this.sceneNotes,this.sceneList);

    this.routing=node('section','scenes-routing-section');this.routingNotes=node('div');this.ruleList=node('ol','scenes-routing-rules');this.ruleList.setAttribute('aria-label','Routing rules in the order in which they are tried');
    this.simulator=node('section','scenes-routing-simulator');const start=now(),choices=node('div','scenes-routing-choices');
    this.source=this.picker('Source','scenes-routing-source',SOURCES.map(source=>[source,SOURCE_LABELS[source]]),()=>this.simulate());
    this.day=this.picker('Day','scenes-routing-day',DAYS.map(day=>[day,DAY_LABELS[day]]),()=>this.simulate());this.day.select.value=DAYS[(start.getDay()+6)%7];
    const timeLabel=node('label','','Local time');this.time=node('input');this.time.type='time';this.time.id='scenes-routing-time';this.time.value=[start.getHours(),start.getMinutes()].map(part=>String(part).padStart(2,'0')).join(':');this.time.onchange=()=>this.simulate();timeLabel.append(this.time);
    choices.append(this.source.label,this.day.label,timeLabel);this.outcome=node('div','scenes-routing-outcome');this.outcome.setAttribute('role','status');
    this.simulator.append(node('h4','','Dry-run simulator'),node('p','hint','Calculated in this page from the rules above. It changes nothing and plays nothing.'),choices,this.outcome);
    this.routing.append(node('h3','','Source routing'),node('p','hint','Rules say which scene and limits suit a source at a time of the week. The first matching rule wins; the strictest limit of all matching rules applies. No rule is applied by itself.'),this.routingNotes,this.ruleList,this.simulator);

    this.chatHint=node('p','hint');host.setAttribute('aria-labelledby','scenes-routing-title');
    host.append(heading,node('p','hint','A scene changes the correction EQ and subwoofer trim, and can lower the volume. A change stops playback; nothing here starts it.'),safety,this.access,this.notice,this.scenes,this.routing,this.chatHint,this.reload);
    this.clear();
  }
  picker(text,id,options,onchange){
    const label=node('label','',text),select=node('select');select.id=id;select.append(...options.map(([value,name])=>{const option=node('option','',name);option.value=value;return option;}));
    select.value=options[0][0];select.onchange=onchange;label.append(select);return {label,select};
  }
  get operator(){return this.authenticated&&this.canMutate;}
  // Called on every status read, so it touches the page only when something changed.
  setAccess({authenticated,canMutate,chat={ready:false,hint:''}}){
    const operator=!!authenticated&&!!canMutate,changed=operator!==this.operator||!!authenticated!==this.authenticated;
    if(!changed&&chat.ready===this.chat.ready&&chat.hint===this.chat.hint)return;
    this.authenticated=!!authenticated;this.canMutate=!!canMutate;this.chat=chat;
    if(changed)this.clear();else this.updateControls();
  }
  // Also makes every answer that is still on its way arrive too late.
  clear(){this.sequence++;this.epoch++;this.pending=null;this.capabilities=null;this.data=null;this.rules=null;this.unavailable=false;this.unsupported=false;this.open=new Map();this.reload.setAttribute('aria-busy','false');this.say('');this.render();}
  say(message,error=false){this.notice.textContent=message;this.notice.className=error?'scenes-routing-notice error-text':'scenes-routing-notice';this.notice.setAttribute('role',error?'alert':'status');this.notice.hidden=!message;}
  get operations(){return record(this.capabilities?.operations)?this.capabilities.operations:null;}
  offers(name){return !this.operations||Object.hasOwn(this.operations,name);}
  // capabilities: the result of the operation of that name. Without it the last known list is used, or the panel just tries.
  async refresh(capabilities=null){
    if(!this.operator)return;
    if(!this.pending)this.say('');
    const problem=await this.load(capabilities);if(problem)this.say(problem,true);
  }
  // Rereads scenes and rules. Resolves with what went wrong, or ''.
  async load(capabilities=null){
    const sequence=++this.sequence;if(record(capabilities))this.capabilities=capabilities;
    const read=name=>name?this.api.operation(name,{}):null,scenesOffered=this.offers('scene_list');
    this.reload.setAttribute('aria-busy','true');
    const [scenes,rules,conflicts]=await Promise.allSettled([read(scenesOffered&&'scene_list'),read(routingOperation(this.operations,'rules')),read(routingOperation(this.operations,'conflicts'))]);
    if(sequence!==this.sequence)return '';
    this.reload.setAttribute('aria-busy','false');
    if([scenes,rules,conflicts].some(answer=>answer.reason?.status===401)){this.onUnauthorized();return '';}
    const problems=[],usable=record(scenes.value)&&Array.isArray(scenes.value.scenes),error=scenes.reason;
    this.unsupported=!scenesOffered||!usable&&!this.operations&&!this.data&&(error?.status===404||['invalid_arguments','unknown_operation','not_found'].includes(error?.code));
    if(usable){this.data=scenes.value;this.unavailable=false;}
    else if(this.unsupported){this.data=null;this.unavailable=true;}
    else{if(!this.data)this.unavailable=true;problems.push(`The scenes could not be read. ${error?errorText(error):'The answer was not understood.'}`);} // an earlier list stays on the page
    const found=routingPayload(rules.value,scenes.value?.routing,scenes.value?.source_routing,scenes.value,this.capabilities?.routing,this.capabilities?.source_routing);
    if(rules.reason)problems.push(`The routing rules could not be read. ${errorText(rules.reason)}`);
    if(found||!problems.length)this.rules=found&&{...normalizeRules(found.rules),evaluations:found.evaluations,conflicts:mergeConflicts(detectConflicts(found.rules),[...found.conflicts,...list(conflicts.value?.conflicts)])}; // after a failed read the earlier rules stay
    this.render();return problems.join(' ');
  }
  async preview(id){
    if(this.open.has(id)){this.open.delete(id);this.renderPreview(id);return;}
    const entry={loading:this.operator&&this.offers('scene_preview')};this.open.set(id,entry);this.renderPreview(id);
    if(!entry.loading)return;
    let result=null,error=null;try{result=await this.api.operation('scene_preview',{id});}catch(reason){error=reason;}
    if(this.open.get(id)!==entry)return; // closed, locked or changed meanwhile
    if(error?.status===401){this.onUnauthorized();return;}
    entry.loading=false;
    if(record(result)&&result.scene?.id===id)entry.result=result;
    else entry.note=`The server could not preview this scene. ${error?errorText(error):'The answer was not understood.'} These are the settings from the scene list.`;
    this.renderPreview(id);
  }
  apply(id){
    const scene=usableScenes(this.data?.scenes).find(item=>item.id===id);
    if(!scene||sceneBlocked(scene)||!this.offers('scene_apply'))return;
    return this.change({operation:'scene_apply',args:{id},id,working:`Applying “${sceneName(scene)}”…`,done:`“${sceneName(scene)}” is applied.`,failed:'The scene was not confirmed.'});
  }
  revert(){
    if(this.data?.revert_available!==true||!this.offers('scene_revert'))return;
    return this.change({operation:'scene_revert',args:{},id:null,working:'Going back to the previous sound…',done:'The previous sound settings are back.',failed:'The revert was not confirmed.'});
  }
  // One change at a time. Whatever the answer, the server is asked again: a lost answer may have been a success.
  async change({operation,args,id,working,done,failed}){
    if(!this.operator||this.pending)return;
    const epoch=this.epoch;this.pending={operation,id};this.say(working);this.updateControls();
    let result=null,error=null;try{result=await this.api.operation(operation,args);}catch(reason){error=reason||{};}
    if(epoch!==this.epoch)return; // locked meanwhile
    if(error?.status===401){this.pending=null;this.updateControls();this.onUnauthorized();return;}
    if(!error){this.open.clear();this.onChanged();}
    const problem=await this.load();if(epoch!==this.epoch)return;
    this.pending=null;this.updateControls();
    if(error)this.say(`${failed} ${errorText(error)}`,true);
    else{
      const lowered=result?.volume?.lowered_to;
      this.say([done,...(result?.changed===false?['The sound settings were already the same.']:[]),...(result?.playback_stopped===true?['Playback stopped; press Play in your music app to hear it.']:[]),
        ...(finite(lowered)?[`The volume was lowered to ${lowered}%.`]:[]),...list(result?.notes).filter(words).map(note=>`Note: ${note}.`),problem].filter(Boolean).join(' '),!!problem);
    }
    this.notice.focus?.(); // the pressed button may be gone
  }
  async handoff(prompt){
    if(!this.operator||!this.chat.ready||!prompt)return;
    if(await this.onHandoff(prompt)===false)this.say(BUSY_CHAT,true);
  }
  // One place decides what can be pressed. Nodes stay, so a status read never moves the focus.
  updateControls(){
    const idle=this.operator&&!this.pending,working=this.pending?.operation;
    this.access.textContent=this.operator?'':this.authenticated?READ_ONLY:LOCKED;this.access.hidden=this.operator;this.reload.hidden=!this.operator;this.reload.disabled=!idle;
    for(const el of [this.kind.select,this.source.select,this.day.select,this.time])el.disabled=!this.operator;
    this.revertButton.disabled=!idle||this.data?.revert_available!==true||!this.offers('scene_revert');
    this.revertButton.textContent=working==='scene_revert'?'Reverting…':'Revert to Previous';this.revertButton.setAttribute('aria-busy',String(working==='scene_revert'));
    for(const [id,{item,apply,blocked}] of this.cards){
      const busy=working==='scene_apply'&&this.pending.id===id;
      apply.disabled=!idle||blocked||!this.offers('scene_apply');apply.textContent=busy?'Applying…':'Apply Scene';apply.setAttribute('aria-busy',String(busy));item.setAttribute('aria-busy',String(busy));
    }
    for(const {el,chat} of this.actions)el.disabled=!this.operator||!!chat&&!this.chat.ready;
    this.chatHint.textContent=!this.operator?'Unlock with the access token to ask the agent.':this.chat.ready?'Asking the agent sends a message in Chat. The speaker-safety limits always apply.':this.chat.hint||'The agent is not available.';
  }
  askButton(text,prompt,label){const el=button(text,()=>this.handoff(prompt));if(label)el.setAttribute('aria-label',label);this.actions.push({el,chat:true});return el;}
  render(){
    this.actions=[];this.cards.clear();this.renderScenes();this.renderRouting();this.updateControls();
  }
  renderScenes(){
    const data=this.data,scenes=usableScenes(data?.scenes),active=record(data?.active)?data.active:null,view=data?activeView(active,scenes):null;
    this.badge.textContent=view?view.label:this.unavailable?'Not available':this.operator?'Reading…':'Locked';this.badge.className=`pill scenes-routing-badge ${view?view.state:'unknown'}`;
    this.current.textContent=view?view.detail:'';this.current.hidden=!view;this.sceneNotes.replaceChildren();this.sceneList.replaceChildren();
    for(const el of [this.kind.label,this.revertButton,this.revertHint,this.sceneList])el.hidden=!data;
    if(!data){
      if(this.unavailable&&this.operator)this.sceneNotes.append(node('p','hint',this.unsupported?UNAVAILABLE:'The scenes are not available now. Try again, or ask the agent what is missing.'),this.askButton('Ask agent to set up scenes',SCENES_PROMPT));
      return;
    }
    const previous=data.revert?.previous_scene,before=scenes.find(scene=>scene.id===previous);
    this.revertHint.textContent=data.revert_available!==true?'There is nothing to go back to. Applying a scene keeps one previous state.':`Goes back to ${before?`“${sceneName(before)}”`:previous?'the previous scene':'the sound before the last scene'}. Later changes to the sound settings are undone too.`;
    if(data.custom_scenes_error)this.sceneNotes.append(node('p','scenes-routing-warning',`Your custom scenes could not be read. ${errorText(data.custom_scenes_error)}`));
    const dropped=data.scenes.length-scenes.length;if(dropped)this.sceneNotes.append(node('p','scenes-routing-warning',`${dropped} ${dropped===1?'entry was':'entries were'} not understood and left out.`));
    const shown=filterScenes(sortScenes(scenes,active?.id),this.kind.select.value);
    if(!shown.length)this.sceneNotes.append(node('p','hint',this.kind.select.value==='custom'?'No custom scene yet. Ask the agent to customize a built-in one.':'No scene to show.'));
    if(!scenes.length)this.sceneNotes.append(this.askButton('Ask agent to set up scenes',SCENES_PROMPT));
    for(const scene of shown)this.sceneList.append(this.sceneCard(scene,active));
  }
  sceneCard(scene,active){
    const name=sceneName(scene),blocked=sceneBlocked(scene),item=node('li',`scenes-routing-scene${active?.id===scene.id?' active':''}`),badges=node('div','scenes-routing-badges'),row=node('div','scenes-routing-actions'),drawer=node('div','scenes-routing-preview');
    badges.append(...sceneBadges(scene,active).map(({type,text})=>pill(text,type)));item.append(node('strong','',name),badges);
    if(words(scene.description))item.append(node('p','scenes-routing-description',words(scene.description)));
    if(blocked)item.append(node('p','scenes-routing-warning',`Safety warning: ${sceneSafety(scene).filter(check=>check.state==='warn').map(check=>check.text).join(' ')} Apply is off.`));
    const toggle=button('Preview',()=>this.preview(scene.id)),apply=button('Apply Scene',()=>this.apply(scene.id),'primary');drawer.id=`sr-preview-${scene.id}`;
    toggle.setAttribute('aria-controls',drawer.id);toggle.setAttribute('aria-label',`Preview: ${name}`);apply.setAttribute('aria-label',`Apply Scene: ${name}`);this.actions.push({el:toggle});
    row.append(apply,toggle,this.askButton('Ask Agent to Customize',customizePrompt(scene),`Ask Agent to Customize: ${name}`));item.append(row,drawer);
    this.cards.set(scene.id,{item,apply,blocked,toggle,drawer,scene});this.renderPreview(scene.id);return item;
  }
  renderPreview(id){
    const card=this.cards.get(id);if(!card)return;
    const {toggle,drawer}=card,entry=this.open.get(id);toggle.setAttribute('aria-expanded',String(!!entry));toggle.textContent=entry?'Close preview':'Preview';
    drawer.hidden=!entry;drawer.setAttribute('aria-busy',String(!!entry?.loading));drawer.replaceChildren();if(!entry)return;
    const result=entry.result,scene=result?.scene||card.scene,channels=sceneFilters(scene);
    if(entry.loading)drawer.append(node('p','hint','Asking the server what would change…'));
    if(entry.note)drawer.append(node('p','hint',entry.note));
    for(const [channel,label] of Object.entries(CHANNELS)){
      drawer.append(node('h4','',`${label} EQ`));const filters=channels?.[channel];
      if(!filters?.length){drawer.append(node('p','hint',filters?'No filter; the correction EQ is flat.':'Not reported.'));continue;}
      const ul=node('ul','scenes-routing-filters');ul.append(...filters.map(filter=>node('li',filter.boost?'sr-boost':'',filterText(filter))));drawer.append(ul);
    }
    const trim=scene.sub_trim_db,volume=record(result?.volume)?result.volume:null;
    drawer.append(facts([['Subwoofer trim',finite(trim)&&trim!==0?`${trim<0?'At most ':''}${signed(trim)}`:'Your own'],['Volume ceiling',finite(scene.max_volume_pct)?`${scene.max_volume_pct}%${finite(volume?.current)?` · now ${volume.current}%`:''}`:'None'],['Duration',finite(scene.duration_minutes)?`${scene.duration_minutes} min`:'No limit of its own']]));
    const checks=node('ul','scenes-routing-checks');checks.setAttribute('aria-label','Speaker-safety checks');
    for(const {state,text} of sceneSafety(scene)){const li=node('li',state);li.append(pill({ok:'OK',warn:'Warning',unknown:'Unknown'}[state]||'Info',state),node('span','',text));checks.append(li);}
    drawer.append(node('h4','','Speaker safety'),checks);
    if(!result)return;
    const problems=list(result.safety?.problems).filter(words),refused=result.can_apply===false;
    if(refused||result.safety?.passed===false)drawer.append(node('p','scenes-routing-warning',`The server would refuse this scene now. ${result.blocked_by?errorText(result.blocked_by):problems.join(' ')}`.trim()));
    else drawer.append(node('p','hint',result.would_change===false?'The sound settings are already the same.':`Applying it changes the sound settings${result.would_stop_playback===true?' and stops playback':''}. It does not start playback.`));
    const notes=list(result.notes).filter(words);if(notes.length)drawer.append(bullets(notes));
  }
  renderRouting(){
    const routing=this.rules,rules=routing?.rules||[];this.routingNotes.replaceChildren();this.ruleList.replaceChildren();this.ruleList.hidden=!rules.length;this.simulator.hidden=!rules.length;this.routing.hidden=!this.operator||!this.data&&!this.unavailable&&!routing;
    if(this.routing.hidden)return;
    if(!rules.length)this.routingNotes.append(node('p','hint',routing?'No usable routing rule is configured yet.':'Routing rules are not available from this server. They are kept by the “garage-audio routing” command, and this page cannot read them.'),this.askButton('Ask agent to set up routing',ROUTING_PROMPT));
    if(!routing)return;
    if(routing.rejected.length)this.routingNotes.append(node('p','scenes-routing-warning','These rules are not valid and are not used here:'),bullets(routing.rejected.map(({id,reason})=>`${id}: ${reason}`)));
    if(routing.conflicts.length)this.routingNotes.append(this.conflictList(routing.conflicts));
    if(routing.evaluations.length)this.routingNotes.append(node('p','hint','The server reports:'),bullets(routing.evaluations));
    for(const rule of rules)this.ruleList.append(this.ruleItem(rule,routing.conflicts));
    this.simulate();
  }
  conflictList(conflicts){
    const ul=node('ul','scenes-routing-conflicts');
    for(const {kind,severity,rule_ids,summary,recommendation} of conflicts){const li=node('li',severity);li.append(pill(conflictLabel(kind),severity==='info'?'info':'warn'),node('span','',`${summary||rule_ids.join(', ')}.${recommendation?` ${recommendation}.`:''}`));ul.append(li);}
    return ul;
  }
  // The scene of a rule by name. Only a complete list can say that a scene does not exist.
  sceneText(id){
    if(!id)return 'No scene';
    const scene=usableScenes(this.data?.scenes).find(item=>item.id===id);
    return scene?sceneName(scene):`${id}${this.data&&!this.data.custom_scenes_error?' · no such scene yet':''}`;
  }
  ruleItem(rule,conflicts){
    const item=node('li',`scenes-routing-rule${rule.enabled?'':' disabled'}`),head=node('div','scenes-routing-badges'),{actions}=rule;
    head.append(pill(`Priority ${rule.priority}`),pill(SOURCE_LABELS[rule.source],'source'),...windowTags(rule.window).map((text,i)=>pill(text,i===2?'overnight':'window')),pill(rule.enabled?'Enabled':'Disabled',rule.enabled?'ok':''));
    for(const {kind,severity} of conflicts.filter(conflict=>conflict.rule_ids.includes(rule.id)))head.append(pill(conflictLabel(kind),severity==='info'?'info':'warn'));
    item.append(node('strong','',rule.name),head,this.actionFacts(actions));
    if(words(actions.notes))item.append(node('p','scenes-routing-description',actions.notes));
    return item;
  }
  actionFacts(actions){return facts([['Scene',this.sceneText(actions.scene_id)],...Object.entries(FIELD_LABELS).map(([field,label])=>[label,field==='max_play_minutes'&&!given(actions[field])?`${PLAY_CAP_MINUTES} min (play cap)`:fieldText(field,actions[field])])]);}
  // Read-only: calculated from the rules on the page, without asking the server.
  simulate(){
    this.outcome.replaceChildren();if(!this.operator||!this.rules?.rules.length)return;
    const result=evaluateRules(this.rules.rules,this.source.select.value,this.time.value,this.day.select.value);
    if(!result){this.outcome.append(node('p','hint','Choose a source, a day and a time.'));return;}
    const {winning_rule:winner,matched_rules:matched,effective_actions:actions,safety_clamps:clamps}=result;
    if(!winner){this.outcome.append(node('p','scenes-routing-winner','No enabled rule matches. The sound and the volume stay as they are.'));return;}
    this.outcome.append(node('p','scenes-routing-winner',`“${winner.name}” wins with priority ${winner.priority}.`),this.actionFacts(actions));
    const ceiling=usableScenes(this.data?.scenes).find(scene=>scene.id===actions.scene_id)?.max_volume_pct;
    if(finite(ceiling)&&ceiling<(actions.max_volume_pct??101))this.outcome.append(node('p','hint',`The scene has a lower volume ceiling of its own: ${ceiling}%.`));
    if(clamps.length)this.outcome.append(node('h4','','Tightened by safety limits'),bullets(clamps.map(({field,from,to,rule_ids})=>`${FIELD_LABELS[field]}: ${fieldText(field,to)} instead of ${fieldText(field,from)}, because of ${rule_ids.join(', ')}`),'scenes-routing-notes scenes-routing-clamps'));
    const order=node('ol','scenes-routing-notes scenes-routing-matched');order.append(...matched.map(rule=>node('li','',`${rule.name} (${rule.id}, priority ${rule.priority})`)));this.outcome.append(node('h4','',`Matching rules: ${matched.length}`),order);
    const ids=matched.map(rule=>rule.id),conflicts=this.rules.conflicts.filter(conflict=>conflict.rule_ids.every(id=>ids.includes(id)));
    if(conflicts.length)this.outcome.append(node('h4','','Conflicts between these rules'),this.conflictList(conflicts));
  }
}
