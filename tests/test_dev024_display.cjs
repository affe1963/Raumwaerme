const assert=require('node:assert/strict'),fs=require('fs'),vm=require('vm');
const s=fs.readFileSync('www/raumwaerme.js','utf8');
const start=s.indexOf('/* Raumwärme Dev024 · Tagesanalyse');
const end=s.indexOf("const tag='raumwaerme-tag'",start);
const ctx={Intl,Date,console};vm.createContext(ctx);
vm.runInContext(s.slice(start,end)+';globalThis.test={sample,model,displayRows,displayStatus,report,board,humidity}',ctx);
const {sample,model,displayRows,displayStatus,report,board,humidity}=ctx.test;
const M=60000,base=Date.parse('2027-01-01T00:00:00Z'),devices=[{id:'climate.a',label:'Links',color:'red'},{id:'climate.b',label:'Rechts',color:'orange'}];
const snapshot=(minute,reportMin,left='available')=>{
 const stamp=(base+reportMin*M)/1000;
 const value=(entity,value,status='available')=>({entity,value:status==='available'?value:null,status,report:stamp});
 return {last_updated:new Date(base+minute*M).toISOString(),state:'Warte',attributes:{
   raumwaerme_analysis:true,indoor_source:'external',indoor_source_entities:['sensor.room'],
   external_indoor_temperature:15.7,mold_indoor_humidity:47,rw23_measurement_reports:{room:stamp,humidity:stamp},
   thermostat_diagnostics:[{entity_id:'climate.a',mode:left==='available'?'heat':'unavailable',actual:minute-reportMin<15?15.8:null,heat_target:17},{entity_id:'climate.b',mode:'heat',actual:minute-reportMin<15?17:null,heat_target:17}],
   rw24_display:{room:value('sensor.room',15.7),humidity:value('sensor.rh',47),thermostats:{'climate.a':value('climate.a',15.8,left),'climate.b':value('climate.b',17)}}
 }};
};
const raw=[snapshot(0,0),snapshot(10,0),snapshot(20,0),snapshot(30,0,'unavailable'),snapshot(40,40),snapshot(50,40)];
const rows=model(raw.map(r=>sample(r,devices)),[],base,base+60*M,base+24*60*M,15*M,['s0','s1']);
const shown=displayRows(rows,devices);
const pick=(r,minute)=>r.find(v=>v.from<=base+minute*M&&v.to>base+minute*M);
assert.equal(pick(rows,16).temp,null); assert.equal(pick(shown,16).temp,15.7);
assert.equal(pick(shown,16).rh,47);assert.equal(pick(shown,25).a0,15.8);
assert.equal(pick(shown,25).displayQuality.a0,'old');
assert.equal(pick(shown,30).a0,null);assert.equal(pick(shown,30).displayQuality.a0,'unavailable');
assert.equal(pick(shown,30).a1,17);assert.equal(pick(shown,40).displayQuality.a0,'recent');
assert.match(displayStatus(pick(shown,25),'a0',base+25*M),/25 min/);
assert.match(board(shown,shown,devices,base,base+24*60*M,base+60*M,390,new Set()).html,/stroke-dasharray="3 4" opacity=".8"/);
assert(report(rows,shown,devices,base).summary.some(t=>t.includes('1 Ausfallabschnitte (10,0 min)')));
const legacy=snapshot(20,0);delete legacy.attributes.rw24_display;
const legacyRows=model([sample(legacy,devices)],[],base,base+30*M,base+24*60*M,15*M,['s0','s1']);
assert.equal(displayRows(legacyRows,devices)[0].temp,null);
const h=humidity([{state:'47',attributes:{unit_of_measurement:'%'},last_updated:new Date(base).toISOString()},{state:'unavailable',attributes:{unit_of_measurement:'%'},last_updated:new Date(base+30*M).toISOString()}],base,base+40*M,15*M);
assert.equal(h[0].to,base+30*M);assert.equal(h[0].displayQuality.rh,'unknown');assert.equal(h[1].rh,null);
console.log('Dev024: Cache, Alter, Ausfall, Erholung, Altbestand, getrennte Auswertung und RH-Historie OK');
