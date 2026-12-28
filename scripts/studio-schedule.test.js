const {test}=require("node:test");
const assert=require("node:assert/strict");
const {scheduleStationId,indexStations,validSlot,normalizeSlots,conflict,eligible,ScheduleClock,LIMIT}=require("../js/studio-schedule.js");
const uid="00000000-0000-4000-8000-000000000001";
const slot={id:uid,time:"09:00",station:"i_local-a",days:[1]};
const player={state:"playing",mode:"",sleepEnd:0,audio:{paused:false,readyState:4}};
const opts={visible:true,player};
const at=(s)=>new Date(2026,11,28,8,59,s);
const due=()=>new Date(2026,11,28,9,0,0);
test("opaque stable station IDs, reject ambiguous pool IDs",()=>{
 const custom={stationuuid:"",url_resolved:"https://fixture.invalid/synthetic"};
 const id=scheduleStationId(custom);assert.match(id,/^h_[a-f0-9]{32}$/);assert.equal(scheduleStationId({...custom}),id);assert(!id.includes("fixture"));
 const a={stationuuid:"local-a",url_resolved:"https://fixture.invalid/a"};
 assert.equal(indexStations([a,{...a}]).get("i_local-a"),a);
 assert(!indexStations([a,{...a,url_resolved:"https://fixture.invalid/b"}]).has("i_local-a"));
});
test("validation and duplicate weekday time collision",()=>{
 assert(validSlot(slot));assert(!validSlot({...slot,time:"24:00"}));assert(!validSlot({...slot,days:[1,1]}));assert(!validSlot({...slot,station:"https://fixture.invalid"}));
 const b={...slot,id:"00000000-0000-4000-8000-000000000002",days:[1,2]};
 assert(conflict(b,[slot]));assert(!conflict({...b,days:[2]},[slot]));
 assert.deepEqual(normalizeSlots([{...slot,url:"should not persist"},b]),[slot]);assert.equal(LIMIT,48);
});
test("default disarmed, eligible continuous exact minute and once per date",()=>{
 const c=new ScheduleClock();assert.equal(c.tick(at(59),[slot],opts),null);assert.equal(c.tick(due(),[slot],opts),null);
 c.arm(true);assert.equal(c.tick(at(59),[slot],opts),null);assert.equal(c.tick(due(),[slot],opts),slot);
 c.arm(false);c.arm(true);c.tick(at(59),[slot],opts);assert.equal(c.tick(due(),[slot],opts),null);
});
test("never catch up after sleeping, arming midminute, hidden or paused",()=>{
 for(const bad of [{visible:false,player},{visible:true,player:{...player,state:"paused"}},{visible:true,player:{...player,mode:"scan"}},{visible:true,player:{...player,sleepEnd:1}},{visible:true,player:{...player,audio:{paused:true,readyState:4}}},{visible:true,player:{...player,audio:null}},{visible:true,player:{...player,audio:{paused:false,readyState:1}}}]){
  const c=new ScheduleClock();c.arm(true);c.tick(at(59),[slot],bad);assert.equal(c.tick(due(),[slot],opts),null);
  c.arm(true);c.tick(at(59),[slot],opts);assert.equal(c.tick(due(),[slot],bad),null);
 }
 const c=new ScheduleClock();c.arm(true);c.tick(at(55),[slot],opts);assert.equal(c.tick(due(),[slot],opts),null);
 c.arm(true);assert.equal(c.tick(due(),[slot],opts),null);
 c.tick(at(59),[slot],opts);c.invalidate();assert.equal(c.tick(due(),[slot],opts),null);
});
test("wrong weekday skips, later matching date works",()=>{
 const c=new ScheduleClock();c.arm(true);c.tick(at(59),[],opts);assert.equal(c.tick(due(),[{...slot,days:[2]}],opts),null);
 const t=new Date(2027,0,4,8,59,59);c.tick(t,[slot],opts);assert.equal(c.tick(new Date(+t+1000),[slot],opts),slot);
});
