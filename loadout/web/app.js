/* Loadout phone client.
 * Security notes:
 *  - Every string from the server (action names, page names, media titles, SSIDs, device names) is
 *    rendered through esc() or textContent. Media titles are attacker-controlled (any video title).
 *  - Colours and icon names are re-validated against allowlists before entering style/markup.
 *  - The client only ever sends action IDs; commands live on the PC.
 */
'use strict';
{
const P={
app:'<rect x="4" y="4" width="16" height="16" rx="4"/><path d="M9 12h6M12 9v6"/>',
wifi:'<path d="M12 18h.01"/><path d="M9.2 15.2a4 4 0 0 1 5.6 0"/><path d="M6.3 12.3a8 8 0 0 1 11.4 0"/><path d="M3.5 9.5a12 12 0 0 1 17 0"/>',
temp:'<path d="M10 13.5V5a2 2 0 1 1 4 0v8.5a4 4 0 1 1-4 0z"/><path d="M12 17v-6"/>',
cloud:'<path d="M7 18a4 4 0 0 1-.6-7.96A5.5 5.5 0 0 1 17 11a3.5 3.5 0 0 1 0 7z"/>',
rain:'<path d="M7 15a4 4 0 0 1-.6-7.96A5.5 5.5 0 0 1 17 8a3.5 3.5 0 0 1 0 7z"/><path d="M9 18l-1 2M13 18l-1 2M17 18l-1 2"/>',
storm:'<path d="M7 15a4 4 0 0 1-.6-7.96A5.5 5.5 0 0 1 17 8a3.5 3.5 0 0 1 0 7z"/><path d="M12 15l-2 4h4l-2 4"/>',
snow:'<path d="M7 15a4 4 0 0 1-.6-7.96A5.5 5.5 0 0 1 17 8a3.5 3.5 0 0 1 0 7z"/><path d="M9 19h.01M12 21h.01M15 19h.01"/>',
fog:'<path d="M4 10h16M6 14h12M8 18h8"/>',
edit:'<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
check:'<path d="M5 12l5 5L20 7"/>',
sliders:'<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
globe:'<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
term:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9l3 3-3 3M12 15h5"/>',
code:'<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14"/>',
bug:'<path d="M9 7V6a3 3 0 0 1 6 0v1"/><rect x="7" y="7" width="10" height="12" rx="5"/><path d="M12 11v8M3 13h4M17 13h4M4 8l3 2M20 8l-3 2M4 19l3-2M20 19l-3-2"/>',
chat:'<path d="M4 5h16v11H9l-5 4z"/><path d="M9 10h.01M12 10h.01M15 10h.01"/>',
shield:'<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
shieldoff:'<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M9.5 9.5l5 5M14.5 9.5l-5 5"/>',
music:'<circle cx="7" cy="17" r="3"/><circle cx="17" cy="15" r="3"/><path d="M10 17V5l10-2v12"/>',
mic:'<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
micoff:'<path d="M3 3l18 18"/><path d="M9 5a3 3 0 0 1 6 0v5M15 13a3 3 0 0 1-5.1 1.3M9 9v2a3 3 0 0 0 .2 1"/><path d="M5 11a7 7 0 0 0 11.7 5.2M19 11a7 7 0 0 1-.4 2.3M12 18v3"/>',
folder:'<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
lock:'<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/><path d="M12 15v2"/>',
video:'<rect x="3" y="6" width="13" height="12" rx="2"/><path d="M16 10l5-3v10l-5-3"/>',
play:'<path d="M7 5l12 7-12 7z"/>',
pause:'<path d="M8 5v14M16 5v14"/>',
prev:'<path d="M18 6l-9 6 9 6zM6 6v12"/>',
next:'<path d="M6 6l9 6-9 6zM18 6v12"/>',
vol:'<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M16.5 8.5a5 5 0 0 1 0 7"/>',
volx:'<path d="M4 9h4l5-4v14l-5-4H4z"/><path d="M17 9l4 6M21 9l-4 6"/>',
swap:'<path d="M4 8h14l-3-3M20 16H6l3 3"/>',
tv:'<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M10 9l4 2-4 2z"/><path d="M8 21h8"/>',
pad:'<rect x="3" y="7" width="18" height="10" rx="5"/><path d="M7 12h4M9 10v4M15.5 11h.01M17.5 13h.01"/>',
net:'<rect x="9" y="3" width="6" height="5" rx="1"/><rect x="3" y="16" width="6" height="5" rx="1"/><rect x="15" y="16" width="6" height="5" rx="1"/><path d="M12 8v4M6 16v-2h12v2"/>',
note:'<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h3"/>',
users:'<circle cx="9" cy="8" r="3"/><path d="M3 20a6 6 0 0 1 12 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16 14a5 5 0 0 1 5 5"/>',
calc:'<rect x="5" y="3" width="14" height="18" rx="2"/><rect x="8" y="6" width="8" height="3" rx=".5"/><path d="M8.5 13h.01M12 13h.01M15.5 13h.01M8.5 17h.01M12 17h.01M15.5 17h.01"/>',
cam:'<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
mail:'<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
moon:'<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
bolt:'<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>',
cast:'<circle cx="12" cy="12" r="2"/><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
key:'<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M14 9l2 2"/>',
flag:'<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
box:'<path d="M3 7l9-4 9 4-9 4z"/><path d="M3 7v10l9 4 9-4V7M12 11v10"/>',
trash:'<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
plus:'<path d="M12 5v14M5 12h14"/>',
phone:'<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
back:'<path d="M9 6h11v12H9l-5-6z"/><path d="M12 10l4 4M16 10l-4 4"/>',
skipf:'<path d="M5 6l9 6-9 6zM16 6v12"/>',
reset:'<path d="M4 12a8 8 0 1 0 2.4-5.7M4 4v4h4"/>'
};
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const HEX=/^#[0-9A-Fa-f]{6}$/;
const col=c=>HEX.test(c||'')?c:'#444441';
const icn=n=>Object.prototype.hasOwnProperty.call(P,n)?n:'app';
const KEY16=/^[0-9a-f]{16}$/;
const img=(k,fb)=>KEY16.test(k||'')?'<img class="ki" src="/icon/'+k+'.png" alt="" data-fb="'+icn(fb)+'" draggable="false">':ic(fb);
/* CSP forbids inline onerror: swap a broken icon for its glyph with one capturing listener */
document.addEventListener('error',e=>{const t=e.target;if(t&&t.tagName==='IMG'&&t.classList.contains('ki')){const w=document.createElement('span');w.innerHTML=ic(t.dataset.fb||'app');t.replaceWith(w.firstChild)}},true);
const ic=(n,st)=>'<svg class="i" viewBox="0 0 24 24" aria-hidden="true"'+(st?' style="'+st+'"':'')+'>'+P[icn(n)]+'</svg>';
document.querySelectorAll('[data-i]').forEach(e=>e.innerHTML=ic(e.dataset.i));
$('ebIco').innerHTML=ic('edit');$('cz').innerHTML=ic('sliders');$('infoIco').innerHTML=ic('info');
$('sw').innerHTML=ic('swap');$('pv').innerHTML=ic('prev');$('nx').innerHTML=ic('next');$('vo').innerHTML=ic('vol');$('pl').innerHTML=ic('play');
$('pairIco').innerHTML='<svg viewBox="0 0 128 128" width="100%" height="100%" aria-hidden="true"><rect width="128" height="128" rx="28" fill="#141210"/><rect x="26" y="26" width="34" height="34" rx="8" fill="#3a352d"/><rect x="68" y="26" width="34" height="34" rx="8" fill="#3a352d"/><rect x="26" y="68" width="34" height="34" rx="8" fill="#3a352d"/><rect x="68" y="68" width="34" height="34" rx="8" fill="#EF9F27"/><path d="M62 74v-10h10M108 74v-10h-10M62 96v10h10M108 96v10h-10" fill="none" stroke="#FAC775" stroke-width="4" stroke-linecap="round"/></svg>';

const THEMES={midnight:['Midnight','#0e0f11','#18191c','#e9eaee','#8d8f97','#2a2b2f'],graphite:['Graphite','#1d1e22','#2b2d33','#f0f0f2','#9a9ca3','#3a3c43'],ocean:['Ocean','#06182a','#0f2940','#e6f1fb','#86a8c6','#1d3a55'],ember:['Ember','#170d0a','#2a1913','#fbeee8','#b8968a','#3e271f'],forest:['Forest','#0b170f','#15271b','#eaf3de','#91a891','#22382a'],light:['Light','#efeee9','#ffffff','#1b1b1a','#6b6b67','#e2e1db']};
const ACC=['#5DCAA5','#378ADD','#7F77DD','#EF9F27','#D85A30','#D4537E','#97C459','#E9EAEE'];
const KCOL=[null,'#185FA5','#0C447C','#378ADD','#534AB7','#3C3489','#993556','#D4537E','#A32D2D','#D85A30','#854F0B','#BA7517','#3B6D11','#0F6E56','#1D9E75','#444441','#5F5E5A','#2C2C2A'];
const TZ=[['','None'],['UTC','UTC'],['Pacific/Honolulu','Honolulu'],['America/Los_Angeles','Los Angeles'],['America/Denver','Denver'],['America/Chicago','Chicago'],['America/New_York','New York'],['America/Toronto','Toronto'],['America/Sao_Paulo','São Paulo'],['Europe/London','London'],['Europe/Paris','Paris'],['Europe/Berlin','Berlin'],['Europe/Amsterdam','Amsterdam'],['Europe/Moscow','Moscow'],['Asia/Dubai','Dubai'],['Asia/Kolkata','Mumbai'],['Asia/Bangkok','Bangkok'],['Asia/Singapore','Singapore'],['Asia/Hong_Kong','Hong Kong'],['Asia/Manila','Manila'],['Asia/Shanghai','Shanghai'],['Asia/Seoul','Seoul'],['Asia/Tokyo','Tokyo'],['Australia/Sydney','Sydney'],['Pacific/Auckland','Auckland']];
const tzName=z=>(TZ.find(t=>t[0]===z)||[z,String(z).split('/').pop().replace(/_/g,' ')])[1];
const tzOk=z=>{try{new Intl.DateTimeFormat('en',{timeZone:z});return true}catch(e){return false}};
const GRIDS=['4x2','5x2','6x2','4x3','5x3','6x3'];

/* ---------------- state ---------------- */
let LIB={},DISC=[],PAGES=[],LOOK=null,ST={running:[],tog:{},mac:{},paused:false,mtg:null},ME=null;
let cur=0,ed=false,tgt=null,ws=null,tmo,backoff=1000,pendingAdd=null,np=null,npAt=0;
const dims=()=>(LOOK?LOOK.grid:'5x2').split('x').map(Number);
const count=()=>{const[c,r]=dims();return c*r};
const tst=$('toast');
function say(m,warn){tst.textContent=String(m||'');tst.classList.toggle('warn',!!warn);tst.classList.add('show');clearTimeout(tmo);tmo=setTimeout(()=>tst.classList.remove('show'),warn?(String(m).length>60?7000:3500):2200);try{navigator.vibrate&&navigator.vibrate(warn?[20,60,20]:12)}catch(e){}}
let MODE='ws',CID=null,pollRun=0;
try{if(localStorage.getItem('loadout-mode')==='poll')MODE='poll'}catch(e){}
const send=o=>{if(MODE==='poll'){if(CID)api('POST','/api/msg/'+encodeURIComponent(CID),o).catch(()=>{});return}if(ws&&ws.readyState===1)ws.send(JSON.stringify(o))};
let layoutT;function pushLayout(){clearTimeout(layoutT);layoutT=setTimeout(()=>send({t:'layout',pages:PAGES,look:LOOK}),250)}

/* ---------------- look ---------------- */
function applyTheme(){if(!LOOK)return;const t=THEMES[LOOK.theme]||THEMES.midnight,r=document.documentElement.style;
r.setProperty('--bg',t[1]);r.setProperty('--card',t[2]);r.setProperty('--ink',t[3]);r.setProperty('--mu',t[4]);r.setProperty('--track',t[5]);r.setProperty('--ac',col(LOOK.ac));r.setProperty('--kr',(+LOOK.kr||14)+'px');
document.documentElement.style.colorScheme=LOOK.theme==='light'?'light':'dark';document.querySelector('meta[name=theme-color]').content=t[1];$('cb').style.background=col(LOOK.ac)}
function applyLayout(){if(!LOOK)return;const a=$('app'),[c,r]=dims(),w=LOOK.w||{};
a.classList.toggle('side-right',LOOK.side==='right');a.classList.toggle('side-off',LOOK.side==='off');
a.classList.remove('ks-solid','ks-tinted','ks-outline');a.classList.add('ks-'+(['solid','tinted','outline'].includes(LOOK.ks)?LOOK.ks:'solid'));
const rs=document.documentElement.style;rs.setProperty('--ki',r===3?'clamp(16px,5.4vh,24px)':'clamp(20px,7.5vh,32px)');rs.setProperty('--kl',r===3||c===6?'clamp(10px,2.8vh,12px)':'clamp(11px,3.2vh,13px)');
$('wx').style.display=w.weather?'flex':'none';$('w-pomo').classList.toggle('off',w.pomo===false);$('app').classList.toggle('nopomo',w.pomo===false);$('netL1').classList.toggle('off',!w.wifi);$('netL2').classList.toggle('off',!w.ip);
const tz=(LOOK.tz||[]).filter(z=>z&&tzOk(z));
const vis={'w-net':w.wifi||w.ip,'w-temp':w.temp,'w-wc':w.wc&&tz.length,'w-np':w.np};let last=null;
Object.keys(vis).forEach(id=>{const e=$(id);e.classList.toggle('off',!vis[id]);e.classList.remove('grow');if(vis[id])last=e});if(last)last.classList.add('grow');
$('wcg').style.gridTemplateColumns='repeat('+Math.max(tz.length,1)+',minmax(0,1fr))';drawWc();buildPages()}

/* ---------------- keys ---------------- */
function keyInner(s){if(!s||!LIB[s.k])return ic('plus')+'<span class="nm">'+(ed?'Add':'')+'</span><span class="st" style="visibility:hidden"><b></b>·</span>';
const m=LIB[s.k];let icon=m.i,st='',extra='';
if(m.t==='toggle'){const on=!!ST.tog[s.k];if(s.k==='vpn'||m.i==='shield')icon=on?'shield':'shieldoff';if(m.i==='mic')icon=on?'micoff':'mic';
 const mt=m.mic&&ST.mtg&&typeof ST.mtg==='object'?String(ST.mtg.app||'').slice(0,12)+' · ':'';
 st='<span class="st" style="--sc:'+(on?(m.i==='mic'?'#F09595':'#5DCAA5'):(m.i==='mic'?'#5DCAA5':'#FAC775'))+'"><b></b>'+esc(mt+(on?m.on:m.off))+'</span>'}
if(m.t==='app'&&ST.running.includes(s.k))extra+='<i class="run" title="Running"></i>';
if(m.confirm)extra+='<span class="lock" title="Needs approval on the PC">'+ic('lock','font-size:12px')+'</span>';
if(m.t==='macro'){extra+='<span class="mtag">'+(m.steps||[]).length+' steps</span>';const r=ST.mac[s.k];if(r){st='<span class="st" style="--sc:'+(r.done?'#5DCAA5':'#FAC775')+'"><b></b>'+(r.done?'Done':(+r.i)+'/'+(+r.n)+' · '+esc(r.txt))+'</span>';extra+='<i class="prog" style="width:'+Math.round((+r.i)/(+r.n||1)*100)+'%"></i>'}}
if(!st)st='<span class="st" style="visibility:hidden" aria-hidden="true"><b></b>·</span>';
return extra+(m.img?img(m.img,icon):ic(icon))+'<span class="nm">'+esc(m.n)+'</span>'+st}
function keyColor(s){return s&&LIB[s.k]?col(s.c||LIB[s.k].c):'transparent'}
function buildPages(){const[c,r]=dims(),n=count(),el=$('pages');
el.innerHTML=PAGES.map((p,pi)=>'<div class="page" role="tabpanel" aria-label="'+esc(p.n)+'" style="grid-template-columns:repeat('+c+',minmax(0,1fr));grid-template-rows:repeat('+r+',minmax(0,1fr))">'+Array.from({length:n},(_,si)=>{const s=(p.slots||[])[si]||null;const empty=!s||!LIB[s.k];return '<button class="key'+(empty?' empty':'')+'" data-p="'+pi+'" data-s="'+si+'" style="--kc:'+keyColor(s)+'">'+keyInner(s)+'</button>'}).join('')+'</div>').join('');
cur=Math.max(0,Math.min(cur,PAGES.length-1));requestAnimationFrame(()=>{el.scrollLeft=pageX(cur)});buildTabs()}
const pageX=i=>{const pg=$('pages').children[i];return pg?pg.offsetLeft-$('pages').offsetLeft:0};
function paintKeys(){document.querySelectorAll('.key').forEach(b=>{const s=(PAGES[+b.dataset.p].slots||[])[+b.dataset.s]||null;b.innerHTML=keyInner(s)})}
function buildTabs(){$('tabs').innerHTML=PAGES.map((p,i)=>'<button class="tab'+(i===cur?' on':'')+'" role="tab" aria-selected="'+(i===cur)+'" data-i="'+i+'">'+esc(p.n)+'</button>').join('')}
function goPage(i,smooth){cur=Math.max(0,Math.min(PAGES.length-1,i));$('pages').scrollTo({left:pageX(cur),behavior:smooth?'smooth':'auto'});buildTabs()}
$('tabs').addEventListener('click',e=>{const b=e.target.closest('.tab');if(b)goPage(+b.dataset.i,true)});
let scT;$('pages').addEventListener('scroll',()=>{clearTimeout(scT);scT=setTimeout(()=>{const el=$('pages');let best=0,bd=1e9;[...el.children].forEach((p,i)=>{const d=Math.abs(pageX(i)-el.scrollLeft);if(d<bd){bd=d;best=i}});if(best!==cur){cur=best;buildTabs()}},70)});
addEventListener('keydown',e=>{if(document.querySelector('.sheet.show')||$('pair').classList.contains('show'))return;if(e.key==='ArrowRight')goPage(cur+1,true);if(e.key==='ArrowLeft')goPage(cur-1,true)});
addEventListener('resize',()=>{$('pages').scrollLeft=pageX(cur)});
$('pages').addEventListener('click',e=>{const b=e.target.closest('.key');if(!b)return;const pi=+b.dataset.p,si=+b.dataset.s,s=(PAGES[pi].slots||[])[si];
if(ed){tgt=[pi,si];openPick();return}
if(!s||!LIB[s.k]){say('Tap Edit to add a key');return}
if(ST.paused){say('Paused on the PC',true);return}
if(LIB[s.k].ev){openEv(s.k);return}
if(LIB[s.k].confirm)say('Approve on your PC…');
send({t:'press',id:s.k})});

/* ---------------- evidence capture ---------------- */
let evK=null;
function openEv(k){evK=k;$('evT').textContent=LIB[k].n||'Capture evidence';$('evNote').value='';$('evs').classList.add('show');setTimeout(()=>{try{$('evNote').focus()}catch(e){}},50)}
function closeEv(){$('evs').classList.remove('show');try{$('evNote').blur()}catch(e){}}
$('evGo').addEventListener('click',()=>{if(!evK)return;const note=$('evNote').value.slice(0,2000);closeEv();if(LIB[evK]&&LIB[evK].confirm)say('Approve on your PC…');else say('Capturing…');send({t:'press',id:evK,note});evK=null});
$('evNo').addEventListener('click',()=>{closeEv();evK=null});

/* ---------------- picker ---------------- */
function openPick(){const[pi,si]=tgt,pg=PAGES[pi];pg.slots=pg.slots||[];const s=pg.slots[si]||null,m=s&&LIB[s.k],used=pg.slots.slice(0,count()).filter(Boolean).map(x=>x.k);
$('pickT').textContent=pg.n+' · slot '+(si+1)+(m?' · '+m.n:'');
$('pickSteps').innerHTML=m&&m.t==='macro'?'<div class="sec">Steps · run in order on the PC</div><div class="steps">'+(m.steps||[]).map((t,j)=>(j?'<i>→</i>':'')+'<span>'+esc(t)+'</span>').join('')+'</div>':'';
$('kcol').innerHTML=KCOL.map(c=>'<button data-c="'+(c||'')+'" class="'+(s&&(s.c||null)===c?'sel':'')+'" style="background:'+(c||(m?col(m.c):'#444441'))+'" aria-label="'+(c?'Color '+c:'Default color')+'">'+(c?'':'<span style="color:#fff;font-size:10px;font-weight:700">A</span>')+'</button>').join('');
const grp=[['app','Apps'],['toggle','Toggles · show live state'],['act','Actions'],['macro','Multi-step']];
let html=grp.map(([t,l])=>{const ids=Object.keys(LIB).filter(k=>LIB[k].t===t);if(!ids.length)return '';return '<div class="pgrp"><span>'+l+'</span></div><div class="pg">'+ids.map(k=>{const a=LIB[k];return '<button data-k="'+esc(k)+'" class="'+(s&&k===s.k?'cur':used.includes(k)?'used':'')+'" style="background:'+col(a.c)+'">'+(a.img?img(a.img,a.i):ic(a.i))+'<span>'+esc(a.n)+'</span></button>'}).join('')+'</div>'}).join('');
if(DISC.length)html+='<div class="pgrp"><span>Found on your PC · adds it to Loadout</span></div><div class="pg">'+DISC.map(d=>'<button data-d="'+esc(d.id)+'" style="background:#444441">'+ic('app')+'<span>'+esc(d.n)+'</span></button>').join('')+'</div>';
html+='<div class="pgrp"><span>&nbsp;</span></div><button class="ghost" id="clearSlot">'+ic('trash')+'Clear this key</button>';
$('pickLib').innerHTML=html;$('pick').classList.add('show')}
$('kcol').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const[pi,si]=tgt,s=PAGES[pi].slots[si];if(!s)return;s.c=b.dataset.c||null;buildPages();openPick();pushLayout()});
$('pickLib').addEventListener('click',e=>{const[pi,si]=tgt,sl=PAGES[pi].slots;
if(e.target.closest('#clearSlot')){sl[si]=null;trim(sl);buildPages();$('pick').classList.remove('show');pushLayout();return}
const d=e.target.closest('[data-d]');if(d){pendingAdd={p:pi,s:si,id:d.dataset.d};send({t:'add_app',id:d.dataset.d});$('pick').classList.remove('show');say('Adding app…');return}
const b=e.target.closest('[data-k]');if(!b)return;const k=b.dataset.k;if(!LIB[k])return;
while(sl.length<=si)sl.push(null);
const j=sl.findIndex(x=>x&&x.k===k);if(j>=0&&j!==si){const t=sl[j];sl[j]=sl[si];sl[si]=t}else sl[si]={k,c:sl[si]?sl[si].c:null};
trim(sl);buildPages();$('pick').classList.remove('show');pushLayout();say('Slot '+(si+1)+' → '+LIB[k].n)});
function trim(sl){while(sl.length&&sl[sl.length-1]==null)sl.pop();if(sl.length>18)sl.length=18}
$('pickDone').addEventListener('click',()=>$('pick').classList.remove('show'));
$('eb').addEventListener('click',()=>{ed=!ed;$('eb').classList.toggle('on',ed);$('ebTxt').textContent=ed?'Done':'Edit';$('ebIco').innerHTML=ic(ed?'check':'edit');$('app').classList.toggle('editing',ed);paintKeys();say(ed?'Tap a key to change it · swipe for other pages':'Layout saved')});

