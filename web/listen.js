// Pure view model of audio.status and audio.config.get for the Listen page.
// Only reported values are shown. Wiring is configuration, not proof of what is plugged in.
const SETUP={href:'#setup',label:'Open Setup'},DIAGNOSTICS={href:'#diagnostics',label:'Open diagnostics'},TUNING={href:'#tuning',label:'Open Tune'};
const PLAY='Press Play in Spotify and choose Garage Speakers.';
const RESTART='If it repeats, restart the audio service.';
// Worker halt/release reasons (garage_audio/audio_container.py, audio_config.py, audio_measure.py).
// web/tests/listen.test.js reads those files and fails when a reason has no hint here.
export const REASON_HINTS={
  startup_no_authority:'Paused? '+PLAY,
  snapshot_not_authority:'Music that was already playing does not start by itself. In Spotify, press Pause and then Play with Garage Speakers selected.',
  public_silence_only:'Output was stopped. To listen again, press Pause and then Play in Spotify.',
  receiver_paused:'Paused? '+PLAY,
  receiver_stopped_or_unknown:'Spotify stopped or has nothing queued. Pick something to play in Spotify on Garage Speakers.',
  receiver_or_auth_lost:'The Spotify connection dropped. Choose Garage Speakers in Spotify again, then press Play.',
  stale_event:'The receiver reconnected and its last update was too old to use. Press Pause and then Play in Spotify.',
  invalid_observer_message:'The receiver sent an update that was refused. Press Pause and then Play in Spotify.',
  watchdog_or_deadline:'Playback reached its time limit, stayed paused too long or lost the receiver. Press Play in Spotify to start again.',
  capture_connect_failed:'The music stream could not be reached. Press Play in Spotify again. '+RESTART,
  output_start_failed:'Audio output could not start. Press Play in Spotify again. '+RESTART,
  child_start_failed:'Audio output could not start. Press Play in Spotify again. '+RESTART,
  child_launch_observation_expired:'Audio output took too long to start. Press Play in Spotify again.',
  owned_child_exited:'Audio processing stopped unexpectedly. Press Play in Spotify again. '+RESTART,
  tuning_policy_invalid:'Play is refused because the tuning policy file on the audio host is unusable. Ask the host administrator to fix it.',
  device_identity_or_dsp_guard_lost:'The audio interface check failed. Make sure the interface is connected and powered, then press Play in Spotify.',
  device_monitor_lost:'The audio interface stopped being monitored. Make sure it is connected and powered, then press Play in Spotify.',
  network_authority_lost:'The audio network was interrupted. Wait a few seconds, then press Play in Spotify.',
  configuration_apply:'The audio configuration changed, which stops playback. Press Play in Spotify again.',
  configuration_reverted:'The audio configuration was reverted, which stops playback. Press Play in Spotify again.',
  configuration_trial_expired:'The configuration trial ended and was reverted. Press Play in Spotify again.',
  measurement_complete:'The measurement finished. Press Play in Spotify to listen again.',
  measurement_aborted:'The measurement was stopped. Press Play in Spotify to listen again.',
  measurement_deadline:'The measurement reached its time limit. Press Play in Spotify to listen again.',
  measurement_child_exited:'The measurement ended early. Press Play in Spotify to listen again.',
  measurement_start_failed:'The measurement could not start. Press Play in Spotify to listen again.',
  measurement_state_lost:'The measurement was ended because its state was lost. Press Play in Spotify to listen again.',
  measurement_preempted_by_play:'Play ended the measurement. If music does not start, press Pause and then Play in Spotify.',
  scalar_reader_loss_or_qualification_expired:'The timed qualification run ended. Restart the audio service to listen again.',
  scalar_start_failed_or_terminal:'The qualification run could not start. Restart the audio service to listen again.',
  scalar_launch_revoked:'The qualification run was cancelled. Restart the audio service to listen again.',
  worker_exit:'The audio service is shutting down. Wait for it to restart, then press Play in Spotify.',
  worker_closed:'The audio service is shutting down. Wait for it to restart, then press Play in Spotify.'};
