// ---------- préparation (partageurs v2) ----------
const X=window.EXTRA||{};
const PICS=['img_burger.jpg','img_adjara.jpg','img_jus.jpg','img_lea.jpg','img_tech.jpg','img_beaute.jpg','img_electro.jpg','img_wheke.jpg','img_plomb.jpg'];
// fil de statuts qui défile (S1)
$('s1feed').innerHTML=Array.from({length:14},(_,i)=>`<div style="position:relative;height:560px;border-radius:34px;overflow:hidden;background:#111"><img src="${PICS[i%9]}" style="width:100%;height:100%;object-fit:cover"><div style="position:absolute;left:24px;bottom:20px;color:#fff;font:700 34px Inter;text-shadow:0 2px 8px #000;display:flex;align-items:center;gap:10px"><svg width="40" height="40" viewBox="0 0 24 24"><path d="M12 5C6 5 2 12 2 12s4 7 10 7 10-7 10-7-4-7-10-7z" fill="none" stroke="#fff" stroke-width="2"/><circle cx="12" cy="12" r="3.2" fill="#fff"/></svg>${(120+i*37)%400}</div></div>`).join('');
// commerces qui volent vers « TOI » (S2)
const SHOPS=[];PICS.slice(0,6).forEach((p,i)=>{const d=document.createElement('div');const a=-Math.PI*0.95+i*(Math.PI*0.9/5);
  d.style.cssText='position:absolute;width:190px;height:190px;margin:-95px 0 0 -95px;border-radius:50%;overflow:hidden;border:7px solid #fff;box-shadow:0 14px 30px rgba(0,0,0,.45);opacity:0';
  d.innerHTML=`<img src="${p}" style="width:100%;height:100%;object-fit:cover">`;$('s2shops').appendChild(d);SHOPS.push({d,x:540+Math.cos(a)*400,y:1020+Math.sin(a)*330});});
const C2=[];for(let i=0;i<10;i++){const d=document.createElement('div');d.className='coin';d.textContent='F';$('s2coins').appendChild(d);C2.push({d,s:SHOPS[i%6],delay:i*.12});}
// concurrents (S4)
$('s4race').innerHTML=[['A','#E11D48'],['K','#2563EB'],['M','#16A34A'],['É','#D97706'],['J','#7C3AED']].map(([l,c])=>`<div class="rav" style="width:110px;height:110px;border-radius:50%;background:${c};border:5px solid #fff;color:#fff;font:800 50px 'Plus Jakarta Sans';display:flex;align-items:center;justify-content:center;box-shadow:0 10px 30px rgba(0,0,0,.4)">${l}</div>`).join('');
// +10 F (S5)
const PL=[];[[180,860],[900,940],[170,1060],[910,1120],[190,760]].forEach(([x,y])=>{const p=document.createElement('div');p.className='plus';p.textContent='+10 F';p.style.left=(x-80)+'px';p.style.top=y+'px';p.style.fontSize='64px';$('s5fx').appendChild(p);PL.push(p);});
// confettis (S6)
const CF=[];for(let i=0;i<60;i++){const d=document.createElement('div');const col=['#FBBF24','#F59E0B','#fff','#22C55E','#3B82F6','#EF4444'][i%6];
  d.style.cssText=`position:absolute;width:${14+(i%3)*6}px;height:${24+(i%4)*6}px;background:${col};border-radius:3px;opacity:0`;$('s6conf').appendChild(d);CF.push({d,x:(i*97)%1080,v:400+(i*53)%500,sp:(i%2?1:-1)*(200+(i*31)%300),dl:(i%10)*.05});}
$('s8wall').innerHTML=PICS.map(p=>`<div style="overflow:hidden"><img src="${p}" style="width:100%;height:100%;object-fit:cover"></div>`).join('');