/* ---------------- customize ---------------- */
function seg(el,opts,v0,on){el.innerHTML=opts.map(([v,l])=>'<button data-v="'+esc(v)+'" class="'+(v===v0?'sel':'')+'">'+esc(l)+'</button>').join('');el.onclick=e=>{const b=e.target.closest('button');if(b)on(b.dataset.v)}}
function buildCust(){
$('pgl').innerHTML=PAGES.map((p,i)=>'<div class="row"><input data-pi="'+i+'" maxlength="14" value="'+esc(p.n)+'" aria-label="Page '+(i+1)+' name"><span class="mu">'+(i+1)+'/'+PAGES.length+'</span>'+(PAGES.length>1?'<button class="sm red" data-del="'+i+'" aria-label="Delete page">'+ic('trash')+'</button>':'')+'</div>').join('')+(PAGES.length<6?'<button class="ghost" id="addPg">'+ic('plus')+'Add page</button>':'');
$('thm').innerHTML=Object.entries(THEMES).map(([k,t])=>'<button data-t="'+k+'" class="'+(k===LOOK.theme?'sel':'')+'" style="background:'+t[1]+';color:'+t[3]+'"><i style="background:'+t[2]+';box-shadow:inset 0 0 0 1px '+t[5]+'"></i>'+t[0]+'</button>').join('');
$('acc').innerHTML=ACC.map(c=>'<button data-c="'+c+'" class="'+(c===LOOK.ac?'sel':'')+'" style="background:'+c+'" aria-label="Accent '+c+'"></button>').join('');
seg($('kst'),[['solid','Solid'],['tinted','Tinted'],['outline','Outline']],LOOK.ks,v=>{LOOK.ks=v;upd()});
seg($('grd'),GRIDS.map(g=>[g,g.replace('x','×')]),LOOK.grid,v=>{LOOK.grid=v;upd()});
seg($('sdp'),[['left','Left'],['right','Right'],['off','Hidden']],LOOK.side,v=>{LOOK.side=v;upd()});
$('wdg').innerHTML=[['weather','Weather'],['wifi','Wi‑Fi'],['ip','Public IP / VPN'],['temp','Temps'],['wc','World clock'],['pomo','Pomodoro'],['np','Now playing']].map(([k,l])=>'<button class="tgl'+(LOOK.w[k]?' on':'')+'" data-w="'+k+'">'+l+'<b></b></button>').join('');
$('tzs').innerHTML=[0,1,2].map(i=>'<label>Zone '+(i+1)+'<select data-z="'+i+'" aria-label="World clock zone '+(i+1)+'">'+TZ.map(([v,l])=>'<option value="'+v+'"'+(v===(LOOK.tz[i]||'')?' selected':'')+'>'+l+'</option>').join('')+'</select></label>').join('');
$('krad').value=LOOK.kr;drawPset();drawScreen();send({t:'devices'})}
function drawScreen(){$('sAwake').classList.toggle('on',LOOK.awake!==false);$('sNight').classList.toggle('on',LOOK.night!==false);
 seg($('sDim'),[['0','Never'],['1','1 min'],['2','2 min'],['5','5 min'],['10','10 min']],String(LOOK.dim==null?2:LOOK.dim),v=>{LOOK.dim=+v;drawScreen();pushLayout()});
 const wlOk='wakeLock' in navigator;$('sAwake').title=wlOk?'':'This browser cannot keep the screen on'}
