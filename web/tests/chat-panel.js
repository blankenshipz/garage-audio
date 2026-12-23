import {ChatPanel} from '../chat.js';
export const READY={inference_enabled:true,state:'ready',provider:'anthropic',model:'claude-opus-5-6'};
// Shared by the chat tests. Just enough DOM for the panel: the elements it looks up by id, and append/replaceChildren.
export class Node{
  constructor(tag){Object.assign(this,{tag,children:[],textContent:'',value:'',className:'',hidden:false,disabled:false,attributes:{},siblings:[]});}
  setAttribute(name,value){this.attributes[name]=value;}
  append(...nodes){this.children.push(...nodes);}
  add(node){this.children.push(node);}
  before(node){this.siblings.push(node);}
  replaceChildren(...nodes){this.children=nodes;}
  all(){return [this,...[...this.siblings,...this.children].flatMap(node=>node.all())];}
  withClass(name){return this.all().filter(node=>node.className.split(' ').includes(name));}
  text(){return this.all().map(node=>node.textContent).filter(Boolean).join(' | ');}
  find(id){for(const node of [...this.siblings,...this.children]){const hit=node.id===id?node:node.find(id);if(hit)return hit;}return null;}
}
globalThis.Option=class extends Node{constructor(text,value){super('option');this.textContent=text;this.value=value;}};
globalThis.document={createElement:tag=>new Node(tag)};
export function panelFixture(api,status=READY,options={}){
  const host=new Node('section');
  Object.defineProperty(host,'innerHTML',{set(html){for(const [,tag,id] of html.matchAll(/<(\w+)[^>]*? id="([^"]+)"/g)){const node=new Node(tag);node.id=id;host.children.push(node);}}});
  host.querySelector=selector=>host.find(selector.slice(1));
  const calls=[],stored=new Map(),panel=new ChatPanel({operation:async(name,args)=>{calls.push([name,args]);return api.operation?.(name,args)??({'agent.status':status,'agent.session.list':[],'agent.session.create':{id:'a',version:1,name:'n',updated_at:1,state:'idle',items:[]}})[name];},chat:api.chat},
    {host,storage:{getItem:key=>stored.get(key)??null,setItem:(key,value)=>stored.set(key,value),removeItem:key=>stored.delete(key)},...options});
  const log=()=>{const messages=panel.el('chat-messages');return messages.children.flatMap(n=>n.id==='chat-live'?n.children:[n]).flatMap(n=>n.className==='chat-timeline'?n.withClass('chat-tool-label'):[n]).map(n=>n.tag==='article'?`${n.children[0].textContent}: ${n.children[1].textContent}`:n.textContent);};
  return {panel,calls,stored,log,text:id=>panel.el(id).textContent};
}
export const settle=()=>new Promise(resolve=>setTimeout(resolve,0));
