// Synthetic audio.status / audio.config.get readbacks in the exact shape the worker reports.
const base={state:'off',reason:'startup_no_authority',generation:'a'.repeat(32),device_open:false,owned_children:[],segment:0,receiver_volume:40,headroom_db:-6,
  unused_outputs_zero:true,watchdog_seconds:3,deadline_remaining:0,authority_persisted:false,physical_verified:false,observer_available:true,receiver_available:true,standby:false,qualification_terminal:false};
const configuration=(kind,value,extra={})=>({configuration_readback_available:true,revision:2,configuration:value,desired:value,accepted_for_next_play:value,previous:null,loaded:null,load_verification:'not_running',proposal_id:null,
  binding:{kind,wiring:'unverified'},approval_requirement:kind==='hardware'?'root-held-record':'unavailable',tuning_policy_status:kind==='hardware'?'absent':'not_applicable',hardware_apply_available:false,measurement_available:false,
  protection:{limiter_db:-1,soft_clip:false,mains_highpass_hz:null,sub_highpass_hz:20},trial:null,pending:[],...extra});
export const STEREO={status:{...base,device_mode:'hardware',readiness:'waiting_for_play',outputs:[3,4]},
  config:configuration('hardware',{layout:'stereo',left:3,right:4,sub:null,crossover_hz:80,headroom_db:-6})};
export const SUB21={status:{...base,device_mode:'hardware',state:'playing',reason:'fresh_trusted_receiver_delta',readiness:'playing',device_open:true,outputs:[3,4,5],headroom_db:-9,deadline_remaining:11042.6},
  config:configuration('hardware',{layout:'powered-sub-2.1',left:3,right:4,sub:5,crossover_hz:80,headroom_db:-9,crossover:{mains_highpass_hz:90,sub_lowpass_hz:70}})};
export const STANDBY={status:{...base,device_mode:'standby',readiness:'standby',outputs:[3,4],standby:true,qualification_terminal:true,observer_available:false,receiver_available:false,receiver_volume:null},
  config:configuration('standby',{layout:'stereo',left:3,right:4,sub:null,crossover_hz:80,headroom_db:-6})};