$('sAwake').addEventListener('click',()=>{LOOK.awake=!(LOOK.awake!==false);drawScreen();pushLayout();if(LOOK.awake)wake();else unwake();if(LOOK.awake&&!('wakeLock' in navigator))say('This browser can’t keep the screen on',true)});
$('sNight').addEventListener('click',()=>{LOOK.night=!(LOOK.night!==false);drawScreen();pushLayout();idleTick()});
function drawPset(){const c=(PO&&PO.cfg)||{focus:25,short:5,long:15,rounds:4,auto:false};
 const opt=(k,vals,lbl,unit,fmtv)=>{if(!vals.includes(+c[k]))vals=vals.concat([+c[k]]).sort((a,b)=>a-b);return '<label>'+lbl+'<select data-p="'+k+'">'+vals.map(v=>'<option value="'+v+'"'+(v===+c[k]?' selected':'')+'>'+(fmtv?fmtv(v):v+' '+unit)+'</option>').join('')+'</select></label>'};
 const fm=v=>v<60?v+' min':v%60?Math.floor(v/60)+' h '+(v%60)+' min':(v/60)+(v===60?' hr':' hrs');
 $('pset').innerHTML=opt('focus',[25,30,60,120],'Focus','min',fm)+opt('short',[3,5,10,15],'Short','min')+opt('long',[10,15,20,30],'Long','min')+opt('rounds',[2,3,4,5,6],'Long after','rounds');
 $('pAuto').classList.toggle('on',!!c.auto)}