const REASON_LINKS={tuning_policy_invalid:TUNING,capture_connect_failed:DIAGNOSTICS,output_start_failed:DIAGNOSTICS,child_start_failed:DIAGNOSTICS,owned_child_exited:DIAGNOSTICS};
const reasonHint=reason=>Object.hasOwn(REASON_HINTS,reason??'')?REASON_HINTS[reason]:null;
export function isStandby(status){return status?.device_mode==='standby';}
// One sentence or two with an action. `sound` marks hints that ask for a Play, where the loudness note belongs.
export function soundHint(status){
  const hint=(text,sound=false,link=null)=>({text,sound,link});
  if(!status)return hint('The audio service is not answering. Check that it is running on the audio host.',false,DIAGNOSTICS);
  if(isStandby(status))return hint('This server is in discovery-only standby, so the speakers stay silent. Start the audio service in its listening configuration to play music.');
  switch(status.readiness){
    case 'standby':return hint(reasonHint(status.reason)||'The audio service is on standby. Restart it to listen again.',false,DIAGNOSTICS);
    case 'network_unavailable':return hint('The audio network is not ready. Wait a few seconds; if this stays, restart the audio service on the host.',false,DIAGNOSTICS);
    case 'observation_unavailable':return hint(status.reason==='stale_event'||status.reason==='invalid_observer_message'?reasonHint(status.reason):'The Spotify receiver is not reporting. Wait a few seconds; if this stays, check the Music Assistant connection in Setup.',false,SETUP);
    case 'receiver_unavailable':return hint('Garage Speakers is not the active Spotify device. Open Spotify, choose Garage Speakers, then press Play.',true,SETUP);
    case 'awaiting_source':return hint('Play received; waiting for the music stream. If nothing starts, press Pause and then Play in Spotify.',true);
    case 'playing':return status.receiver_volume===0?hint('Playing, but the Spotify volume is 0%. Raise it slowly in Spotify.'):hint('Playing. No sound? Check that your amplifier is on, then raise its volume slowly.');
    case 'paused':return hint('Paused? '+PLAY,true);
    case 'measuring':return hint('A measurement signal is playing, so keep the amplifier low. Press Stop to end it, or Play in Spotify to take over.');
    case 'waiting_for_play':{const blocked=status.reason==='tuning_policy_invalid';return hint(reasonHint(status.reason)||'Paused? '+PLAY,!blocked,REASON_LINKS[status.reason]||null);}
    default:return hint('Playback readiness is not reported. '+PLAY,true,DIAGNOSTICS);
  }
}
const STATES={standby:'Discovery-only standby',network_unavailable:'Audio network not ready',observation_unavailable:'Receiver not reporting',receiver_unavailable:'Spotify not connected here',awaiting_source:'Starting',waiting_for_play:'Ready · waiting for Play',playing:'Playing',paused:'Paused',measuring:'Measurement running'};
export function stateLabel(status){return !status?'Audio service not answering':isStandby(status)?STATES.standby:Object.hasOwn(STATES,status.readiness??'')?STATES[status.readiness]:'State not reported';}
export function sourceLabel(status){
  if(!status)return 'Not reported';
  if(isStandby(status))return 'None · discovery only';
  if(status.readiness==='measuring')return 'Measurement signal';
  if(status.receiver_available===true)return 'Spotify Connect · Garage Speakers';
  if(status.observer_available===true)return 'Spotify Connect · not the active device';
  return 'Spotify Connect receiver not reporting';
}
const finite=value=>typeof value==='number'&&Number.isFinite(value);
const same=(a,b)=>Array.isArray(a)&&Array.isArray(b)&&a.length===b.length&&a.every((value,i)=>value===b[i]);
const db=value=>`${value<0?'−':''}${Math.abs(value)} dB`;
// Loaded configuration while running, else the one accepted for the next Play. Ignored when its
// outputs disagree with the live status, so a stale read never labels the wrong sockets.
function currentConfiguration(status,state){
  if(!state||state.configuration_readback_available===false)return null;
  const configuration=state.loaded||state.configuration;if(!configuration)return null;
  const outputs=[configuration.left,configuration.right,...(configuration.sub===null||configuration.sub===undefined?[]:[configuration.sub])];
  return status.outputs&&!same(outputs,status.outputs)?null:{...configuration,outputs};
}
export function topology(status,state=null){
  if(!status)return {layout:'unknown',title:'Speaker layout not reported',rows:[]};
  if(isStandby(status))return {layout:'standby',title:'Discovery-only standby · no speaker output is open',rows:[]};
  const configuration=currentConfiguration(status,state),outputs=status.outputs||configuration?.outputs||[];
  const layout=configuration?.layout||(outputs.length===3?'powered-sub-2.1':outputs.length===2?'stereo':'unknown');
  const rows=[['Device',status.device_mode==='file'?'Virtual file output · no speakers connected':status.device_mode==='hardware'?'Audio interface':'Not reported']];
  if(outputs.length>=2)rows.push(['Left speaker',`Output ${outputs[0]}`],['Right speaker',`Output ${outputs[1]}`]);
  if(layout==='powered-sub-2.1'){
    if(outputs.length===3)rows.push(['Subwoofer',`Output ${outputs[2]}`]);
    const split=configuration?.crossover;
    rows.push(['Crossover',split?`Speakers above ${split.mains_highpass_hz} Hz · subwoofer below ${split.sub_lowpass_hz} Hz`:finite(configuration?.crossover_hz)?`${configuration.crossover_hz} Hz`:'Not reported']);
  }
  const headroom=finite(status.headroom_db)?status.headroom_db:configuration?.headroom_db;
  if(finite(headroom))rows.push(['Headroom',db(headroom)]);
  return {layout,title:layout==='stereo'?'Stereo (2.0) · full range':layout==='powered-sub-2.1'?'Stereo + powered subwoofer (2.1)':'Speaker layout not reported',rows};
}
export function wiringSummary(status,state=null){
  const view=topology(status,state),outputs=view.rows.filter(([,value])=>/^Output \d+$/.test(value)).map(([label,value])=>`${label.toLowerCase()} on ${value.toLowerCase()}`);
  return [view.title,outputs.join(', ')].filter(Boolean).join(' · ');
}
export function formatDuration(seconds){
  const total=Math.max(0,Math.floor(seconds)),pad=value=>String(value).padStart(2,'0');
  const hours=Math.floor(total/3600),minutes=Math.floor(total/60)%60;
  return hours?`${hours}:${pad(minutes)}:${pad(total%60)}`:`${minutes}:${pad(total%60)}`;
}
export function playbackFacts(status){
  const rows=[];
  if(!status||isStandby(status))return rows;
  if(Number.isInteger(status.receiver_volume))rows.push(['Spotify volume',`${status.receiver_volume}%`]);
  // The worker reports 0 when no cap is running, so 0 is not a countdown.
  if(['playing','paused'].includes(status.state)&&finite(status.deadline_remaining)&&status.deadline_remaining>0)
    rows.push(['Stops automatically in',`${formatDuration(status.deadline_remaining)} · press Play again to continue after that`]);
  return rows;
}