// ---------- scènes ----------
function S1(t){
  const C=X.s1||{t0:1.0,t1:3.4,views:3.5,zero:4.6,loop:5.6};
  // fil qui défile vite puis s'arrête net sur « STOP »
  const sp=t<.25?t*2600:650+(t-.25)*20;$('s1feed').style.transform=`translateY(${-sp}px)`;$('s1feed').style.filter=`blur(${t<.25?8:2}px)`;
  const k=P(t,0,.2);const out=P(t,.85,.25);const sh=t<.6?Math.sin(t*80)*16*(1-P(t,0,.6)):0;
  st('s1stop',{o:1-out,s:lerp(2.2,1,eo(k))*lerp(1,.5,out),x:sh,r:t<.6?Math.sin(t*60)*3:0});
  const a0=P(t,C.t0,.3),b0=P(t,C.t1-.1,.25);st('s1t0',{o:a0*(1-b0),y:(1-eo(a0))*40-b0*40});
  const a1=P(t,C.t1,.3);st('s1t1',{o:a1,y:(1-eo(a1))*40});
  const v=P(t,C.views,.4);st('s1views',{o:cl(v*3)*(1-P(t,C.loop-.3,.3)),s:lerp(.6,1,back(v)),extra:''});$('s1views').style.transform+=' translateX(-50%)';
  $('s1n').textContent=Math.floor(87*eo(P(t,C.views,1.0)));
  $('s1views').style.boxShadow=t>C.zero?`0 0 0 ${8*(1-P(t,C.zero,.5))}px #DC2626, 0 18px 50px rgba(0,0,0,.35)`:'';
  popIn($('s1loop'),t,C.loop,{dy:40});
  st('s1arrow',{y:Math.abs(Math.sin(t*6))*18});
}
function S2(t){
  const C=X.s2||{shops:.6,you:1.0,pay:3.2};
  popIn($('s2t'),t,.1,{dy:40});
  SHOPS.forEach((s,i)=>{const k=P(t,C.shops+i*.12,.4);s.d.style.left=s.x+'px';s.d.style.top=s.y+'px';s.d.style.opacity=cl(k*3);s.d.style.transform=`scale(${lerp(.3,1,back(k))})`;});
  popIn($('s2you'),t,C.you,{dy:0});$('s2you').style.transform+=` scale(${1+.04*Math.sin(t*6)})`;
  C2.forEach(c=>{const k=P(t,C.you+.5+c.delay,.6);c.d.style.opacity=k>0&&k<1?1:0;c.d.style.left=lerp(c.s.x,540,eio(k))+'px';c.d.style.top=lerp(c.s.y,1020,eio(k))-Math.sin(k*Math.PI)*120+'px';c.d.style.transform=`scale(${lerp(.6,1,Math.sin(k*Math.PI))})`;});
  popIn($('s2pay'),t,C.pay,{dy:30});
}
function S3(t){
  const C=X.s3||[.6,1.6,2.5];
  popIn($('s3t'),t,.05,{dy:30});
  document.querySelectorAll('#s3 .tarif').forEach((c,i)=>{const k=P(t,C[i],.4);st(c,{o:cl(k*3),s:lerp(1.8,1,eo(k)),r:(1-eo(k))*(i%2?6:-6)});});
}
function S4(t){
  const C=X.s4||{notif:.8,race:2.6,fast:3.4};
  popIn($('s4t'),t,.1,{dy:40});
  const ph=$('s4ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  const n=P(t,C.notif,.5);st('s4n',{o:cl(n*3),y:(1-back(n))*-160});
  const vib=t>C.notif-.1&&t<C.notif+1.2;ph.style.marginLeft=vib?Math.sin(t*95)*7+'px':'0px';$('s4vib').style.opacity=vib?(Math.sin(t*40)>0?1:.3):0;
  const r=P(t,C.race,.35);$('s4race').style.opacity=r;
  document.querySelectorAll('#s4 .rav').forEach((a,i)=>{const k=P(t,C.race+i*.1,.35);a.style.transform=`translateY(${(1-back(k))*80}px) scale(${lerp(.4,1,eo(k))})`;});
  const f=P(t,C.fast,.35);st('s4fast',{o:cl(f*3),s:lerp(1.8,1,eo(f))*(t>C.fast+.4?1+.05*Math.sin(t*10):1)});
}
function S5(t){
  stepTitle('s5',t);
  const C=X.s5||{clics:[.8,1.1,1.4,1.9,2.2],dash:2.8,ops:4.4,min:4.0};
  const ph=$('s5ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  if(t<C.dash+.4)vid('v5s',1.0+t);
  $('s5prog').style.width=(10+P(t,0,3)*60)+'%';
  PL.forEach((p,i)=>{const ta=C.clics[i];const u=P(t,ta,.9);p.style.opacity=u>0&&u<1?1-u*u:0;p.style.transform=`translateY(${-u*130}px) scale(${lerp(.6,1.1,eo(P(t,ta,.25)))})`;});
  const d=P(t,C.dash,.35);$('s5dash').style.opacity=d;
  const bal=Math.round(650*eo(P(t,C.dash+.3,1.3)));$('s5bal').textContent=bal.toLocaleString('fr-FR')+' FCFA';
  popIn($('s5min'),t,C.min,{dy:0});$('s5min').style.transform+=' rotate(8deg)';
  document.querySelectorAll('#s5 .op').forEach((o,i)=>popIn(o,t,Array.isArray(C.ops)?C.ops[i]:C.ops+i*.15,{dy:30}));
}
function S6(t){
  const C=X.s6||{t:.1,sub:.9,top:2.2,rank:4.6,tap:6.2,conf:.2};
  const tr=P(t,C.conf,.5);st('s6trophy',{o:cl(tr*3)*(1-P(t,C.t+.6,.3)),s:lerp(.3,1.2,back(tr)),y:-tr*20});
  $('s6rays').style.transform=`rotate(${t*12}deg)`;
  popIn($('s6t'),t,C.t+.5,{dy:30});popIn($('s6sub'),t,C.sub,{dy:30});
  const ph=$('s6ph');st(ph,{y:(1-eo(P(t,.2,.6)))*700});
  const b=P(t,C.top,.35),c=P(t,C.rank,.35);
  $('s6imgA').style.opacity=1-b;$('s6imgB').style.opacity=b*(1-c);$('s6imgC').style.opacity=c;
  let f;
  if(c>0){const r=t<C.tap-.6?[28,100,362,405]:[45,346,195,392];f=focus($('s6imgC'),$('s6ring'),r,1.15,P(t,C.rank+.2,.25));}
  else if(b>0){f=focus($('s6imgB'),$('s6ring'),[30,40,362,270],1,P(t,C.top+.25,.25));}
  else{f=focus($('s6imgA'),$('s6ring'),[40,205,350,315],1.2,P(t,.9,.25));}
  $('s6ex').style.opacity=b>0&&c<1?b*(1-c):0;
  const [x,y]=phonePt(ph,f,117,369,620);tap($('s6tap'),t,C.tap,x,y);
  CF.forEach(q=>{const k=t-C.conf-q.dl;if(k<0||k>2.6){q.d.style.opacity=0;return}q.d.style.opacity=1-P(k,2,.6);
    q.d.style.left=(q.x+Math.sin(k*4+q.x)*40)+'px';q.d.style.top=(-60+q.v*k+180*k*k)+'px';q.d.style.transform=`rotate(${q.sp*k}deg)`;});
}
function S7(t){
  vid('v7',1.5+t*.9);st('v7',{s:lerp(1.08,1,eo(P(t,0,4)))});
  const C=X.s7||{l:[.2,.9],shield:1.7,hon:3.6};
  document.querySelectorAll('.s7li').forEach((e,i)=>{const k=P(t,C.l[i],.35);e.style.opacity=k;e.style.transform=`translateX(${(1-eo(k))*-80}px)`;});
  const s=P(t,C.shield,.45);st('s7shield',{o:cl(s*3),s:lerp(.7,1,back(s))});
  popIn($('s7hon'),t,C.hon,{dy:30});
}
function S8(t){
  const C=X.s8||{q:.1,a:.5,b:1.4,x:1.9,tapb:2.4,logo:3.0,url:3.3,type:3.5,season:4.5};
  popIn($('s8q'),t,C.q,{dy:30});popIn($('s8a'),t,C.a,{dy:30});$('s8x').style.transform=`scaleX(${eo(P(t,C.x,.35))})`;
  $('s8a').style.opacity=Math.min(+$('s8a').style.opacity,1-P(t,C.x+.3,.4)*.5);
  const b=P(t,C.b,.45);const pul=t>C.b+.6?1+.04*Math.sin(t*7):1;st('s8b',{o:cl(b*3),s:lerp(.6,1,back(b))*pul*(t>C.tapb&&t<C.tapb+.15?.94:1)});
  tap($('s8tap'),t,C.tapb,900,680);
  const l=P(t,C.logo,.5);st('s8logo',{o:cl(l*3),s:lerp(.3,1,back(l))});
  popIn($('s8url'),t,C.url,{dy:40});
  const txt='pubwek.com';const nch=Math.floor(cl((t-C.type)/0.9)*txt.length+.0001);$('s8typed').textContent=txt.slice(0,nch);
  $('s8cur').style.opacity=(Math.floor(t*2.5)%2)?1:.1;
  popIn($('s8season'),t,C.season,{dy:30});
}