function pCfg(){const c=Object.assign({},(PO&&PO.cfg)||{});$('pset').querySelectorAll('select').forEach(x=>c[x.dataset.p]=+x.value);c.auto=$('pAuto').classList.contains('on');return c}
$('pset').addEventListener('change',()=>send({t:'pomo',cmd:'set',cfg:pCfg()}));
$('pAuto').addEventListener('click',()=>{$('pAuto').classList.toggle('on');send({t:'pomo',cmd:'set',cfg:pCfg()})});
function drawDevs(list){$('devs').innerHTML=(list||[]).map(d=>'<div class="row"><span style="display:flex;color:var(--mu)">'+ic('phone')+'</span><span style="flex:1;min-width:0"><span class="v">'+esc(d.name)+'</span> <span class="mu">· '+(d.me?'this phone':'seen '+esc(String(d.seen).replace('T',' ').slice(0,16)))+'</span></span>'+(d.me?'<button class="sm red" id="unpair">Unpair</button>':'')+'</div>').join('')}
$('devs').addEventListener('click',e=>{if(e.target.closest('#unpair'))api('POST','/api/logout').then(()=>{pollRun++;CID=null;try{ws&&ws.close()}catch(x){}showPair();say('This phone was unpaired')})});
$('pgl').addEventListener('input',e=>{const t=e.target;if(t.dataset.pi===undefined)return;PAGES[+t.dataset.pi].n=t.value.trim().slice(0,14)||'Page '+(+t.dataset.pi+1);buildTabs();pushLayout()});
$('pgl').addEventListener('click',e=>{const d=e.target.closest('[data-del]');if(d){const i=+d.dataset.del,nm=PAGES[i].n;PAGES.splice(i,1);if(cur>=PAGES.length)cur=PAGES.length-1;upd();say('Page "'+nm+'" deleted');return}
if(e.target.closest('#addPg')){PAGES.push({n:'Page '+(PAGES.length+1),slots:[]});upd();cur=PAGES.length-1;requestAnimationFrame(()=>goPage(cur));say('Page added · tap Edit to fill it')}});
$('thm').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;LOOK.theme=b.dataset.t;upd()});
$('acc').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;LOOK.ac=b.dataset.c;upd()});
$('wdg').addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const k=b.dataset.w;LOOK.w[k]=!LOOK.w[k];upd()});
$('tzs').addEventListener('change',e=>{const s=e.target.closest('select');if(!s)return;LOOK.tz[+s.dataset.z]=s.value;applyLayout();pushLayout()});
$('krad').addEventListener('input',e=>{LOOK.kr=+e.target.value;applyTheme();pushLayout()});
function upd(){applyTheme();applyLayout();buildCust();pushLayout()}
$('cz').addEventListener('click',()=>{if(ed)$('eb').click();buildCust();$('cust').classList.add('show')});
$('custDone').addEventListener('click',()=>{$('cust').classList.remove('show');say('Settings saved on your PC')});
$('evs').addEventListener('click',e=>{if(e.target.id==='evs'){closeEv();evK=null}});
['pick','cust'].forEach(id=>$(id).addEventListener('click',e=>{if(e.target.id===id)$(id).classList.remove('show')}));

