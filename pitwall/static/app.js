"use strict";
const $ = id => document.getElementById(id);
const tracks = {0:"Melbourne",1:"Paul Ricard",2:"Shanghai",3:"Bahrain",4:"Barcelona",5:"Monaco",6:"Montreal",7:"Silverstone",8:"Hockenheim",9:"Hungaroring",10:"Spa",11:"Monza",12:"Singapore",13:"Suzuka",14:"Abu Dhabi",15:"Austin",16:"Interlagos",17:"Red Bull Ring",19:"Mexico City",20:"Baku",26:"Zandvoort",27:"Imola",29:"Jeddah",30:"Miami",31:"Las Vegas",32:"Lusail",39:"Silverstone (Reverse)",40:"Austria (Reverse)",41:"Zandvoort (Reverse)"};
const sessionTypes = {1:"Practice 1",2:"Practice 2",3:"Practice 3",4:"Short practice",5:"Qualifying 1",6:"Qualifying 2",7:"Qualifying 3",8:"Short qualifying",9:"One-shot qualifying",10:"Sprint shootout 1",11:"Sprint shootout 2",12:"Sprint shootout 3",13:"Short sprint shootout",14:"One-shot sprint shootout",15:"Race",16:"Race 2",17:"Race 3",18:"Time trial"};
let accessToken = sessionStorage.getItem("pitwall-token") || "";
let events = [], selectedLap = "", busy = false, connectionVersion = 0;
const traceCache = new Map();
const groupKey = e => `${e.collector_id}/${e.session_uid}/${e.car_index}`;
const lapKey = e => `${groupKey(e)}/${e.lap.lap_number}`;
const formatTime = ms => ms ? `${Math.floor(ms/60000)}:${((ms%60000)/1000).toFixed(3).padStart(6,"0")}` : "—";
function status(message, state="") { $("status").textContent=message; $("status-dot").className=state; }
function cell(row, text, className="") { const c=document.createElement("td");c.textContent=text;c.className=className;row.append(c);return c; }
function sessionName(e) { const l=e.lap;return `${l.driver} · ${tracks[l.track_id] || `Track ${l.track_id ?? "unknown"}`} · ${sessionTypes[l.session_type] || "Session"} · ${e.session_uid} · ${e.collector_id.slice(0,6)}`; }
function render() {
  const selected=$("session").value;
  const groups=new Map(); for(const e of events) if(!groups.has(groupKey(e))) groups.set(groupKey(e),e);
  $("session").replaceChildren();
  if(!groups.size) { const o=document.createElement("option");o.value="";o.textContent="No sessions received";$("session").append(o); }
  for(const [key,e] of groups) { const o=document.createElement("option");o.value=key;o.textContent=sessionName(e);$("session").append(o); }
  if(groups.has(selected)) $("session").value=selected;
  const laps=events.filter(e=>groupKey(e)===$("session").value).sort((a,b)=>a.lap.lap_number-b.lap.lap_number);
  const valid=laps.filter(e=>e.lap.valid), best=valid.length?Math.min(...valid.map(e=>e.lap.lap_time_ms)):null;
  $("lap-count").textContent=laps.length || "—";$("best").textContent=formatTime(best);$("latest").textContent=formatTime(laps.at(-1)?.lap.lap_time_ms);
  const speeds=laps.map(e=>e.lap.top_speed_kph).filter(s=>s!==null);$("top").textContent=speeds.length?`${Math.max(...speeds)} km/h`:"—";
  $("empty").hidden=!!laps.length;$("laps").replaceChildren();
  if(!laps.some(e=>lapKey(e)===selectedLap)) selectedLap=laps.length?lapKey(laps.at(-1)):"";
  for(const e of laps) { const l=e.lap,row=document.createElement("tr");row.className=lapKey(e)===selectedLap?"selected":"";
    const first=cell(row,"");const b=document.createElement("button");b.className="lap-button";b.textContent=`${l.lap_number.toString().padStart(2,"0")} ↗`;b.setAttribute("aria-label",`View lap ${l.lap_number}`);b.onclick=()=>{selectedLap=lapKey(e);render();};first.append(b);
    cell(row,formatTime(l.lap_time_ms));cell(row,best===null?"—":`${l.lap_time_ms>=best?"+":""}${((l.lap_time_ms-best)/1000).toFixed(3)}`);for(const s of l.sectors_ms) cell(row,formatTime(s));cell(row,l.valid?"VALID":"INVALID",l.valid?"valid":"invalid");cell(row,l.sample_count.toLocaleString());$("laps").append(row);
  }
  const selectedEvent=laps.find(e=>lapKey(e)===selectedLap);
  draw(selectedEvent);
  if(selectedEvent && !traceCache.has(selectedEvent.id)) loadTrace(selectedEvent);
}
async function loadTrace(event) {
  const version=connectionVersion;
  traceCache.set(event.id,null);
  const query=new URLSearchParams({collector:event.collector_id,session:event.session_uid,car:event.car_index,lap:event.lap.lap_number});
  try { const response=await fetch(`/api/trace?${query}`,{headers:{Authorization:`Bearer ${accessToken}`},signal:AbortSignal.timeout(5000)});
    if(!response.ok) throw Error(`Trace error ${response.status}`);
    const trace=(await response.json()).trace;
    if(version!==connectionVersion) return;
    traceCache.set(event.id,trace);
    if(events.find(e=>lapKey(e)===selectedLap)?.id===event.id && accessToken) draw(event);
  } catch(error) {traceCache.delete(event.id);if(version===connectionVersion && events.find(e=>lapKey(e)===selectedLap)?.id===event.id) $("trace-note").textContent="Trace unavailable; select the lap again to retry.";}
  while(traceCache.size>200) traceCache.delete(traceCache.keys().next().value);
}
function draw(event) {
  const svg=$("trace");svg.replaceChildren();
  const add=(tag,attrs,text)=>{const n=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);if(text!==undefined)n.textContent=text;svg.append(n);return n;};
  $("trace-title").textContent=event?`Lap ${event.lap.lap_number} · speed trace`:"Lap trace";
  $("trace-note").textContent="Only matching lap-data and telemetry frames are used. Capture can cover part of a lap.";
  const samples=(traceCache.get(event?.id) || []).filter(s=>s.distance_m>=0);
  if(samples.length<2) { add("text",{x:40,y:120},event?(traceCache.get(event.id)?"No matching telemetry frames captured for this lap.":"Loading trace…"):"Select a recorded lap.");return; }
  const maxX=Math.max(1,...samples.map(s=>s.distance_m)),maxY=Math.ceil(Math.max(100,...samples.map(s=>s.speed_kph))/50)*50;
  for(let i=0;i<=4;i++){const y=190-i*40;add("line",{x1:55,y1:y,x2:970,y2:y,stroke:"#2c343a"});add("text",{x:8,y:y+4},`${Math.round(maxY*i/4)}`);add("text",{x:55+i*225,y:218},`${Math.round(maxX*i/4)} m`);}
  add("polyline",{points:samples.map(s=>`${55+s.distance_m/maxX*915},${190-s.speed_kph/maxY*160}`).join(" "),fill:"none",stroke:"#ccff5f","stroke-width":2});
}
async function refresh() {
  if(!accessToken || busy) return; busy=true;
  const version=connectionVersion;
  try { const response=await fetch("/api/laps",{headers:{Authorization:`Bearer ${accessToken}`},signal:AbortSignal.timeout(5000)});
    if(version!==connectionVersion) return;
    if(!response.ok) { if(response.status===401) {accessToken="";sessionStorage.removeItem("pitwall-token");}throw Error(response.status===401?"Invalid access token":`API error ${response.status}`); }
    const result=await response.json();if(version!==connectionVersion) return;
    events=result.laps;render();const last=events.length?Math.max(...events.map(e=>e.received_at)):null;
    status(last?`API available · last lap received ${new Date(last*1000).toLocaleTimeString()}`:"API available · waiting for completed laps","ok");
  } catch(error) {if(version===connectionVersion) status(error.message || "Dashboard unavailable; retrying","error");} finally {busy=false;}
}
$("connect").addEventListener("submit",e=>{e.preventDefault();connectionVersion++;accessToken=$("token").value.trim();sessionStorage.setItem("pitwall-token",accessToken);traceCache.clear();refresh();});
$("disconnect").onclick=()=>{connectionVersion++;accessToken="";sessionStorage.removeItem("pitwall-token");$("token").value="";traceCache.clear();events=[];render();status("Disconnected");};
$("session").onchange=render;$("token").value=accessToken;render();refresh();setInterval(refresh,2000);
