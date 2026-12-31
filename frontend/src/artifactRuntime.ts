import { t } from "./i18n";

/** The two halves of an interactive (tsx) artifact. The artifact's own code never runs
 * in a document: it runs in a dedicated Worker (WORKER_SHIM + Preact + the app), where
 * `location` is a read-only WorkerLocation, there is no DOM to navigate with and the
 * frame's CSP (no network) applies. Preact renders into a tiny DOM shim that turns every
 * change into an op; HOST, our own script in the sandboxed frame, applies those ops to the
 * real DOM through an allowlist (known HTML and SVG elements in their own namespace, anything
 * else a <span>; no on* or URL attributes, no innerHTML) and sends user events back. Ops are
 * data: HOST is the only code that touches the page. The app's code shares the worker
 * realm with the shim and can post anything the shim can, so HOST treats every worker
 * message as untrusted and validates it (no nonce: a shared realm cannot keep one). */

/** Worker side: a DOM shim for Preact (exactly what it uses), event dispatch, and the
 * `argos` API, all in one closure (postMessage and queueMicrotask captured before any app
 * code runs, so an app that replaces them does not break the shim). Starts the app
 * registered by `__argosMount` when HOST sends `init`. */
export const WORKER_SHIM = `(function(){
var __post=self.postMessage.bind(self),__q=self.queueMicrotask.bind(self),__started=false;
var __ops=[],__queued=false,__nodes=new Map(),__next=2,__heard={},__L=[],__run=null;
var __HTML="http://www.w3.org/1999/xhtml";
function __emit(o){__ops.push(o);if(!__queued){__queued=true;__q(function(){__queued=false;var o=__ops;__ops=[];__post({type:"ops",ops:o})})}}
function SNode(type,id){this.__id=id||__next++;__nodes.set(this.__id,this);this.nodeType=type;this.parentNode=null;this.childNodes=[]}
var NP=SNode.prototype;
NP.insertBefore=function(c,ref){if(c.parentNode)c.parentNode.removeChild(c);var k=this.childNodes,i=ref?k.indexOf(ref):-1;if(i<0)k.push(c);else k.splice(i,0,c);c.parentNode=this;__emit(["i",this.__id,c.__id,i<0?0:ref.__id]);return c};
NP.appendChild=function(c){return this.insertBefore(c,null)};
NP.removeChild=function(c){var k=this.childNodes,i=k.indexOf(c);if(i>=0){k.splice(i,1);c.parentNode=null;__emit(["r",c.__id])}return c};
NP.remove=function(){if(this.parentNode)this.parentNode.removeChild(this)};
NP.contains=function(n){while(n){if(n===this)return true;n=n.parentNode}return false};
NP.addEventListener=function(t,f,c){var l=this.__l||(this.__l={});(l[t]||(l[t]=[])).push({f:f,c:!!c});if(!__heard[t]){__heard[t]=1;__emit(["l",t])}};
NP.removeEventListener=function(t,f,c){var a=this.__l&&this.__l[t];if(a)this.__l[t]=a.filter(function(x){return x.f!==f||x.c!==!!c})};
function __sib(n,d){var p=n.parentNode;if(!p)return null;var k=p.childNodes;return k[k.indexOf(n)+d]||null}
Object.defineProperties(NP,{firstChild:{get:function(){return this.childNodes[0]||null}},lastChild:{get:function(){return this.childNodes[this.childNodes.length-1]||null}},nextSibling:{get:function(){return __sib(this,1)}},previousSibling:{get:function(){return __sib(this,-1)}},textContent:{get:function(){return this.nodeType===3?this.__d:this.childNodes.map(function(c){return c.textContent}).join("")},set:function(v){if(this.nodeType===3){this.data=v;return}while(this.childNodes.length)this.removeChild(this.childNodes[0]);if(v!=null&&v!=="")this.appendChild(new SText(v))}}});
function SText(d){SNode.call(this,3);this.__d=String(d);__emit(["t",this.__id,this.__d])}
SText.prototype=Object.create(NP);
Object.defineProperty(SText.prototype,"data",{get:function(){return this.__d},set:function(v){this.__d=String(v);__emit(["d",this.__id,this.__d])}});
function __style(el){var s={};return new Proxy(s,{get:function(t,k){if(k==="setProperty")return function(n,v){t[n]=v;__emit(["s",el.__id,String(n),v==null?"":String(v)])};if(k==="removeProperty")return function(n){delete t[n];__emit(["s",el.__id,String(n),""])};return t[k]===undefined?"":t[k]},set:function(t,k,v){t[k]=v;__emit(["s",el.__id,k==="cssText"?"":String(k),v==null?"":String(v)]);return true}})}
function SEl(ns,tag,id){SNode.call(this,1,id);this.namespaceURI=ns||__HTML;this.localName=String(tag);this.attributes={};this.__v="";this.__c=false;this.__s=false;this.style=__style(this);if(!id)__emit(["c",this.__id,this.namespaceURI,this.localName])}
SEl.prototype=Object.create(NP);
var EP=SEl.prototype;
function __attr(n){n=String(n);return n==="className"?"class":n==="htmlFor"?"for":n}
EP.setAttribute=function(n,v){n=__attr(n);v=String(v);this.attributes[n]=v;__emit(["a",this.__id,n,v])};
EP.removeAttribute=function(n){n=__attr(n);delete this.attributes[n];__emit(["a",this.__id,n,null])};
EP.getAttribute=function(n){n=__attr(n);return n in this.attributes?this.attributes[n]:null};
EP.hasAttribute=function(n){return __attr(n) in this.attributes};
function __prop(name,key,cast){Object.defineProperty(EP,name,{get:function(){return this[key]},set:function(v){this[key]=cast(v);__emit(["p",this.__id,name,this[key]])}})}
__prop("value","__v",function(v){return v==null?"":String(v)});__prop("checked","__c",Boolean);__prop("selected","__s",Boolean);
Object.defineProperty(EP,"innerHTML",{get:function(){return""},set:function(){}});
Object.defineProperty(EP,"nodeName",{get:function(){return this.localName.toUpperCase()}});
Object.defineProperty(EP,"tagName",{get:function(){return this.localName.toUpperCase()}});
"click dblclick input change submit reset keydown keyup keypress mousedown mouseup mousemove mouseover mouseout mouseenter mouseleave pointerdown pointerup pointermove pointerover pointerout pointerenter pointerleave pointercancel focus blur focusin focusout wheel scroll contextmenu touchstart touchend touchmove touchcancel dragstart drag dragend dragenter dragleave dragover drop select toggle animationend transitionend load error".split(" ").forEach(function(n){EP["on"+n]=null});
var __root=new SEl(__HTML,"div",1);
var document={createElement:function(t){return new SEl(__HTML,t)},createElementNS:function(ns,t){return new SEl(ns,t)},createTextNode:function(d){return new SText(d)},body:__root,documentElement:__root};
self.document=document;self.window=self;
var __NOBUBBLE={focus:1,blur:1,mouseenter:1,mouseleave:1,pointerenter:1,pointerleave:1,load:1,error:1,scroll:1,toggle:1};
function __dispatch(d){var target=__nodes.get(d.target);if(!target)return;if("value" in d)target.__v=String(d.value);if("checked" in d)target.__c=!!d.checked;var stop=false,e=Object.assign({},d,{target:target,currentTarget:null,bubbles:!__NOBUBBLE[d.type],defaultPrevented:false,preventDefault:function(){e.defaultPrevented=true},stopPropagation:function(){stop=true},stopImmediatePropagation:function(){stop=true}});var path=[];for(var n=target;n;n=n.parentNode)path.push(n);function fire(n,cap){var l=n.__l&&n.__l[d.type];if(!l)return;e.currentTarget=n;l.slice().forEach(function(x){if(x.c===cap)x.f.call(n,e)})}for(var i=path.length-1;i>0&&!stop;i--)fire(path[i],true);if(!stop)fire(target,true);if(!stop)fire(target,false);if(e.bubbles)for(i=1;i<path.length&&!stop;i++)fire(path[i],false)}
var argos={state:null,version:null,theme:{},save:function(s){argos.state=s;__post({type:"save_state",state:s,base:argos.version})},action:function(n,p){__post({type:"action",name:String(n),payload:p===undefined?null:p})},onState:function(f){__L.push(f)}};
self.argos=argos;
function __fail(e){__post({type:"error",message:String(e&&e.stack||e)})}
self.onerror=function(m,s,l,c,e){__fail(e||m)};
self.__argosMount=function(f){delete self.__argosMount;__run=f};
self.onmessage=function(m){var d=m.data||{};if(d.type==="init"){if(__started)return;__started=true;argos.state=d.state;argos.version=d.version;argos.theme=d.theme||{};if(__run)__run(__root,__fail)}else if(d.type==="state"){argos.state=d.state;argos.version=d.version;__L.forEach(function(f){try{f(d.state)}catch(e){__fail(e)}})}else if(d.type==="saved"){if(argos.version===d.base)argos.version=d.version}else if(d.type==="ev"){try{__dispatch(d.ev||{})}catch(e){__fail(e)}}};
})();
`;