/* ---------------- widgets ---------------- */
const fmt=s=>{s=Math.max(0,Math.floor(+s||0));return s>=3600?Math.floor(s/3600)+':'+String(Math.floor(s/60)%60).padStart(2,'0')+':'+String(s%60).padStart(2,'0'):Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
function drawState(){const sys=ST.sys||{},net=ST.net||{},w=ST.weather;
$('ct').textContent=sys.cpu_t!=null?sys.cpu_t+'°':'–';$('gt').textContent=sys.gpu_t!=null?sys.gpu_t+'°':'–';$('rm').textContent=sys.ram!=null?sys.ram+'%':'–';
$('cb').style.width=Math.max(0,Math.min(100,+sys.cpu||0))+'%';
$('dk').textContent=sys.disk!=null?(+sys.disk)+'%':'–';$('df').textContent=sys.disk_free!=null?(+sys.disk_free)+' GB':'–';
$('dk').style.color=sys.disk>=90?'#F09595':'';
const hasB=sys.bat!=null;$('btW').classList.toggle('off',!hasB);
if(hasB){$('bt').textContent=(+sys.bat)+'%'+(sys.plug?' ⚡':'');$('bt').style.color=!sys.plug&&sys.bat<=20?'#F09595':'';
 $('btW').title=sys.bat_left?Math.floor(sys.bat_left/3600)+'h '+Math.floor(sys.bat_left%3600/60)+'m left':''}
$('ssid').textContent=net.ssid||'Network';$('sig').textContent=[net.signal,net.lat!=null?net.lat+' ms':null].filter(Boolean).join(' · ');
$('pip').textContent=net.ip||'–';$('pcc').textContent=[net.cc,net.org].filter(Boolean).join(' · ');
const vb=$('vb');vb.className='bdg '+(net.leak?'leak':net.vpn?'good':'bad');vb.innerHTML='<b></b>'+(net.leak?'Leak?':net.vpn?'VPN up':'No VPN');vb.title=net.vpn_if?'Tunnel: '+String(net.vpn_if):'';
$('netIco').innerHTML=ic(net.vpn?'shield':'wifi');$('netIco').style.color=net.leak?'#E24B4A':net.vpn?'#5DCAA5':'var(--ac)';
if(w){$('wIco').innerHTML=ic(w.icon);$('wT').textContent=w.t+'°';$('wL').textContent=w.label||''}
$('cdot').className='cdot'+(ST.paused?' paused':'');
np=ST.np;npAt=Date.now();drawNp();paintKeys()}
let artShown=null;
function drawArt(k,fallback){const a=$('art');if(KEY16.test(k||'')){$('w-np').classList.add('hasart');if(artShown!==k){artShown=k;a.innerHTML='<img src="/art/'+k+'" alt="">';a.style.background='var(--track)'}return true}
 $('w-np').classList.remove('hasart');artShown=null;a.innerHTML=fallback;return false}
function drawNp(){if(!np){$('ti').textContent='Nothing playing';$('ar').textContent='';drawArt(null,ic('music'));$('art').style.background='var(--track)';$('cu').textContent='0:00';$('du').textContent='0:00';$('pbar').style.width='0%';$('pl').innerHTML=ic('play');return}
const app=String(np.app||''),yt=/youtube|chrome|edge|firefox|safari/i.test(app);
$('ti').textContent=np.title;$('ar').textContent=[np.artist,app].filter(Boolean).join(' · ');
if(!drawArt(np.art,ic(yt?'tv':'music'))){$('art').style.background=yt?'#A32D2D':'#3B6D11';$('art').style.color=yt?'#F7C1C1':'#C0DD97'}
const pos=np.playing?Math.min(np.dur||1e9,(+np.pos||0)+(Date.now()-npAt)/1000):(+np.pos||0);
$('cu').textContent=fmt(pos);$('du').textContent=fmt(np.dur);$('pbar').style.width=(np.dur?Math.min(100,pos/np.dur*100):0).toFixed(1)+'%';$('pl').innerHTML=ic(np.playing?'pause':'play')}
let srcI=0;
$('sw').addEventListener('click',()=>{const s=(np&&np.sources)||[];if(s.length<2){say('Only one player is active');return}srcI=(srcI+1)%s.length;send({t:'media',cmd:'toggle',src:s[srcI]});say('Source → '+s[srcI])});
$('pl').addEventListener('click',()=>send({t:'media',cmd:'toggle'}));
$('pv').addEventListener('click',()=>send({t:'media',cmd:'prev'}));
$('nx').addEventListener('click',()=>send({t:'media',cmd:'next'}));
$('vo').addEventListener('click',()=>send({t:'media',cmd:'mute'}));
function offH(z,d){const a=new Date(d.toLocaleString('en-US',{timeZone:z})),b=new Date(d.toLocaleString('en-US'));return Math.round((a-b)/9e5)/4}
function drawWc(){if(!LOOK)return;const d=new Date();$('wcg').innerHTML=(LOOK.tz||[]).filter(z=>z&&tzOk(z)).map(z=>{
const t=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false,timeZone:z}),h=+d.toLocaleString('en-US',{hour:'numeric',hour12:false,timeZone:z})%24,o=offH(z,d),day=h>=6&&h<18;
const zd=d.toLocaleDateString('en-CA',{timeZone:z}),ld=d.toLocaleDateString('en-CA'),dd=zd>ld?1:zd<ld?-1:0;
const os=(o===0?'same':(o>0?'+':'−')+Math.abs(o)+'h')+(dd>0?' · tmrw':dd<0?' · yday':'');
return '<div class="wcz"><span class="mu">'+esc(tzName(z))+'</span><span class="t"><span class="v">'+esc(t)+'</span>'+ic(day?'sun':'moon','color:'+(day?'#EF9F27':'#85B7EB'))+'</span><span class="mu" style="font-size:11px">'+os+'</span></div>'}).join('')}
function tick(){const d=new Date(),t=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false});$('tm').textContent=t;$('mini').textContent=t;$('dt').textContent=d.toLocaleDateString([],{weekday:'short',month:'short',day:'numeric'});if(d.getSeconds()===0)drawWc();if(np&&np.playing)drawNp()}
setInterval(tick,1000);tick();

