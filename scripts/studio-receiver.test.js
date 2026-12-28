'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const r=require('../js/studio-receiver.js');
const station=(id,name,url)=>({stationuuid:id,name,url_resolved:url||'https://example.test/'+id,tags:'Fixture',countrycode:'US',bitrate:128});
const A=station('a','Alpha'), B=station('b','Beta'), C=station('c','Gamma');
function mem(){
 const data=new Map(),calls=[];
 return {data,calls,getItem(key){calls.push(['get',key]);return data.get(key)??null;},setItem(key,value){calls.push(['set',key]);data.set(key,value);}};
}
test('station pool dedupes ID and URL, keeps current station without any fetch',()=>{
 const pool=r.uniquePool([A,B,{...A,name:'Duplicate'},{...C,url_resolved:B.url_resolved},null,{name:'Bad',url_resolved:'javascript:alert(1)'}],C);
 assert.deepEqual(pool.map(s=>s.name),['Alpha','Beta','Gamma']);
 assert.equal(r.stationSnapshot({name:'No credentials',url_resolved:'https://u:p@example.test/'}),null);
 assert.equal(r.stationSnapshot(A).name,'Alpha');
});
test('six explicit slots and storage validation preserve old unrelated state',()=>{
 const store=mem();store.data.set('radio-online:history','existing');
 const initial=r.loadPresets(store);assert.equal(initial.slots.length,6);assert.ok(initial.slots.every(s=>s===null));
 assert.ok(store.calls.every(([op])=>op==='get')); // read never writes
 const slots=initial.slots.slice();slots[2]=A;
 assert.equal(r.writePresets(slots,store),true);
 assert.equal(r.loadPresets(store).slots[2].name,'Alpha');
 assert.equal(store.data.get('radio-online:history'),'existing');
 const previous=store.data.get(r.KEY);
 assert.equal(r.writePresets([A],store),false);
 assert.equal(store.data.get(r.KEY),previous);
 store.data.set(r.KEY,'bad json');assert.equal(r.loadPresets(store).invalid,true);
 assert.equal(store.data.get(r.KEY),'bad json');
 const fail=()=>{throw Error('disabled');};
 assert.equal(r.loadPresets({getItem:fail}).available,false);
 assert.equal(r.writePresets(slots,{setItem:fail}),false);
});
test('saved preset resolves current pool identity or safe local snapshot',()=>{
 const updated={...A,name:'Alpha updated'};
 assert.equal(r.choosePreset(A,[updated,B]),updated);
 assert.equal(r.choosePreset(A,[B]).name,'Alpha');
 assert.equal(r.choosePreset({name:'bad',url_resolved:'file:///etc/test'},[B]),null);
});
test('preview follows player only until user moves; survives reordered pool',()=>{
 const pool=[A,B,C];
 assert.deepEqual(r.selectPreview(pool,{current:B}),{index:1,key:'id:b',dirty:false});
 assert.deepEqual(r.selectPreview([C,A,B],{current:B,previewKey:'id:a',dirty:true}),{index:1,key:'id:a',dirty:true});
 assert.deepEqual(r.selectPreview([C,B],{current:B,previewKey:'id:a',dirty:true}),{index:1,key:'id:b',dirty:false});
});
test('actual mount preview never tunes until explicit action; slot save and recall are explicit',()=>{
 class Node{
   constructor(tag){this.tagName=tag;this.children=[];this.handlers={};this.textContent='';this.value='';this.dataset={};this.style={};}
   append(...nodes){this.children.push(...nodes);}
   replaceChildren(...nodes){this.children=nodes;}
   addEventListener(name,fn){this.handlers[name]=fn;}
   setAttribute(name,value){this[name]=value;}
 }
 const store=mem();const old=Object.getOwnPropertyDescriptor(globalThis,'localStorage');
 Object.defineProperty(globalThis,'localStorage',{configurable:true,value:store});
 try{
   const root=new Node('root');root.ownerDocument={createElement:tag=>new Node(tag)};
   const player={current:A,state:'paused',active:false,volume:.7,muted:true,setVolume(value,muted){this.volume=value;this.muted=muted;}};let tunes=[],toggles=0;
   r.mount(root,{player,stations:()=>[A,B,C],tune:s=>{tunes.push(s);player.current=s;},toggle:()=>toggles++});
   const all=node=>[node,...node.children.flatMap(all)],nodes=()=>all(root);
   const slider=nodes().find(n=>n.type==='range');
   slider.value='1';slider.handlers.input();
   assert.deepEqual(tunes,[]);
   assert.equal(store.calls.filter(([op])=>op==='set').length,0);
   nodes().find(n=>n['aria-label']==='Запомнить выбранную станцию в P1').handlers.click();
   assert.equal(JSON.parse(store.data.get(r.KEY))[0].name,'Beta');
   assert.deepEqual(tunes,[]);
   nodes().find(n=>n['aria-label']==='P1: включить Beta').handlers.click();
   assert.deepEqual(tunes.map(s=>s.name),['Beta']);
   slider.value='2';slider.handlers.input();
   const volume=nodes().find(n=>n['aria-label']==='Громкость приёмника');volume.value='40';volume.handlers.input();
   assert.equal(player.volume,.4);assert.equal(player.muted,true);assert.equal(slider.value,'2');assert.equal(tunes.length,1);
   nodes().find(n=>n.textContent==='Настроиться').handlers.click();
   assert.deepEqual(tunes.map(s=>s.name),['Beta','Gamma']);
   nodes().find(n=>n.textContent==='▶ Воспроизвести').handlers.click();
   assert.equal(toggles,1);
 }finally{if(old)Object.defineProperty(globalThis,'localStorage',old);else delete globalThis.localStorage;}
});