/** Worker side, after Preact: the app module, registered now and rendered on `init`. The
 * hooks also answer to the names models guess: bare, on `Preact`, and `argos.useState`
 * (plain state: only `argos.save` keeps it). */
export function workerApp(compiled: string): string {
  return `
var React=Object.assign({},preact,preactHooks,{createElement:preact.h});React.default=React;
var h=preact.h,Fragment=preact.Fragment,Preact=React,{useState,useEffect,useRef,useMemo,useCallback,useReducer}=React;
argos.useState=useState;
__argosMount(function(__root,__fail){var exports={},module={exports:exports};
function require(n){if(n==="react"||n==="preact"||n==="react-dom"||n==="preact/hooks"||n==="react/jsx-runtime")return React;throw new Error("Only React can be imported here: "+n)}
try{(function(exports,module,require){${compiled}
})(exports,module,require);var App=module.exports.default||exports.default||exports.App;
if(typeof App!=="function")throw new Error("export default a component (function App)");
preact.render(h(App,null),__root)}catch(e){__fail(e)}});
`;
}

/** Frame side, our own code: starts the worker, hands the parent a MessageChannel port
 * (once, with the token) and applies the worker's ops to #root through the allowlist. */
export function hostScript(
  token: string,
  init: {
    state: unknown;
    version: string | null;
    theme: Record<string, string>;
  },
  workerSource: string,
): string {
  const json = (value: unknown) =>
    JSON.stringify(value ?? null).replace(/</g, "\\u003c");
  return `<script>(function(){
var T=${json(token)},I=${json(init)},SRC=${json(workerSource)};
var root=document.getElementById("root"),nodes=new Map([[1,root]]),ids=new WeakMap([[root,1]]),heard={};
var HTML="http://www.w3.org/1999/xhtml",SVG="http://www.w3.org/2000/svg",OKH=Object.create(null),OKS=Object.create(null);
"div span p br hr h1 h2 h3 h4 h5 h6 ul ol li dl dt dd strong em b i u s small sub sup mark code pre kbd samp var blockquote q abbr time figure figcaption section article aside header footer main nav details summary table thead tbody tfoot tr th td caption colgroup col button input textarea select option optgroup label fieldset legend progress meter output img ruby rt rp wbr del ins bdi bdo data dfn cite address hgroup".split(" ").forEach(function(t){OKH[t]=1});
"svg g defs symbol title desc path rect circle ellipse line polyline polygon text tspan linearGradient radialGradient stop clipPath mask pattern marker filter feBlend feColorMatrix feComposite feDropShadow feFlood feGaussianBlur feMerge feMergeNode feOffset".split(" ").forEach(function(t){OKS[t]=1});
function make(ns,t){if(ns===SVG&&OKS[t])return document.createElementNS(SVG,t);t=t.toLowerCase();if(ns===HTML&&OKH[t])return document.createElement(t);return document.createElement("span")}
var URLS={};"href src srcset action formaction srcdoc ping data poster background codebase manifest lowsrc dynsrc longdesc cite xmlns".split(" ").forEach(function(a){URLS[a]=1});
function show(msg){var p=document.createElement("pre");p.style.cssText="color:#c33;white-space:pre-wrap;margin:0";p.textContent=msg;root.replaceChildren(p)}
function attrOk(n,name,v){var a=name.toLowerCase();if(a.slice(0,2)==="on"||URLS[a]||a.indexOf(":")>=0&&a!=="xml:lang")return a==="src"&&v!==null&&/^data:image\\//i.test(v)&&n.localName==="img";return true}
function apply(o){var n,t;switch(o[0]){
case "c":if(nodes.has(o[1]))return;n=make(o[2],String(o[3]));nodes.set(o[1],n);ids.set(n,o[1]);return;
case "t":if(nodes.has(o[1]))return;n=document.createTextNode(String(o[2]));nodes.set(o[1],n);return;
case "d":n=nodes.get(o[1]);if(n&&n.nodeType===3)n.data=String(o[2]);return;
case "i":var p=nodes.get(o[1]),c=nodes.get(o[2]),r=o[3]?nodes.get(o[3]):null;if(p&&c&&c!==root&&p.nodeType===1&&!c.contains(p))p.insertBefore(c,r&&r.parentNode===p?r:null);return;
case "r":n=nodes.get(o[1]);if(n&&n!==root)n.remove();return;
case "a":n=nodes.get(o[1]);t=String(o[2]);if(!n||n.nodeType!==1)return;if(o[3]===null)n.removeAttribute(t);else if(attrOk(n,t,String(o[3])))n.setAttribute(t,String(o[3]));return;
case "p":n=nodes.get(o[1]);if(n&&(o[2]==="value"||o[2]==="checked"||o[2]==="selected"))n[o[2]]=o[2]==="value"?String(o[3]):!!o[3];return;
case "s":n=nodes.get(o[1]);if(!n||!n.style)return;t=String(o[2]);if(t==="")n.style.cssText=String(o[3]);else if(t[0]==="-")n.style.setProperty(t,String(o[3]));else n.style[t]=String(o[3]);return;
case "l":t=String(o[1]);if(!heard[t]&&/^[a-z]+$/.test(t)){heard[t]=1;document.addEventListener(t,forward,true)}return}}
var KEYS="key code altKey ctrlKey metaKey shiftKey button buttons clientX clientY offsetX offsetY deltaX deltaY detail".split(" ");
function forward(e){var x=e.target;while(x&&!ids.has(x))x=x.parentNode;if(!x)return;var d={type:e.type,target:ids.get(x)};KEYS.forEach(function(k){var v=e[k];if(v!==undefined&&v!==null&&typeof v!=="object"&&typeof v!=="function")d[k]=v});if("value" in x)d.value=String(x.value);if("checked" in x)d.checked=!!x.checked;w.postMessage({type:"ev",ev:d})}
var c=new MessageChannel(),P=c.port1;
parent.postMessage({argos:T,type:"port"},"*",[c.port2]);
var w;try{w=new Worker(URL.createObjectURL(new Blob([SRC],{type:"text/javascript"})))}catch(e){show(${json(t("앱을 시작하지 못했어요: ", "Couldn't start the app: "))}+e.message);return}
w.onmessage=function(m){var d=m.data||{};if(d.type==="ops"&&Array.isArray(d.ops)){for(var i=0;i<d.ops.length;i++){try{if(Array.isArray(d.ops[i]))apply(d.ops[i])}catch(_){}}}else if(d.type==="save_state")P.postMessage({type:"save_state",state:d.state,base:typeof d.base==="string"?d.base:null});else if(d.type==="action")P.postMessage({type:"action",name:String(d.name),payload:d.payload});else if(d.type==="error")show(String(d.message))};
w.onerror=function(e){show(String(e.message||${json(t("앱 오류", "App error"))}))};
P.onmessage=function(m){var d=m.data||{};if(d.type==="state")w.postMessage({type:"state",state:d.state,version:typeof d.version==="string"?d.version:null});else if(d.type==="saved")w.postMessage({type:"saved",version:d.version,base:d.base})};
w.postMessage({type:"init",state:I.state,version:I.version,theme:I.theme});
var me=document.currentScript;if(me)me.remove()})()</script>`;
}
