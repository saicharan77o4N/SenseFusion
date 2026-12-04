'use strict';
const $ = id => document.getElementById(id);
let playback = null, report = null, selected = null, catalog = [], busy = false, timer = null, halted = false, queued = null, pendingAction = null;
const active = () => ['running','paused'].includes(playback?.runtime?.state);
const activeClock = () => playback?.runtime?.mission?.clock_id;
const match = a => a && active() && playback.runtime.current !== null && !playback.runtime.pending_return_control &&
  a.mission.clock_id === activeClock() && a.mission.mission_id === playback.runtime.mission.mission_id &&
  a.timestamp_ns === playback.runtime.last_timestamp_ns && a.assessment_revision === playback.assessment_revision;
function duration(ns) {
  if (ns == null) return '—';
  const n = BigInt(ns), seconds = n / 1000000000n, ms = n % 1000000000n / 1000000n;
  return `${seconds}.${ms.toString().padStart(3,'0')} s`;
}
function render() {
  const r = playback?.runtime, state = r?.state ?? 'idle';
  if (!match(report)) report = null;
  $('state').textContent=state; $('elapsed').textContent=duration(r?.elapsed_ns);
  $('ticks').textContent=r?.processed_ticks ?? 0;
  $('achieved').textContent=playback?.achieved_speed == null ? '—' : `${playback.achieved_speed.toFixed(2)}×`;
  $('identity').textContent=r?.mission?.mission_id ?? '—'; $('clock').textContent=activeClock() ?? '—';
  $('timestamp').textContent=r?.last_timestamp_ns ?? '—'; $('lag').textContent=duration(playback?.last_release_lag_ns);
  $('assessment').textContent=report ? `Current report at ${duration(r.elapsed_ns)} · ${state}` : 'No current report.';
  const block = busy && (pendingAction !== 'poll' || queued !== null);
  $('mission').disabled=busy||active(); $('start').disabled=busy||active()||!!r?.cleanup_uncertain;
  $('pause').disabled=block||state!=='running'; $('resume').disabled=busy||state!=='paused'; $('step').disabled=busy||state!=='paused';
  $('stop').disabled=block||!active(); $('restart').disabled=block||!selected||!!r?.cleanup_uncertain;
  $('speed').disabled=block||!selected; $('assess').disabled=block||!active()||!r?.current||!!r?.pending_return_control;
  if (r?.errors?.length) $('message').textContent=r.errors.map(e=>`${e.stage}: ${e.message}`).join(' | ');
  $('provenance').textContent=catalog.find(m=>m.id===$('mission').value)?.mode==='synthetic' ? 'Synthetic sensor proxies — not neural inference or measured field accuracy.' : 'Recorded replay — independent mission; see dataset provenance.';
}
async function fetchJSON(url, options) {
  const response=await fetch(url,options); const result=await response.json();
  if (!response.ok) throw Error(result.error || `HTTP ${response.status}`); return result;
}
function receive(result) {
  selected=result.selected; playback=result.playback;
  if (selected && active()) $('mission').value=selected;
  if (result.assessment) report=result.assessment;
  if (!match(report)) report=null;
  if(playback) $('speed').value=playback.requested_speed==null?'unpaced':String(playback.requested_speed);
}
async function command(action, args={}) {
  const result=await fetchJSON('/api/command',{method:'POST',headers:{'Content-Type':'application/json','X-SenseFusion-Command':'1'},body:JSON.stringify({action,...args})});
  receive(result);
}
function schedule() {
  clearTimeout(timer);
  if (!halted && playback?.runtime.state==='running') {
    const wait=Math.min(1000,Number(BigInt(playback.wait_ns || '0')/1000000n));
    timer=setTimeout(()=>run('poll'),Math.max(5,wait));
  }
}
async function run(action,args={}) {
  if(busy) { if(pendingAction==='poll' && action!=='poll' && queued===null) {queued=[action,args]; render();} return; }
  clearTimeout(timer); busy=true; pendingAction=action; render();
  try {
    await command(action,args);
    if (action==='poll' || action==='step') {
      if(playback.assessment_due && queued===null) await command('assess');
    }
    halted=false; $('message').textContent=''; $('connection').textContent='Connected';
  } catch(e) {
    // Fail closed on transport error; reconnect state without silently resuming polling.
    halted=true; report=null; queued=null; $('message').textContent=e.message; $('connection').textContent='Check connection';
    try {receive(await fetchJSON('/api/status'));} catch {playback=null;selected=null;}
  } finally {busy=false;pendingAction=null; const next=queued;queued=null;render();if(next) run(...next); else schedule();}
}
for(const id of ['pause','resume','step','stop','restart']) $(id).onclick=()=>run(id);
$('start').onclick=()=>run('start',{mission:$('mission').value});
$('assess').onclick=()=>run('assess',{force:true});
$('speed').onchange=()=>run('set_speed',{speed:$('speed').value==='unpaced'?null:Number($('speed').value)});
$('mission').onchange=render;
(async()=>{busy=true;render();try{
  catalog=(await fetchJSON('/api/missions')).missions;
  for(const m of catalog){const opt=document.createElement('option');opt.value=m.id;opt.textContent=m.label;$('mission').append(opt);}
  receive(await fetchJSON('/api/status')); $('connection').textContent='Connected';
}catch(e){halted=true;$('message').textContent=e.message;$('connection').textContent='Unavailable';}
finally{busy=false;render();schedule();}})();