/* ---------------- pomodoro (timer runs on the PC; phone shows it) ---------------- */
const PH={focus:['Focus','#E24B4A'],short:['Short break','#1D9E75'],long:['Long break','#378ADD']};
let PO=null,poAt=0,poEv=null;
const poLeft=()=>!PO?0:PO.run?Math.max(0,(+PO.left||0)-(Date.now()-poAt)/1000):(+PO.left||0);
function poDraw(){if(!PO||!PH[PO.phase])return;const left=poLeft(),tot=+PO.total||1,c=PH[PO.phase][1];
 document.documentElement.style.setProperty('--pc',c);
 const secs=Math.ceil(left),t=fmt(secs),lg=secs>=3600;
 $('pTime').textContent=t;$('pChipT').textContent=t;$('pTime').classList.toggle('long',lg);$('pChip').classList.toggle('long',lg);
 $('pLbl').textContent=PH[PO.phase][0]+(PO.phase==='focus'?' · '+(+PO.round)+' of '+(+PO.rounds):'')+(!PO.run&&left<tot-0.5?' · paused':'');
 $('pRing').style.strokeDashoffset=(94.25*(1-Math.min(1,left/tot))).toFixed(2);
 $('pGo').innerHTML=ic(PO.run?'pause':'play');
 const active=PO.run||left<tot-0.5;$('pChip').classList.toggle('show',active);$('pChip').classList.toggle('paused',!PO.run)}
