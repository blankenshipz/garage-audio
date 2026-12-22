// Minimal DOM for chart and report tests: just what those modules use.
export class El {
  constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.textContent='';this.hidden=false;this.value='';}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=[...nodes];}
  setAttribute(name,value){this.attributes[name]=value;}
  all(){return [this,...this.children.flatMap(child=>child.all())];}
  find(tag){return this.all().filter(el=>el.tag===tag);}
  withClass(name){return this.all().filter(el=>`${el.className||''} ${el.attributes.class||''}`.split(' ').includes(name));}
  text(){return this.all().map(el=>el.textContent).filter(Boolean).join('\n');}
}
globalThis.document={createElement:tag=>new El(tag),createElementNS:(_,tag)=>new El(tag)};
