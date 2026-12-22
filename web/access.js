// Session capability view. The server enforces it; this only decides what is worth showing.
// Fails closed: a session without an explicit can_mutate:true is view-only.
export function sessionAccess(session){
  return {level:!session?'locked':session.can_mutate===true?'operator':'viewer',
    canMutate:session?.can_mutate===true,accessMode:typeof session?.access_mode==='string'?session.access_mode:null};
}
// Marks controls a viewer session cannot use. style.css hides them while body[data-access="viewer"].
export function operatorOnly(...nodes){for(const node of nodes)node?.setAttribute?.('data-operator','');return nodes[0];}
export const VIEWER_NOTE='Unlock with the access token to change settings.';
// Chat is offered when the server has an agent, also before a provider key is set: the page then
// says what to configure.
export function chatAvailable(status){return typeof status?.agent?.inference_enabled==='boolean';}
export function deploymentMode(status){return ['docker','legacy-native'].includes(status?.deployment_mode)?status.deployment_mode:null;}
export function loginErrorText(error){
  if(error?.code==='login_throttled'){
    const wait=Number.isFinite(error.retryAfter)&&error.retryAfter>0?`Wait ${error.retryAfter} second${error.retryAfter===1?'':'s'}`:'Wait a minute';
    return `Too many failed attempts. ${wait}, then try again. This token was not checked.`;
  }
  if(error?.status===401)return 'That access token was not accepted. Check it and try again.';
  return [error?.message||'Sign-in failed.',...(error?.requirements||[])].join('\n');
}
