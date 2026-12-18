// =====================================================================
// MOTEUR DE SÉRIE PUBWEK : une bibliothèque de scènes réutilisables.
// Un épisode = window.EP = {series, ep, total, color, scenes:[{type, t0, t1, ...}]}
// Pensé « sans le son d'abord » : tout le message passe par le texte à l'écran.
// =====================================================================
const EPD=window.EP;
const IC={
 video:'<rect x="2" y="5" width="20" height="14" rx="3" fill="currentColor"/><path d="M10 9l5 3-5 3z" fill="#fff"/>',
 images:'<rect x="2" y="2" width="9" height="9" rx="2" fill="currentColor"/><rect x="13" y="2" width="9" height="9" rx="2" fill="currentColor"/><rect x="2" y="13" width="9" height="9" rx="2" fill="currentColor"/><rect x="13" y="13" width="9" height="9" rx="2" fill="currentColor"/>',
 text:'<rect x="2" y="2" width="20" height="20" rx="4" fill="currentColor"/><path d="M7 8h10M12 8v9" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>',
 check:'<circle cx="12" cy="12" r="11" fill="#16A34A"/><path d="M7 12.5l3.2 3.2L17 9" stroke="#fff" stroke-width="2.6" fill="none" stroke-linecap="round"/>',
 cross:'<circle cx="12" cy="12" r="11" fill="#DC2626"/><path d="M8 8l8 8M16 8l-8 8" stroke="#fff" stroke-width="2.6" stroke-linecap="round"/>',
 shield:'<path d="M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z" fill="#066FA7"/><path d="M8 12l3 3 5-6" stroke="#fff" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round"/>',
 eye:'<path d="M12 5C6 5 2 12 2 12s4 7 10 7 10-7 10-7-4-7-10-7z" fill="none" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="12" r="3.4" fill="currentColor"/>',
 bell:'<path d="M6 16V11a6 6 0 0112 0v5l2 2H4z" fill="currentColor"/><path d="M10 20a2 2 0 004 0" stroke="currentColor" stroke-width="2" fill="none"/>',
 lock:'<rect x="5" y="10" width="14" height="10" rx="2" fill="currentColor"/><path d="M8 10V7a4 4 0 018 0v3" stroke="currentColor" stroke-width="2.4" fill="none"/>',
 trophy:'<path d="M7 3h10v4a5 5 0 01-10 0z" fill="#FBBF24"/><path d="M7 5H4v1.5A3.5 3.5 0 007.3 10M17 5h3v1.5A3.5 3.5 0 0116.7 10" stroke="#FBBF24" stroke-width="1.6" fill="none"/><rect x="10.5" y="12" width="3" height="4" fill="#D97706"/><rect x="7.5" y="16" width="9" height="3" rx="1" fill="#FBBF24"/>',
 pin:'<path d="M12 2a7 7 0 00-7 7c0 5 7 13 7 13s7-8 7-13a7 7 0 00-7-7z" fill="#DC2626"/><circle cx="12" cy="9" r="2.6" fill="#fff"/>',
 money:'<rect x="2" y="6" width="20" height="12" rx="2" fill="#16A34A"/><circle cx="12" cy="12" r="3.2" fill="#fff"/><circle cx="12" cy="12" r="1.4" fill="#16A34A"/>',
 clock:'<circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" stroke-width="2.2"/><path d="M12 7v5l3 3" stroke="currentColor" stroke-width="2.2" fill="none" stroke-linecap="round"/>',
 chat:'<path d="M12 2a10 10 0 00-8.6 15.1L2 22l5-1.3A10 10 0 1012 2z" fill="#25D366"/>',
 store:'<path d="M3 9l1.5-5h15L21 9M3 9v11h18V9M3 9h18M9 20v-6h6v6" stroke="currentColor" stroke-width="2" fill="none" stroke-linejoin="round"/>',
 phone:'<rect x="6" y="2" width="12" height="20" rx="3" stroke="currentColor" stroke-width="2" fill="none"/><circle cx="12" cy="18" r="1.3" fill="currentColor"/>',
 flyer:'<rect x="5" y="3" width="14" height="18" rx="2" fill="#F59E0B"/><path d="M8 8h8M8 12h8M8 16h5" stroke="#fff" stroke-width="2" stroke-linecap="round"/>',
 chart:'<rect x="3" y="14" width="4" height="7" rx="1" fill="currentColor"/><rect x="10" y="9" width="4" height="12" rx="1" fill="currentColor"/><rect x="17" y="4" width="4" height="17" rx="1" fill="currentColor"/>',
};
const ico=(k,s=60,col='#066FA7')=>`<svg width="${s}" height="${s}" viewBox="0 0 24 24" style="flex:none;color:${col}">${IC[k]||''}</svg>`;
const PICS=['img_burger.jpg','img_adjara.jpg','img_jus.jpg','img_lea.jpg','img_tech.jpg','img_beaute.jpg','img_electro.jpg','img_wheke.jpg','img_plomb.jpg'];
const BG={blue:'bg bg-blue',dark:'bg bg-dark',night:'bg bg-night',warm:'bg bg-warm'};
function bgHTML(b,id){
  if(!b)b='blue';
  if(b==='gold')return `<div class="bg" style="background:radial-gradient(100% 70% at 50% 20%,#7C4A03 0%,#3B2402 40%,#0B0A08 100%)"></div><div id="${id}_rays" style="position:absolute;left:540px;top:620px;width:1800px;height:1800px;margin:-900px 0 0 -900px;background:repeating-conic-gradient(from 0deg,rgba(251,191,36,.10) 0deg 10deg,rgba(251,191,36,0) 10deg 20deg);border-radius:50%"></div>`;
  if(b==='red')return `<div class="bg" style="background:radial-gradient(110% 70% at 50% 35%,#B91C1C 0%,#5B0E0E 45%,#160404 100%)"></div><div class="dots"></div>`;
  if(b==='feed')return `<div class="bg bg-dark"></div><div id="${id}_feed" style="position:absolute;left:90px;top:0;width:900px;display:flex;flex-direction:column;gap:30px">${Array.from({length:14},(_,i)=>`<div style="position:relative;height:560px;border-radius:34px;overflow:hidden;background:#111"><img src="${PICS[i%9]}" style="width:100%;height:100%;object-fit:cover"><div style="position:absolute;left:24px;bottom:20px;display:flex;align-items:center;gap:10px;color:#fff;font:700 34px Inter;text-shadow:0 2px 8px #000">${ico('eye',40,'#fff')}${(120+i*37)%400}</div></div>`).join('')}</div><div style="position:absolute;inset:0;background:rgba(5,11,20,.55)"></div>`;
  if(b==='wall')return `<div class="bg" style="background:#050B14"></div><div id="${id}_wall" style="position:absolute;inset:0;display:grid;grid-template-columns:repeat(3,360px);grid-auto-rows:640px">${PICS.map(p=>`<div style="overflow:hidden"><img src="${p}" style="width:100%;height:100%;object-fit:cover"></div>`).join('')}</div><div style="position:absolute;inset:0;background:linear-gradient(180deg,rgba(8,72,110,.65),rgba(5,20,40,.9) 45%,rgba(5,11,20,.95))"></div>`;
  if(b.startsWith('clip:')){const [f,st]=b.slice(5).split('@');return `<div class="bg" style="background:#000"></div><video class="vid" id="${id}_v" src="${f}" muted preload="auto" data-st="${st||0}"></video><div class="shade"></div><div class="shadeb" style="height:700px"></div>`;}
  return `<div class="${BG[b]||BG.blue}"></div><div class="dots"></div>`;
}
const T_STROKE='-webkit-text-stroke:12px #050B14;paint-order:stroke fill';
function titleHTML(id,s){
  if(s.badge) return `<div class="steptitle" id="${id}_tt" style="z-index:7"><div class="row"><div class="badge">${s.badge}</div><h1>${s.title}</h1></div></div>`;
  return s.title?`<div class="title" id="${id}_tt" style="top:${s.titleTop||190}px;font-size:${s.titleSize||80}px;text-align:${s.titleAlign||'left'};z-index:7;${T_STROKE};opacity:0">${s.title}</div>`:'';
}
function chipsHTML(id,s){
  if(!s.chips)return '';
  return `<div style="position:absolute;left:60px;right:60px;top:${s.chipsTop||430}px;display:flex;gap:16px;flex-wrap:wrap;justify-content:${s.chipsJustify||'flex-start'};z-index:9">${s.chips.map((c,i)=>`<div class="chip" id="${id}_c${i}" style="position:relative;display:flex;align-items:center;gap:12px;font-size:${c.size||32}px;padding:14px 22px;opacity:0;${c.bg?`background:${c.bg};`:''}${c.color?`color:${c.color};`:''}">${c.icon?ico(c.icon,40,c.iconColor||'#066FA7'):''}<span>${c.html}</span></div>`).join('')}</div>`;
}
function phoneHTML(id,s,inner){
  return `<div class="phone" id="${id}_ph" style="top:${s.top||620}px"><div class="island"></div><div class="screen" id="${id}_scr" ${s.dark?'style="background:#000"':''}>${inner}</div></div>`;
}
// ---------------------------------------------------------------- gabarits
const TPL={
 punch:(id,s)=>`${bgHTML(s.bg||'dark',id)}
  ${(s.lines||[]).map((l,i)=>`<div class="title" id="${id}_l${i}" style="top:${l.top||200}px;font-size:${l.size||84}px;text-align:${l.align||'left'};opacity:0;z-index:10;${T_STROKE}">${l.html}</div>`).join('')}
  <div id="${id}_w" style="position:absolute;left:0;right:0;top:${s.wordTop||640}px;text-align:center;z-index:12">${s.sign?`<div style="display:inline-flex;align-items:center;justify-content:center;width:520px;height:520px;border-radius:50%;background:${s.signBg||'#DC2626'};border:18px solid #fff;box-shadow:0 30px 90px rgba(0,0,0,.6);flex-direction:column;color:#fff"><div style="font:800 ${s.wordSize||150}px/1 'Plus Jakarta Sans';letter-spacing:-4px">${s.word}</div></div>`:`<div style="font:800 ${s.wordSize||200}px/0.95 'Plus Jakarta Sans';letter-spacing:-7px;color:${s.wordColor||'#FBBF24'};text-shadow:0 14px 50px rgba(0,0,0,.7)">${s.word}</div>`}</div>
  ${s.stamp?`<div id="${id}_st" style="position:absolute;left:540px;top:${s.stamp.top||1080}px;width:${s.stamp.d||440}px;height:${s.stamp.d||440}px;margin:-${(s.stamp.d||440)/2}px 0 0 -${(s.stamp.d||440)/2}px;border-radius:50%;background:${s.stamp.bg||'#DC2626'};color:${s.stamp.color||'#fff'};border:14px solid #fff;display:flex;flex-direction:column;align-items:center;justify-content:center;box-shadow:0 30px 80px rgba(0,0,0,.55);opacity:0;z-index:11;text-align:center">${s.stamp.html}</div>`:''}
  ${s.pill?`<div id="${id}_p" style="position:absolute;left:70px;right:70px;top:${s.pill.top||1140}px;text-align:center;opacity:0;z-index:11"><span class="pill" style="background:${s.pill.bg||'#FBBF24'};color:${s.pill.color||'#0F172A'};font-size:${s.pill.size||50}px;padding:16px 32px">${s.pill.html}</span>${s.pill.sub?`<div style="font:700 40px Inter;margin-top:18px;color:#fff;text-shadow:0 3px 12px #000">${s.pill.sub}</div>`:''}</div>`:''}`,
 clip:(id,s)=>`${bgHTML('clip:'+s.clip,id)}${titleHTML(id,s)}${chipsHTML(id,s)}
  ${s.pill?`<div id="${id}_p" style="position:absolute;left:70px;right:70px;top:${s.pill.top||430}px;opacity:0;z-index:9;text-align:${s.pill.align||'left'}"><span class="pill" style="background:${s.pill.bg||'#FBBF24'};color:${s.pill.color||'#0F172A'};font-size:${s.pill.size||52}px;padding:14px 30px">${s.pill.html}</span></div>`:''}
  ${(s.items||[]).map((it,i)=>`<div class="chip" id="${id}_i${i}" style="left:70px;right:70px;top:${it.top}px;opacity:0;z-index:9;display:flex;align-items:center;gap:22px;font-size:${it.size||46}px;padding:22px 28px">${ico(it.icon||'check',70)}<span>${it.html}</span></div>`).join('')}`,
 phone:(id,s)=>`${bgHTML(s.bg||'blue',id)}${titleHTML(id,s)}${chipsHTML(id,s)}
  ${phoneHTML(id,s,`<div class="sbar"><span>${s.time||'09:02'}</span></div><div class="shot">${s.shots.map((sh,i)=>`<img id="${id}_s${i}" src="${sh.img}" style="opacity:${i?0:1}">`).join('')}</div><div class="ring" id="${id}_ring"></div>${(s.overlay||'').split('{id}').join(id)}`)}
  ${s.ex?`<div id="${id}_ex" style="position:absolute;right:236px;top:${(s.top||620)-20}px;background:#0F172A;color:#FBBF24;font:800 24px Inter;letter-spacing:2px;padding:8px 16px;border-radius:10px;opacity:0;z-index:12">EXEMPLE</div>`:''}
  ${s.box?`<div class="chip" id="${id}_box" style="left:${s.box.left||100}px;right:${s.box.right||100}px;top:${s.box.top||1300}px;opacity:0;z-index:12;text-align:center;padding:22px;${s.box.bg?`background:${s.box.bg};`:''}">${s.box.kicker?`<div style="font:800 24px Inter;letter-spacing:3px;color:${s.box.kc||'#D97706'}">${s.box.kicker}</div>`:''}<div style="font:800 ${s.box.size||58}px 'Plus Jakarta Sans';margin-top:4px">${s.box.html}</div></div>`:''}
  ${s.toast?`<div class="toast" id="${id}_toast" style="top:${s.toast.top||1380}px">${s.toast.text}</div>`:''}
  <div class="tap" id="${id}_tap"></div>`,
 cards:(id,s)=>`${bgHTML(s.bg||'dark',id)}${titleHTML(id,s)}
  ${s.cards.map((c,i)=>`<div class="chip" id="${id}_k${i}" style="left:70px;right:70px;top:${c.top}px;opacity:0;display:flex;align-items:center;gap:30px;padding:${c.pad||'30px 34px'};${c.bg?`background:${c.bg};`:''}${c.color?`color:${c.color};`:''}z-index:5">${ico(c.icon,c.iconSize||120,c.iconColor||'#066FA7')}<div><div style="font:800 ${c.size||56}px/1.08 'Plus Jakarta Sans'">${c.html}</div>${c.sub?`<div style="font:600 ${c.subSize||32}px/1.25 Inter;color:${c.subColor||'#475569'};margin-top:8px">${c.sub}</div>`:''}</div></div>`).join('')}`,
 quiz:(id,s)=>`${bgHTML(s.bg||'night',id)}
  <div id="${id}_tag" style="position:absolute;left:0;right:0;top:190px;text-align:center;opacity:0"><span class="pill" style="background:#fff;color:#0F172A;font-size:44px;padding:12px 30px;letter-spacing:3px">VRAI OU FAUX ?</span></div>
  <div class="chip" id="${id}_q" style="left:70px;right:70px;top:330px;opacity:0;text-align:center;padding:40px 36px;font:800 ${s.qSize||64}px/1.15 'Plus Jakarta Sans'">« ${s.q} »</div>
  <div id="${id}_v" style="position:absolute;left:540px;top:${s.vTop||860}px;width:520px;height:220px;margin:-110px 0 0 -260px;border:16px solid ${s.verdict==='VRAI'?'#22C55E':'#EF4444'};color:${s.verdict==='VRAI'?'#22C55E':'#EF4444'};border-radius:30px;display:flex;align-items:center;justify-content:center;font:800 150px/1 'Plus Jakarta Sans';letter-spacing:6px;opacity:0;z-index:8;background:rgba(5,11,20,.6)">${s.verdict}</div>
  ${(s.reasons||[]).map((r,i)=>`<div class="chip" id="${id}_r${i}" style="left:70px;right:70px;top:${r.top}px;opacity:0;display:flex;align-items:center;gap:22px;font-size:${r.size||40}px;padding:22px 26px;line-height:1.2">${ico(r.icon||'check',64)}<span>${r.html}</span></div>`).join('')}`,
 notif:(id,s)=>`${bgHTML(s.bg||'night',id)}${titleHTML(id,s)}
  ${phoneHTML(id,s,`<div style="position:absolute;inset:0;background:linear-gradient(180deg,#1E3A5F,#0B1220)"></div><div class="sbar dark" style="background:transparent"><span>07:42</span></div>
   <div style="position:absolute;left:0;right:0;top:120px;text-align:center;color:#fff"><div style="font:500 30px Inter;opacity:.9">${s.date||'vendredi 18 décembre'}</div><div style="font:300 170px/1.1 Inter;letter-spacing:-4px">07:42</div></div>
   <div id="${id}_n" class="notif" style="left:18px;right:18px;top:430px;padding:20px 22px;gap:16px;opacity:0;z-index:6;align-items:flex-start">
     <div class="ic" style="width:66px;height:66px;border-radius:16px"><img src="emblem.png" style="width:54px"></div>
     <div style="flex:1"><div style="display:flex;justify-content:space-between;font:600 22px Inter;color:#64748B"><span>Chrome · pubwek.com</span><span>maintenant</span></div>
     <div style="font:800 29px 'Plus Jakarta Sans';margin-top:4px">${s.nTitle}</div><div style="font:500 24px/1.32 Inter;color:#334155;margin-top:4px">${s.nText}</div></div></div>`)}
  <svg id="${id}_vib" style="position:absolute;left:190px;top:900px;opacity:0;z-index:2" width="700" height="400" viewBox="0 0 700 400"><g fill="none" stroke="#FBBF24" stroke-width="10" stroke-linecap="round"><path d="M40 120 q-40 80 0 160"/><path d="M0 90 q-50 110 0 220"/><path d="M660 120 q40 80 0 160"/><path d="M700 90 q50 110 0 220"/></g></svg>
  ${s.pill?`<div id="${id}_p" style="position:absolute;left:0;right:0;top:${s.pill.top||450}px;text-align:center;opacity:0;z-index:9"><span class="pill" style="background:${s.pill.bg||'#DC2626'};color:${s.pill.color||'#fff'};font-size:50px;padding:16px 32px">${s.pill.html}</span></div>`:''}`,
 chat:(id,s)=>`${bgHTML(s.bg||'blue',id)}${titleHTML(id,s)}${chipsHTML(id,s)}
  ${phoneHTML(id,s,`<div style="position:absolute;inset:0;background:#ECE5DD"></div><div class="sbar" style="background:#075E54;color:#fff"><span>10:15</span></div>
   <div style="position:absolute;left:0;right:0;top:48px;height:96px;background:#075E54;display:flex;align-items:center;gap:14px;padding:0 18px;color:#fff">
     <svg width="36" height="36" viewBox="0 0 24 24"><path d="M20 11H7.8l5.6-5.6L12 4l-8 8 8 8 1.4-1.4L7.8 13H20z" fill="#fff"/></svg>
     <div style="width:62px;height:62px;border-radius:50%;overflow:hidden;background:#94A3B8">${s.avatar?`<img src="${s.avatar}" style="width:100%;height:100%;object-fit:cover">`:''}</div>
     <div style="flex:1"><div style="font:700 28px Inter">${s.contact}</div><div style="font:400 21px Inter;opacity:.85">en ligne</div></div></div>
   <div style="position:absolute;left:50%;top:170px;transform:translateX(-50%);background:#E1F2FB;color:#475569;font:600 20px Inter;padding:6px 16px;border-radius:10px">AUJOURD'HUI</div>
   <div id="${id}_m" style="position:absolute;left:22px;right:80px;top:220px;background:#fff;border-radius:0 22px 22px 22px;padding:18px 20px 34px;color:#111;font:400 25px/1.38 Inter;box-shadow:0 2px 2px rgba(0,0,0,.12);opacity:0">${s.msg}<span style="position:absolute;right:16px;bottom:8px;font:400 18px Inter;color:#94A3B8">10:15</span></div>
   ${s.reply?`<div id="${id}_rp" style="position:absolute;right:22px;left:140px;top:${s.replyTop||770}px;background:#DCF8C6;border-radius:22px 0 22px 22px;padding:16px 20px 30px;color:#111;font:400 25px/1.38 Inter;box-shadow:0 2px 2px rgba(0,0,0,.12);opacity:0">${s.reply}<span style="position:absolute;right:16px;bottom:6px;font:400 18px Inter;color:#64748B">10:16 ✓✓</span></div>`:''}
   <div style="position:absolute;left:14px;right:14px;top:1090px;display:flex;gap:12px;align-items:center"><div style="flex:1;height:76px;border-radius:38px;background:#fff;color:#94A3B8;font:400 26px Inter;display:flex;align-items:center;padding:0 26px">Message</div><div style="width:76px;height:76px;border-radius:50%;background:#00A884"></div></div>`)}
  ${s.lbl?`<div class="chip" id="${id}_lb" style="left:50%;top:${s.lbl.top||470}px;opacity:0;z-index:12;font-size:36px;white-space:nowrap">${s.lbl.html}</div>`:''}`,
 status:(id,s)=>`${bgHTML(s.bg||'blue',id)}${titleHTML(id,s)}${chipsHTML(id,s)}
  ${phoneHTML(id,Object.assign({dark:1},s),`<video id="${id}_pv" src="promo.webm" muted preload="auto" style="position:absolute;left:0;top:0;width:568px;height:1230px;object-fit:cover"></video>
   <div style="position:absolute;left:0;right:0;top:0;height:170px;background:linear-gradient(180deg,rgba(0,0,0,.6),rgba(0,0,0,0))"></div>
   <div class="sbar dark" style="background:transparent"><span>08:19</span></div>
   <div style="position:absolute;left:28px;right:28px;top:56px;height:6px;border-radius:3px;background:rgba(255,255,255,.35)"><div id="${id}_pg" style="height:100%;width:10%;background:#fff;border-radius:3px"></div></div>
   <div style="position:absolute;left:28px;top:84px;display:flex;align-items:center;gap:16px;color:#fff"><div style="width:66px;height:66px;border-radius:50%;background:#FBBF24;color:#0F172A;font:800 32px 'Plus Jakarta Sans';display:flex;align-items:center;justify-content:center">${s.who||'M'}</div><div><div style="font:800 28px 'Plus Jakarta Sans'">${s.whoName||'Mon statut'}</div><div style="font:500 22px Inter;opacity:.85">à l'instant</div></div></div>
   <div style="position:absolute;left:0;right:0;top:640px;height:300px;background:linear-gradient(0deg,rgba(0,0,0,.75),rgba(0,0,0,0))"></div>
   <div style="position:absolute;left:30px;right:30px;top:735px;color:#fff;font:600 27px/1.32 Inter;text-align:center">Gâteaux d'anniversaire sur commande, livrés partout à Cotonou.<br><span id="${id}_lk" style="color:#7DD3FC;text-decoration:underline;font-weight:700">pubwek.com/t/k7Pq2/whatsapp</span></div>`)}
  <div id="${id}_fx" style="position:absolute;inset:0;z-index:9"></div>
  ${s.count?`<div class="chip" id="${id}_cnt" style="left:60px;top:${s.count.top||440}px;opacity:0;z-index:9;display:flex;align-items:center;gap:16px;font-size:38px">${ico('check',46)}${s.count.label||'Vrais clics'} : <span id="${id}_n" style="color:#066FA7">0</span></div>`:''}
  <div class="tap" id="${id}_tap"></div>`,
 cta:(id,s)=>`${bgHTML(s.bg||'wall',id)}
  <div id="${id}_k" style="position:absolute;left:0;right:0;top:190px;text-align:center;opacity:0"><span class="pill" style="background:${EPD.color||'#FBBF24'};color:#0F172A;font-size:40px;padding:12px 30px;letter-spacing:4px">${s.kicker||'À SUIVRE'}</span></div>
  <div class="title" id="${id}_nx" style="top:300px;font-size:${s.nextSize||70}px;text-align:center;opacity:0;${T_STROKE}">${s.next}</div>
  <div id="${id}_lg" style="position:absolute;left:540px;top:${s.logoTop||820}px;width:220px;height:220px;margin:-110px 0 0 -110px;border-radius:50%;background:#fff;display:flex;align-items:center;justify-content:center;box-shadow:0 30px 80px rgba(0,0,0,.45);opacity:0"><img src="emblem.png" style="width:180px"></div>
  <div id="${id}_u" style="position:absolute;left:100px;right:100px;top:${(s.logoTop||820)+150}px;height:130px;border-radius:999px;background:#fff;color:#0F172A;display:flex;align-items:center;gap:22px;padding:0 44px;box-shadow:0 24px 60px rgba(0,0,0,.4);opacity:0">${ico('lock',54)}<span id="${id}_ty" style="font:800 72px 'Plus Jakarta Sans';letter-spacing:-1px"></span><span id="${id}_cu" style="width:6px;height:72px;background:#066FA7"></span></div>
  ${s.btn?`<div id="${id}_b" style="position:absolute;left:100px;right:100px;top:${(s.logoTop||820)+320}px;height:140px;border-radius:999px;background:#FBBF24;color:#0F172A;display:flex;align-items:center;justify-content:center;font:800 54px 'Plus Jakarta Sans';box-shadow:0 20px 60px rgba(251,191,36,.5);opacity:0">${s.btn.html}</div>`:''}
  ${s.follow?`<div id="${id}_f" style="position:absolute;left:0;right:0;top:${(s.logoTop||820)+500}px;text-align:center;font:700 38px Inter;color:#A7F3D0;opacity:0">${s.follow}</div>`:''}
  <div class="tap" id="${id}_tap"></div>`,
};
// ---------------------------------------------------------------- construction du DOM
const STAGE=$('stage');
const SC=EPD.scenes;const TT={};
SC.forEach((s,i)=>{const id='s'+(i+1);TT[id]=[s.t0,s.t1];
  const sec=document.createElement('section');sec.className='scene';sec.id=id;sec.innerHTML=TPL[s.type](id,s);STAGE.insertBefore(sec,$('sub'));});
// étiquette de série (bas de l'écran, hors zone des boutons)
STAGE.insertAdjacentHTML('beforeend',`<div id="sertag" style="position:absolute;left:0;right:0;top:1478px;text-align:center;z-index:60;opacity:0"><span style="display:inline-flex;align-items:center;gap:12px;background:rgba(5,11,20,.82);border:3px solid ${EPD.color||'#FBBF24'};color:#fff;font:800 30px 'Plus Jakarta Sans';padding:10px 24px;border-radius:999px"><span style="color:${EPD.color||'#FBBF24'}">${EPD.series}</span>· Épisode ${EPD.ep}/${EPD.total}</span></div>`);
