const test=require('node:test');
const assert=require('node:assert/strict');
const {createDiagnostics,bufferedSeconds,nominalBitrate,diagnose}=require('../js/studio-diagnostics.js');
class AudioFixture extends EventTarget{
  constructor(){super();this.currentTime=5;this.buffered={length:1,start:()=>3,end:()=>12};this.readyState=3;this.networkState=2}
  emit(name){this.dispatchEvent(new Event(name))}
}
test('real event clock: initial wait excluded, repeated waiting counted once, durations close',()=>{
 let now=0;const tracker=createDiagnostics(()=>now),audio=new AudioFixture();tracker.attempt(audio,{bitrate:128});
 now=100;audio.emit('waiting');now=800;audio.emit('playing');
 now=1000;audio.emit('waiting');now=1100;audio.emit('waiting');audio.emit('stalled');
 now=1400;assert.equal(tracker.snapshot().active.waitingMs,400);
 now=1500;audio.emit('playing');now=2000;audio.emit('waiting');now=2300;tracker.release(audio);
 const s=tracker.snapshot();assert.equal(s.last.connectionMs,800);assert.equal(s.last.waitingCount,2);assert.equal(s.last.waitingMs,800);assert.equal(s.last.stalledCount,1);assert.equal(s.last.active,false);assert.equal(s.buffered,null);
});
test('superseded events ignored; MediaError captured; no URL/name data',()=>{
 let now=0;const tracker=createDiagnostics(()=>now),a=new AudioFixture(),b=new AudioFixture();tracker.attempt(a,{name:'secret',url_resolved:'secret',bitrate:128});
 now=5;tracker.attempt(b,{});now=10;a.emit('playing');a.emit('error');b.error={code:3};b.emit('error');tracker.release(b);
 const s=tracker.snapshot();assert.equal(s.attempts[0].connectionMs,null);assert.equal(s.attempts[0].errorCode,null);assert.equal(s.last.errorCode,3);assert.ok(!JSON.stringify(s).includes('secret'));
});
test('attempt/event cap, release idempotence',()=>{
 const tracker=createDiagnostics(()=>0);
 for(let i=0;i<20;i++){const a=new AudioFixture();tracker.attempt(a,{});for(let n=0;n<40;n++)a.emit('stalled');tracker.release(a);assert.equal(tracker.release(a),false)}
 const s=tracker.snapshot();assert.equal(s.attempts.length,12);assert.equal(s.last.events.length,32);assert.equal(s.last.stalledCount,40);
});
test('actual buffered range and unavailable values',()=>{
 const a=new AudioFixture();assert.equal(bufferedSeconds(a),7);a.currentTime=15;assert.equal(bufferedSeconds(a),0);a.currentTime=NaN;assert.equal(bufferedSeconds(a),null);assert.equal(bufferedSeconds(null),null);
 assert.equal(nominalBitrate({bitrate:0}),null);assert.equal(nominalBitrate({bitrate:'128'}),128);
});
test('state fallback observes actual element and diagnoses conservatively',()=>{
 let now=0;const tracker=createDiagnostics(()=>now),a=new AudioFixture(),player={audio:a,state:'connecting',current:{bitrate:192}};
 tracker.observe(player);now=100;a.emit('playing');player.state='playing';player.muted=true;
 assert.match(diagnose(tracker.snapshot(player)),/звук выключен/);
 assert.equal(tracker.snapshot(player).active.connectionMs,100);player.audio=null;tracker.observe(player);assert.equal(tracker.snapshot(player).active,null);
 assert.match(diagnose({state:'offline'}),/Браузер считает/);
});
