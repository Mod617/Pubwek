// ---------- préparation (nouveautés partageurs) ----------
const X=window.EXTRA||{};
const CF=[];for(let i=0;i<60;i++){const d=document.createElement('div');const col=['#FBBF24','#F59E0B','#fff','#22C55E','#3B82F6','#EF4444'][i%6];
  d.style.cssText=`position:absolute;width:${14+(i%3)*6}px;height:${24+(i%4)*6}px;background:${col};border-radius:3px;opacity:0`;$('s2conf').appendChild(d);CF.push({d,x:(i*97)%1080,v:400+(i*53)%500,sp:(i%2?1:-1)*(200+(i*31)%300),dl:(i%10)*.05});}

function S1(t){
  const C=X.s1||{tag:.1,nw:.35,t0:1.6,thx:3.0};
  $('s1burst').style.opacity=P(t,C.nw,.4);$('s1burst').style.transform=`rotate(${t*10}deg)`;
  popIn($('s1tag'),t,C.tag,{dy:-30});
  const k=P(t,C.nw,.35);const sh=t>C.nw&&t<C.nw+.5?Math.sin(t*70)*10*(1-P(t,C.nw,.5)):0;
  st('s1new',{o:cl(k*3),s:lerp(2.4,1,eo(k))*(t>C.nw+.6?1+.03*Math.sin(t*5):1),x:sh});
  popIn($('s1t0'),t,C.t0,{dy:40});popIn($('s1thanks'),t,C.thx,{dy:30});
}
function S2(t){
  const C=X.s2||{conf:.1,t:.5,sub:2.0,top:3.4};
  const tr=P(t,C.conf,.5);st('s2trophy',{o:cl(tr*3)*(1-P(t,C.t+.4,.3)),s:lerp(.3,1.2,back(tr))});
  $('s2rays').style.transform=`rotate(${t*12}deg)`;
  popIn($('s2t'),t,C.t,{dy:30});popIn($('s2sub'),t,C.sub,{dy:30});
  const ph=$('s2ph');st(ph,{y:(1-eo(P(t,.3,.6)))*700});
  const b=P(t,C.top,.35);$('s2imgA').style.opacity=1-b;$('s2imgB').style.opacity=b;
  if(b>0)focus($('s2imgB'),$('s2ring'),[30,40,362,270],1,P(t,C.top+.25,.25));
  else focus($('s2imgA'),$('s2ring'),[40,205,350,315],1.2,P(t,1.1,.25));
  $('s2ex').style.opacity=b;
  CF.forEach(q=>{const k=t-C.conf-q.dl;if(k<0||k>2.6){q.d.style.opacity=0;return}q.d.style.opacity=1-P(k,2,.6);
    q.d.style.left=(q.x+Math.sin(k*4+q.x)*40)+'px';q.d.style.top=(-60+q.v*k+180*k*k)+'px';q.d.style.transform=`rotate(${q.sp*k}deg)`;});
}
function S3(t){
  stepTitle('s3',t);
  const C=X.s3||{tap1:1.2,modal:1.5,type:2.4,tap2:3.6,done:3.9,priv:4.6};
  document.querySelectorAll('#s3 .st3').forEach((c,i)=>popIn(c,t,[C.tap1-.4,C.type,C.done][i],{dy:30}));
  const ph=$('s3ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  const im=[$('s3a'),$('s3b'),$('s3c'),$('s3d')];let cur=0;
  if(t>=C.done)cur=3;else if(t>=C.type+.5)cur=2;else if(t>=C.modal)cur=1;
  im.forEach((e,i)=>e.style.opacity=i===cur?1:0);
  let f,tp=null;
  if(cur===0){f=focus(im[0],$('s3ring'),[45,346,195,392],1.1,P(t,.6,.25));tp=[120,369];}
  else if(cur===1){f=focus(im[1],$('s3ring'),[32,308,358,353],1,1);tp=[195,330];}
  else if(cur===2){f=focus(im[2],$('s3ring'),t<C.tap2-.6?[32,308,358,353]:[32,600,358,637],1,1);tp=[195,618];}
  else{f=focus(im[3],$('s3ring'),[45,126,345,175],1.1,P(t,C.done+.1,.25));}
  if(tp){const [x,y]=phonePt(ph,f,tp[0],tp[1],620);
    if(t<C.modal)tap($('s3tap'),t,C.tap1,x,y);else if(t<C.type+.5)tap($('s3tap'),t,C.modal+.4,x,y);else tap($('s3tap'),t,C.tap2,x,y);}
  else $('s3tap').style.opacity=0;
  const to=P(t,C.done,.3);$('s3toast').style.opacity=to*(1-P(t,C.priv-.2,.2));$('s3toast').style.transform=`translateX(-50%) scale(${lerp(.7,1,back(to))})`;
  popIn($('s3priv'),t,C.priv,{dy:40});
}
function S4(t){
  stepTitle('s4',t);
  const C=X.s4||{benin:.9,dep:1.6,goal:3.0};
  const cs=document.querySelectorAll('#s4 .c4');popIn(cs[0],t,C.benin,{dy:30});popIn(cs[1],t,C.dep,{dy:30});
  const ph=$('s4ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  const r=t<C.goal?[45,192,345,256]:[45,266,345,332];
  focus($('s4img'),$('s4ring'),r,1.25,P(t,C.benin,.25));
  popIn($('s4goal'),t,C.goal+.2,{dy:40});
}
function S5(t){
  const C=X.s5||[.6,1.8,3.2];
  popIn($('s5t'),t,.1,{dy:30});
  document.querySelectorAll('#s5 .rule').forEach((e,i)=>{const k=P(t,C[i],.45);st(e,{o:cl(k*2.5),x:(1-eo(k))*-200,s:lerp(.9,1,back(k))});});
}
function S6(t){
  const C=X.s6||{notif:1.4,first:3.4};
  popIn($('s6t'),t,.1,{dy:40});
  const ph=$('s6ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  const n=P(t,C.notif,.5);st('s6n',{o:cl(n*3),y:(1-back(n))*-160});
  const vib=t>C.notif-.1&&t<C.notif+1.2;ph.style.marginLeft=vib?Math.sin(t*95)*7+'px':'0px';$('s6vib').style.opacity=vib?(Math.sin(t*40)>0?1:.3):0;
  const f=P(t,C.first,.35);st('s6first',{o:cl(f*3),s:lerp(1.8,1,eo(f))});
}
function S7(t){
  stepTitle('s7',t);
  const C=X.s7||{tap:1.4,status:1.8,lbl:2.4};
  const ph=$('s7ph');st(ph,{y:(1-eo(P(t,.1,.6)))*700});
  const f=focus($('s7img'),$('s7ring'),[45,351,345,386],1.15,P(t,.6,.25));
  const [x,y]=phonePt(ph,f,195,368,600);tap($('s7tap'),t,C.tap,x,y);
  const s=P(t,C.status,.4);$('s7st').style.opacity=s;$('s7st').style.transform=`translateY(${(1-eo(s))*100}px)`;
  popIn($('s7lbl'),t,C.lbl,{dy:-20});$('s7lbl').style.transform+=' translateX(-50%)';
}
function S8(t){
  const C=X.s8||{t:.1,cd:.6,btn:2.0,tap:3.2,logo:3.6,url:3.9};
  $('s8rays').style.transform=`rotate(${t*10}deg)`;
  popIn($('s8t'),t,C.t,{dy:30});popIn($('s8cd'),t,C.cd,{dy:30});
  const sec=Math.max(0,43-Math.floor(t));$('cds').textContent=String(sec).padStart(2,'0');
  const b=P(t,C.btn,.45);st('s8btn',{o:cl(b*3),s:lerp(.6,1,back(b))*(t>C.btn+.6?1+.04*Math.sin(t*7):1)*(t>C.tap&&t<C.tap+.15?.94:1)});
  tap($('s8tap'),t,C.tap,820,940);
  const l=P(t,C.logo,.5);st('s8logo',{o:cl(l*3),s:lerp(.3,1,back(l))});popIn($('s8url'),t,C.url,{dy:20});
}
