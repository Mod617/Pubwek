// ---------------------------------------------------------------- animations des scènes
function bgAnim(id,s,t){
  const f=$(id+'_feed');if(f){const sp=t<.25?t*2600:650+(t-.25)*25;f.style.transform=`translateY(${-sp}px)`;f.style.filter=`blur(${t<.25?8:2}px)`;}
  const r=$(id+'_rays');if(r)r.style.transform=`rotate(${t*12}deg)`;
  const v=$(id+'_v');if(v&&v.tagName==='VIDEO'){vid(id+'_v',(+v.dataset.st||0)+t*(s.rate||1));st(v,{s:lerp(1.1,1.0,eo(P(t,0,4)))});}
  const w=$(id+'_wall');if(w)st(w,{s:lerp(1.08,1,eo(P(t,0,6)))});
}
function titleAnim(id,s,t){
  if(s.badge){stepTitle(id,t);return;}
  const e=$(id+'_tt');if(e)popIn(e,t,s.titleAt??.15,{dy:40});
}
function chipsAnim(id,s,t){(s.chips||[]).forEach((c,i)=>popIn($(id+'_c'+i),t,c.at??.6+i*.2,{dy:30}));}
function phoneIn(id,s,t){const ph=$(id+'_ph');if(ph)st(ph,{y:(1-eo(P(t,s.phoneAt??.1,.6)))*900});return ph;}
function vibrate(ph,t,a,d=1.2){const on=t>a-.1&&t<a+d;ph.style.marginLeft=on?Math.sin(t*95)*7+'px':'0px';return on;}
function inOut(el,t,a,o,dy=40){if(!el)return;const k=P(t,a,.35);const x=o!=null?P(t,o,.25):0;el.style.opacity=cl(k*2.5)*(1-x);el.style.transform=`translateY(${(1-eo(k))*dy-x*30}px) scale(${lerp(.7,1,back(k))})`;}
const R={
 punch(id,s,t){bgAnim(id,s,t);
  const a=s.wordAt??0,k=P(t,a,.2);const out=s.wordOut!=null?P(t,s.wordOut,.25):0;const sh=t>a&&t<a+.6?Math.sin(t*80)*16*(1-P(t,a,.6)):0;
  st(id+'_w',{o:(t<a?0:1)*(1-out),s:lerp(2.2,1,eo(k))*lerp(1,.5,out),x:sh,r:s.sign&&t<a+.6?Math.sin(t*60)*3:0});
  (s.lines||[]).forEach((l,i)=>inOut($(id+'_l'+i),t,l.at,l.out));
  if(s.stamp){const z=P(t,s.stamp.at-.1,.42);st(id+'_st',{o:z>0?(s.stamp.out!=null?1-P(t,s.stamp.out,.25):1):0,s:lerp(2.6,1,eo(z)),r:s.stamp.r??-10});}
  if(s.pill)popIn($(id+'_p'),t,s.pill.at,{dy:30});
 },
 clip(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);chipsAnim(id,s,t);
  if(s.pill)popIn($(id+'_p'),t,s.pill.at,{dy:30});
  (s.items||[]).forEach((it,i)=>{const k=P(t,it.at,.4);st(id+'_i'+i,{o:cl(k*2.5),x:(1-eo(k))*-200,s:lerp(.9,1,back(k))});});
 },
 phone(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);chipsAnim(id,s,t);const ph=phoneIn(id,s,t);
  let cur=0;s.shots.forEach((sh,i)=>{if(t>=(sh.at||0))cur=i;});
  let f={tx:0,ty:0,z:1};
  s.shots.forEach((sh,i)=>{const e=$(id+'_s'+i);const o=i===cur?P(t,sh.at||0,.3):(i===cur-1?1-P(t,s.shots[cur].at,.3):0);e.style.opacity=i===0&&cur===0?1:o;});
  const sh=s.shots[cur];let ring=sh.ring;let ra=sh.ringAt;
  (sh.rings||[]).forEach(r=>{if(t>=r.at){ring=r.box;ra=r.at;}});
  if(ring)f=focus($(id+'_s'+cur),$(id+'_ring'),ring,sh.z||1,ra!=null?P(t,ra,.25):1);
  else{f=focus($(id+'_s'+cur),null,[0,0,390,844],sh.z||1,0);$(id+'_ring').style.opacity=0;}
  let tp=null;(s.taps||[]).forEach(q=>{if(t>=q.at-.6&&t<q.at+.8)tp=q;});
  if(tp){const [x,y]=phonePt(ph,f,tp.x,tp.y,s.top||620);tap($(id+'_tap'),t,tp.at,x,y);}else $(id+'_tap').style.opacity=0;
  if(s.ex){$(id+'_ex').style.opacity=P(t,s.ex.at??0,.3)*(s.ex.out!=null?1-P(t,s.ex.out,.2):1);}
  if(s.box){popIn($(id+'_box'),t,s.box.at,{dy:50});if(s.box.out!=null)$(id+'_box').style.opacity*=1-P(t,s.box.out,.25);}
  if(s.toast){const to=P(t,s.toast.at,.3);const e=$(id+'_toast');e.style.opacity=to*(s.toast.out!=null?1-P(t,s.toast.out,.2):1);e.style.transform=`translateX(-50%) scale(${lerp(.7,1,back(to))})`;}
  if(s.balance){const b=$(id+'_bal');if(b)b.textContent=Math.round(s.balance.to*eo(P(t,s.balance.at,s.balance.d||1.3))).toLocaleString('fr-FR')+' FCFA';}
 },
 cards(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);
  s.cards.forEach((c,i)=>{const k=P(t,c.at,.42);st(id+'_k'+i,{o:cl(k*2.5),x:c.slam?0:(1-eo(k))*-220,s:c.slam?lerp(1.8,1,eo(k)):lerp(.9,1,back(k)),r:c.slam?(1-eo(k))*(i%2?6:-6):0});});
 },
 quiz(id,s,t){bgAnim(id,s,t);
  popIn($(id+'_tag'),t,.1,{dy:-30});const q=P(t,s.qAt??.4,.45);st(id+'_q',{o:cl(q*3),s:lerp(.8,1,back(q))});
  const v=P(t,s.vAt,.35);const sh=t>s.vAt&&t<s.vAt+.5?Math.sin(t*80)*12*(1-P(t,s.vAt,.5)):0;
  st(id+'_v',{o:v>0?1:0,s:lerp(2.8,1,eo(v)),r:-8,x:sh});
  (s.reasons||[]).forEach((r,i)=>{const k=P(t,r.at,.4);st(id+'_r'+i,{o:cl(k*2.5),x:(1-eo(k))*-200,s:lerp(.9,1,back(k))});});
 },
 notif(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);const ph=phoneIn(id,s,t);
  const n=P(t,s.nAt,.5);st(id+'_n',{o:cl(n*3),y:(1-back(n))*-160});
  const on=vibrate(ph,t,s.nAt);$(id+'_vib').style.opacity=on?(Math.sin(t*40)>0?1:.3):0;
  if(s.pill){const f=P(t,s.pill.at,.35);st(id+'_p',{o:cl(f*3),s:lerp(1.8,1,eo(f))});}
 },
 chat(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);chipsAnim(id,s,t);const ph=phoneIn(id,s,t);
  const m=P(t,s.mAt,.35);$(id+'_m').style.opacity=m;$(id+'_m').style.transform=`translateY(${(1-eo(m))*40}px) scale(${lerp(.9,1,eo(m))})`;
  if(s.mAt)vibrate(ph,t,s.mAt,.5);
  if(s.reply){const r=P(t,s.rAt,.35);$(id+'_rp').style.opacity=r;$(id+'_rp').style.transform=`translateY(${(1-eo(r))*40}px)`;}
  if(s.lbl){popIn($(id+'_lb'),t,s.lbl.at,{dy:-20});$(id+'_lb').style.transform+=' translateX(-50%)';}
 },
 status(id,s,t){bgAnim(id,s,t);titleAnim(id,s,t);chipsAnim(id,s,t);phoneIn(id,s,t);
  vid(id+'_pv',1.0+t);$(id+'_pg').style.width=(10+P(t,0,4)*60)+'%';
  const pops=s.pops||[];let n=0;
  pops.forEach((ta,i)=>{let p=$(id+'_pl'+i);if(!p){p=document.createElement('div');p.className='plus';p.id=id+'_pl'+i;p.textContent=s.plus||'+10 F';const xy=[[180,860],[900,940],[170,1060],[910,1120],[190,760],[880,800]][i%6];p.style.left=(xy[0]-80)+'px';p.style.top=xy[1]+'px';p.style.fontSize='64px';$(id+'_fx').appendChild(p);}
    const u=P(t,ta,.9);p.style.opacity=u>0&&u<1?1-u*u:0;p.style.transform=`translateY(${-u*130}px) scale(${lerp(.6,1.1,eo(P(t,ta,.25)))})`;if(t>=ta)n++;});
  $(id+'_lk').style.background=pops.some(ta=>t>=ta&&t<ta+.2)?'rgba(125,211,252,.4)':'transparent';
  if(s.count){popIn($(id+'_cnt'),t,s.count.at,{dy:-30});$(id+'_n').textContent=n;}
  if(s.tapAt!=null)tap($(id+'_tap'),t,s.tapAt,256+284,(s.top||620)+16+828);else $(id+'_tap').style.opacity=0;
 },
 cta(id,s,t){bgAnim(id,s,t);
  popIn($(id+'_k'),t,.1,{dy:-30});popIn($(id+'_nx'),t,s.nextAt??.4,{dy:40});
  const l=P(t,s.logoAt??1.4,.5);st(id+'_lg',{o:cl(l*3),s:lerp(.3,1,back(l))});
  popIn($(id+'_u'),t,s.urlAt??1.7,{dy:40});
  const txt='pubwek.com';const nch=Math.floor(cl((t-(s.typeAt??1.9))/0.8)*txt.length+.0001);$(id+'_ty').textContent=txt.slice(0,nch);
  $(id+'_cu').style.opacity=(Math.floor(t*2.5)%2)?1:.1;
  if(s.btn){const b=P(t,s.btn.at,.45);st(id+'_b',{o:cl(b*3),s:lerp(.6,1,back(b))*(t>s.btn.at+.6?1+.04*Math.sin(t*7):1)*(s.tapAt&&t>s.tapAt&&t<s.tapAt+.15?.94:1)});}
  if(s.tapAt)tap($(id+'_tap'),t,s.tapAt,880,(s.logoTop||820)+390);else $(id+'_tap').style.opacity=0;
  if(s.follow)popIn($(id+'_f'),t,s.followAt??3.2,{dy:20});
 },
};
const FN={};SC.forEach((s,i)=>{const id='s'+(i+1);FN[id]=t=>R[s.type](id,s,t);});
function TAG(t){const e=$('sertag');const a=EPD.tagAt??1.2;e.style.opacity=P(t,a,.4);e.style.transform=`translateY(${(1-eo(P(t,a,.4)))*20}px)`;}
