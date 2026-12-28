const test=require("node:test");
const assert=require("node:assert/strict");
const {summarize,achievements,duration,stationGroups}=require("../js/studio-expeditions.js");

test("only positive real listening time counts, country totals aggregate",()=>{
  const stats=summarize({rows:[
    {country:"FR",ms:1000,sessions:0},{country:"FR",ms:3000},
    {country:"DE",ms:0,sessions:8},{country:"US",ms:1},
    {country:"",ms:50},{country:"ru",ms:40},{country:"GB",ms:-1},
    {country:"BR",ms:Infinity},{country:"CH",ms:"90"}
  ]});
  assert.deepEqual(stats.visited,[{code:"FR",ms:4000,stations:2},{code:"US",ms:1,stations:1}]);
  assert.equal(stats.totalMs,4091);
  assert.equal(stats.unknownMs,90);
  assert.equal(stats.deepestMs,4000);
});
test("achievement thresholds are exact, no invented passport history",()=>{
  const empty=achievements(summarize({rows:[{country:"DE",ms:0}]}));
  assert.equal(empty.filter(a=>a.unlocked).length,0);
  const two=achievements(summarize({rows:[{country:"DE",ms:1799999},{country:"FR",ms:1}]}));
  assert.deepEqual(two.map(a=>a.unlocked),[true,false,false,false]);
  const three=achievements(summarize({rows:[{country:"DE",ms:1800000},{country:"FR",ms:1},{country:"GB",ms:1}]}));
  assert.deepEqual(three.map(a=>a.unlocked),[true,true,false,true]);
  const ten=achievements(summarize({rows:["US","FR","DE","GB","BR","CA","AU","IS","NL","CH"].map(country=>({country,ms:1}))}));
  assert.deepEqual(ten.map(a=>a.unlocked),[true,true,true,false]);
});
test("duration never says zero for positive fractional seconds",()=>{
  assert.equal(duration(0),"0 с");
  assert.equal(duration(1),"< 1 с");
  assert.equal(duration(61000),"1 мин 1 с");
  assert.equal(duration(3661000),"1 ч 1 мин");
});
test("pool groups only proper station countries; available station isn't a stamp",()=>{
  const station={name:"Test",countrycode:"FR",url_resolved:"https://example.invalid"};
  const groups=stationGroups([station,{name:"Other",countrycode:"FR"},{name:"No code"},{countrycode:"US"}]);
  assert.equal(groups.size,1);
  assert.equal(groups.get("FR").length,2);
  assert.equal(summarize({rows:[]}).visited.length,0);
});