setInterval(()=>{if(PO&&PO.run)poDraw()},250);
const poCmd=c=>send({t:'pomo',cmd:c});
$('pGo').addEventListener('click',()=>poCmd(PO&&PO.run?'pause':'start'));
$('pChip').addEventListener('click',()=>poCmd(PO&&PO.run?'pause':'start'));
$('pSkip').addEventListener('click',()=>{poCmd('skip');say('Skipped')});
$('pReset').addEventListener('click',()=>{poCmd('reset');say('Pomodoro reset')});
$('pSkip').innerHTML=ic('skipf');$('pReset').innerHTML=ic('reset');$('pGo').innerHTML=ic('play');
function poDone(e){poEv=e;lastTouch=Date.now();hideDim();const brk=e.phase!=='focus',mins=+e.mins||0;
 $('pdSub').textContent=e.was==='focus'?'Focus '+(+e.done_round)+' of '+(+e.rounds)+' done':'Break over';
 $('pdTitle').textContent=brk?'Time for a '+mins+'-minute '+(e.phase==='long'?'long ':'')+'break':'Ready for focus '+(+e.round)+' of '+(+e.rounds)+'?';
 $('pdGo').textContent=e.auto?'OK':(brk?'Start break':'Start focus');
 $('pdMore').textContent=e.was==='focus'?'+5 min focus':'+5 min break';
 $('pdSkip').textContent=brk?'Skip break':'Not now';
 document.documentElement.style.setProperty('--pc',(PH[e.phase]||PH.focus)[1]);
 $('pDone').classList.add('show');
 try{navigator.vibrate&&navigator.vibrate([200,100,200,100,400])}catch(x){}
 if(e.auto)setTimeout(()=>$('pDone').classList.remove('show'),5000)}
$('pdGo').addEventListener('click',()=>{$('pDone').classList.remove('show');if(!(poEv&&poEv.auto))poCmd('start')});
$('pdMore').addEventListener('click',()=>{$('pDone').classList.remove('show');poCmd('more')});
$('pdSkip').addEventListener('click',()=>{$('pDone').classList.remove('show');if(poEv&&poEv.phase!=='focus'){if(poEv.auto)poCmd('pause');poCmd('skip')}});

/* ---------------- connection ---------------- */
function api(method,path,body){return fetch(path,{method,credentials:'same-origin',cache:'no-store',headers:Object.assign({'X-Loadout':'1'},body?{'Content-Type':'application/json'}:{}),body:body?JSON.stringify(body):undefined})}
function overlay(on,t,s){$('ovl').classList.toggle('show',!!on);if(t)$('ovlT').textContent=t;$('ovlS').textContent=s||''}
async function boot(){overlay(true,'Connecting to your PC…');
 try{const ctl=new AbortController(),to=setTimeout(()=>ctl.abort(),8000);const r=await fetch('/api/session',{credentials:'same-origin',cache:'no-store',headers:{'X-Loadout':'1'},signal:ctl.signal});clearTimeout(to);const j=await r.json();$('fp').textContent='Certificate fingerprint (compare with the PC window): '+String(j.fp||'');if(!j.paired){overlay(false);showPair();return}}
 catch(e){overlay(true,'Can’t reach your PC','Check that Loadout is running and you are on the same Wi‑Fi. Retrying…');setTimeout(boot,4000);return}
 connect()}
/* Live connection: WebSocket first; if the browser refuses it (iOS Safari often does with a self-made
   certificate) fall back to HTTPS polling, which uses the same cookie, origin checks and rate limits. */
let wsFails=0;
function connect(){if(MODE==='poll'){startPoll();return}
 let opened=false,t;
 try{ws=new WebSocket('wss://'+location.host+'/ws')}catch(e){wsFail();return}
 t=setTimeout(()=>{if(!opened){try{ws.onclose=null;ws.close()}catch(e){}ws=null;wsFail()}},5000);
 ws.onopen=()=>{opened=true;clearTimeout(t);backoff=1000;wsFails=0;overlay(false)};
 ws.onmessage=ev=>{let d;try{d=JSON.parse(ev.data)}catch(e){return}if(!d||typeof d!=='object')return;onMsg(d)};
 ws.onclose=ev=>{clearTimeout(t);ws=null;if(ev.code===4001){showPair();say('This phone was unpaired on the PC',true);return}
  if(!opened){wsFail();return}retry()}}
function wsFail(){wsFails++;MODE='poll';try{localStorage.setItem('loadout-mode','poll')}catch(e){}overlay(true,'Connecting to your PC…','Using compatibility mode');startPoll()}
async function startPoll(){const run=++pollRun;let r;
 try{r=await api('POST','/api/poll/start')}catch(e){netDown();return}
 if(r.status===401){showPair();return}
 if(!r.ok){overlay(true,'Your PC refused the connection','Status '+r.status+'. Try again in a moment.');setTimeout(()=>{if(run===pollRun)startPoll()},4000);return}
 CID=(await r.json()).cid;backoff=1000;overlay(false);
 while(run===pollRun){let res;
  try{res=await api('GET','/api/poll/'+encodeURIComponent(CID))}catch(e){netDown();return}
  if(res.status===401){showPair();say('This phone was unpaired on the PC',true);return}
  if(res.status===410){if(run===pollRun)startPoll();return}
  if(!res.ok){await new Promise(z=>setTimeout(z,2000));continue}
  const j=await res.json();(j.msgs||[]).forEach(m=>{if(m&&typeof m==='object')onMsg(m)});
  if(j.closed){if(run===pollRun)setTimeout(startPoll,1000);return}}}
function netDown(){pollRun++;overlay(true,'Can’t reach your PC','Check that Loadout is running and shows “Running”, and that this phone is on the same Wi‑Fi. Retrying…');setTimeout(boot,backoff);backoff=Math.min(backoff*2,15000)}
function retry(){overlay(true,'Reconnecting…','Your PC may be asleep, paused on an untrusted network, or Loadout is stopped.');setTimeout(boot,backoff);backoff=Math.min(backoff*2,15000)}
function onMsg(d){switch(d.t){
 case 'hello':ME=d.device;$('buildInfo').textContent='Loadout build '+String(d.build||'dev')+(d.upd&&d.upd.v?' · update '+String(d.upd.v).slice(0,32)+' ready on the PC':'');LIB=d.lib&&typeof d.lib==='object'?d.lib:{};DISC=Array.isArray(d.disc)?d.disc:[];PAGES=Array.isArray(d.pages)?d.pages:[];LOOK=d.look;ST.paused=!!d.paused;
  if(pendingAdd&&LIB[pendingAdd.id]){const sl=PAGES[pendingAdd.p].slots=PAGES[pendingAdd.p].slots||[];while(sl.length<=pendingAdd.s)sl.push(null);sl[pendingAdd.s]={k:pendingAdd.id,c:null};trim(sl);pendingAdd=null;pushLayout();say('App added')}
  applyTheme();applyLayout();wake();break;
 case 'layout':PAGES=Array.isArray(d.pages)?d.pages:PAGES;LOOK=d.look||LOOK;applyTheme();applyLayout();if($('cust').classList.contains('show'))drawScreen();break;
 case 'state':ST=Object.assign(ST,{sys:d.sys,net:d.net,weather:d.weather,np:d.np,running:Array.isArray(d.running)?d.running:[],tog:d.tog||{},mac:d.mac||{},paused:!!d.paused,mtg:d.mtg&&typeof d.mtg==='object'?d.mtg:null});
  if(d.pomo&&typeof d.pomo==='object'){const first=!PO;PO=d.pomo;poAt=Date.now();poDraw();if(first&&$('cust').classList.contains('show'))drawPset()}
  drawState();break;
 case 'pomo_done':poDone(d);break;
 case 'toast':say(d.m,d.warn);break;
 case 'err':say(d.m,true);break;
 case 'devices':drawDevs(d.list);break;
 case 'revoked':pollRun++;CID=null;showPair();say('This phone was unpaired on the PC',true);break}}

/* ---------------- pairing ---------------- */
let code='',pollT=null;
function drawCells(){$('cells').innerHTML=[0,1,2,3,4,5].map(i=>'<div class="'+(i===code.length?'cur':'')+'">'+esc(code[i]||'')+'</div>').join('')}
$('kp').innerHTML=['1','2','3','4','5','6','7','8','9','clr','0','del'].map(k=>k==='clr'?'<button class="fn" data-k="clr">Clear</button>':k==='del'?'<button class="fn" data-k="del" aria-label="Delete digit">'+ic('back','font-size:20px')+'</button>':'<button data-k="'+k+'">'+k+'</button>').join('');
function pmsg(t,bad){$('pmsg').textContent=t;$('pmsg').classList.toggle('bad',!!bad)}
function devName(){const u=navigator.userAgent;return /iPhone/.test(u)?'iPhone':/iPad/.test(u)?'iPad':/Android/.test(u)?'Android phone':'Phone'}
function keyIn(k){if(pollT)return;if(k==='clr')code='';else if(k==='del')code=code.slice(0,-1);else if(code.length<6)code+=k;drawCells();if(code.length===6)setTimeout(submit,120)}
async function submit(){const c=code;code='';drawCells();pmsg('Checking…');
 let r,j;try{r=await api('POST','/api/pair',{code:c,name:devName()});j=await r.json()}catch(e){pmsg('Can’t reach your PC',true);return}
 if(j.pending){pmsg('Approve this phone in the Loadout window on your PC');poll(j.pending);return}
 $('cells').classList.remove('err');void $('cells').offsetWidth;$('cells').classList.add('err');
 pmsg(j.retry_after?String(j.error)+' · wait '+(+j.retry_after)+'s':String(j.error||'Code doesn’t match')+(j.tries_left!=null?' · '+(+j.tries_left)+' tries left':''),true)}
function poll(pid){let n=0;pollT=setInterval(async()=>{n++;let j;try{j=await (await api('GET','/api/pair/'+encodeURIComponent(pid))).json()}catch(e){return}
 if(j.state==='approved'){clearInterval(pollT);pollT=null;$('pair').classList.remove('show');say('Paired · this phone is now trusted');boot()}
 else if(j.state==='denied'||j.state==='expired'||n>90){clearInterval(pollT);pollT=null;pmsg(j.state==='denied'?'Declined on the PC':'Request expired · try again',true)}},1000)}
$('kp').addEventListener('click',e=>{const b=e.target.closest('button');if(b)keyIn(b.dataset.k)});
addEventListener('keydown',e=>{if(!$('pair').classList.contains('show'))return;if(/^\d$/.test(e.key))keyIn(e.key);else if(e.key==='Backspace')keyIn('del')});
function showPair(){pollRun++;CID=null;code='';drawCells();pmsg('The code changes every 60 seconds');overlay(false);$('pair').classList.add('show')}

/* ---------------- keep awake + idle / night dim ---------------- */
let WL=null,lastTouch=Date.now(),dimOn=false,shiftAt=0;
async function wake(){if(!LOOK||LOOK.awake===false||WL||document.visibilityState!=='visible'||!('wakeLock' in navigator))return;
 try{WL=await navigator.wakeLock.request('screen');WL.addEventListener('release',()=>{WL=null})}catch(e){WL=null}}
function unwake(){const w=WL;WL=null;if(w)w.release().catch(()=>{})}
document.addEventListener('visibilitychange',()=>{if(document.visibilityState==='visible'){lastTouch=Date.now();wake()}});
addEventListener('pointerdown',()=>{lastTouch=Date.now();wake()},true);
addEventListener('keydown',()=>{lastTouch=Date.now()},true);
const isNight=()=>{const h=new Date().getHours();return h>=22||h<6};
const busy=()=>!!document.querySelector('.sheet.show')||$('pair').classList.contains('show')||$('ovl').classList.contains('show')||$('pDone').classList.contains('show')||ed;
function showDim(){dimOn=true;$('dimOv').classList.add('show');drawDim()}
function hideDim(){if(!dimOn)return;dimOn=false;$('dimOv').classList.remove('show')}
function drawDim(){const d=new Date();$('dClk').textContent=d.toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',hour12:false});
 $('dDt').textContent=d.toLocaleDateString([],{weekday:'long',month:'short',day:'numeric'});
 const act=PO&&PH[PO.phase]&&(PO.run||poLeft()<(+PO.total||0)-0.5);$('dPo').textContent=act?PH[PO.phase][0]+' · '+fmt(Math.ceil(poLeft())):'';
 $('dNp').textContent=np&&np.playing?String(np.title||'').slice(0,80):'';
 if(Date.now()-shiftAt>60000){shiftAt=Date.now();$('dBox').style.transform='translate('+(Math.round(Math.random()*24)-12)+'px,'+(Math.round(Math.random()*16)-8)+'px)'}}
function idleTick(){if(!LOOK)return;const n=LOOK.night!==false&&isNight();document.body.classList.toggle('night',n);
 const mins=+LOOK.dim||0;if(dimOn){drawDim();return}
 if(mins&&!busy()&&Date.now()-lastTouch>mins*60000*(n?0.5:1))showDim()}
setInterval(idleTick,1000);
$('dimOv').addEventListener('click',e=>{e.preventDefault();e.stopPropagation();lastTouch=Date.now();hideDim()});

boot();
}
