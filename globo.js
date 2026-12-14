// The 3D globe of aviones.html, drawn on a canvas without any library.
// Globe(canvas, {pick, hover, name, icon}) -> {set(airports, ways), go(airport), home(), zoom(factor), light(code), active(on)}
function Globe(canvas,on){
  const ctx=canvas.getContext("2d"),RAD=Math.PI/180,TAU=2*Math.PI,HOME=[-100,24],calm=matchMedia("(prefers-reduced-motion: reduce)").matches;
  const C={sale:"#0a8a2a",llega:"#0a66d8",escala:"#666"};
  const vec=(lo,la)=>{const c=Math.cos(la*RAD);return[c*Math.cos(lo*RAD),c*Math.sin(lo*RAD),Math.sin(la*RAD)]};
  const clamp=(v,a,b)=>Math.max(a,Math.min(b,v)),wrap=d=>((d+540)%360+360)%360-180;
  // Lines as unit vectors, with extra points on long stretches so they follow the sphere.
  // skip: the cut at 180° and at the south pole, which is not a real coast
  const prepare=line=>{
    const p=[],skip=[];
    line.forEach((q,i)=>{
      if(i){const o=line[i-1],n=Math.ceil(Math.max(Math.abs(q[0]-o[0]),Math.abs(q[1]-o[1]))/3),cut=Math.abs(q[0])>179.9&&Math.abs(o[0])>179.9||q[1]<-89||o[1]<-89;
        for(let k=1;k<=n;k++){p.push(...vec(o[0]+(q[0]-o[0])*k/n,o[1]+(q[1]-o[1])*k/n));skip.push(cut)}}
      else{p.push(...vec(...q));skip.push(true)}});
    return{p:new Float32Array(p),skip};
  };
  const land=MUNDO.globo.map(prepare),mexico=MUNDO.mexico.map(prepare),states=MUNDO.estados.map(prepare);
  const grid=[];
  for(let lo=-180;lo<180;lo+=30)grid.push(prepare([[lo,-80],[lo,80]]));
  for(let la=-60;la<=60;la+=30)grid.push(prepare([[-180,la],[0,la],[180,la]].map(([x,y])=>[x*.999,y])));
  let lon=HOME[0],lat=HOME[1],zoom=1,w=0,h=0,R=1,cx=0,cy=0,airports=[],ways=[],lit=null,chosen=null,shown=[];
  let running=false,visible=true,spinning=!calm,flight=null,pending=0,last=0,m=[];

  const aim=()=>{const a=Math.cos(lon*RAD),b=Math.sin(lon*RAD),c=Math.cos(lat*RAD),d=Math.sin(lat*RAD);m=[-b,a,-d*a,-d*b,c,c*a,c*b,d]};
  // Screen x, screen y and depth (above 0 = side facing us)
  const look=(x,y,z)=>[cx+R*(m[0]*x+m[1]*y),cy-R*(m[2]*x+m[3]*y+m[4]*z),m[5]*x+m[6]*y+m[7]*z];
  function area(list){
    ctx.beginPath();
    for(const {p} of list){
      const q=[];let any=false;
      for(let i=0;i<p.length;i+=3){const s=look(p[i],p[i+1],p[i+2]);q.push(s);any||=s[2]>0}
      if(!any)continue;
      // Points behind the horizon slide along the edge of the disc
      let edge=null;
      q.forEach(([x,y,z],i)=>{
        if(z>0){i?ctx.lineTo(x,y):ctx.moveTo(x,y);edge=null;return}
        const a=Math.atan2(y-cy,x-cx),ex=cx+R*Math.cos(a),ey=cy+R*Math.sin(a);
        if(!i)ctx.moveTo(ex,ey);
        else if(edge===null)ctx.lineTo(ex,ey);
        else{const d=((a-edge+3*Math.PI)%TAU+TAU)%TAU-Math.PI;if(Math.abs(d)<.05)ctx.lineTo(ex,ey);else ctx.arc(cx,cy,R,edge,edge+d,d<0)}
        edge=a});
      ctx.closePath();
    }
  }
  function outline(list){
    ctx.beginPath();
    for(const {p,skip} of list){
      let pen=false;
      for(let i=0,k=0;i<p.length;i+=3,k++){
        const [x,y,z]=look(p[i],p[i+1],p[i+2]);
        if(z<=0){pen=false;continue}
        if(pen&&!skip[k])ctx.lineTo(x,y);else ctx.moveTo(x,y);
        pen=true;
      }
    }
    ctx.stroke();
  }
  // Point t (0 to 1) of a flight, lifted above the surface
  // A way with its own points (a sea route) stays on the surface; s = distance from the start to each point
  const follow=line=>{const p=[],s=[0];line.forEach((q,i)=>{const b=vec(...q);if(i){const a=p.at(-1),g=Math.acos(clamp(a[0]*b[0]+a[1]*b[1]+a[2]*b[2],-1,1)),n=Math.ceil(g*40),o=s.at(-1);
    for(let k=1;k<n;k++){const u=Math.sin((1-k/n)*g)/Math.sin(g),v=Math.sin(k/n*g)/Math.sin(g);p.push([0,1,2].map(j=>a[j]*u+b[j]*v));s.push(o+g*k/n)}s.push(o+g)}p.push(b)});return{p,s}};
  const along=(f,t,up=true)=>{
    if(f.sea){const {p,s}=f.sea,d=t*s.at(-1);let i=1;while(i<s.length-1&&s[i]<d)i++;const k=(d-s[i-1])/(s[i]-s[i-1]||1);return look(...[0,1,2].map(j=>p[i-1][j]+(p[i][j]-p[i-1][j])*k))}
    const a=Math.sin((1-t)*f.g)/Math.sin(f.g),b=Math.sin(t*f.g)/Math.sin(f.g),r=up?1+f.g*.2*Math.sin(Math.PI*t):1;return look(...[0,1,2].map(i=>(f.a[i]*a+f.b[i]*b)*r))};
  const hidden=([x,y,z])=>z<0&&Math.hypot(x-cx,y-cy)<R;
  function trail(f,up){
    let pen=false;ctx.beginPath();
    if(f.sea){for(const v of f.sea.p){const p=look(...v);if(p[2]<=0){pen=false;continue}pen?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]);pen=true}ctx.stroke();return}
    const n=Math.max(16,Math.ceil(f.g*50));
    for(let i=0;i<=n;i++){const p=along(f,i/n,up);if(up?hidden(p):p[2]<=0){pen=false;continue}pen?ctx.lineTo(p[0],p[1]):ctx.moveTo(p[0],p[1]);pen=true}
    ctx.stroke();
  }
  function plane(f,t){
    const p=along(f,t),q=along(f,Math.min(1,t+.01)),o=along(f,Math.max(0,t-.01));if(f.sea?p[2]<=0:hidden(p))return;
    ctx.save();ctx.translate(p[0],p[1]);ctx.rotate(Math.atan2(q[1]-o[1],q[0]-o[0]));const k=ways.length>15?.75:1.1;ctx.scale(k,k);
    if(on.icon){ctx.beginPath();for(const [x,y] of on.icon)ctx.lineTo(x,y);ctx.closePath();ctx.lineJoin="round";ctx.lineWidth=2.5;ctx.strokeStyle="#fff";ctx.stroke();ctx.fillStyle="#111";ctx.fill();ctx.restore();return}
    ctx.beginPath();for(const [x,y] of [[8,0],[5,-1.3],[2,-1.3],[-2,-7],[-4,-7],[-2,-1.3],[-5,-1.3],[-7,-3.5],[-8,-3.5],[-7,0]])ctx.lineTo(x,y);
    for(const [x,y] of [[-8,3.5],[-7,3.5],[-5,1.3],[-2,1.3],[-4,7],[-2,7],[2,1.3],[5,1.3]])ctx.lineTo(x,y);
    ctx.closePath();ctx.lineJoin="round";ctx.lineWidth=2.5;ctx.strokeStyle="#fff";ctx.stroke();ctx.fillStyle="#111";ctx.fill();ctx.restore();
  }
  function paint(now=0){
    if(!w)return;
    const ratio=canvas.width/w;ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,w,h);
    cx=w/2;cy=h/2;R=Math.min(w,h)*.43*zoom;aim();
    const disc=()=>{ctx.beginPath();ctx.arc(cx,cy,R,0,TAU)};
    const glow=ctx.createRadialGradient(cx,cy,R*.98,cx,cy,R*1.07);glow.addColorStop(0,"rgba(80,150,210,.45)");glow.addColorStop(1,"rgba(80,150,210,0)");
    ctx.fillStyle=glow;ctx.beginPath();ctx.arc(cx,cy,R*1.07,0,TAU);ctx.fill();
    ctx.fillStyle="#cfe5f2";disc();ctx.fill();
    ctx.lineJoin="round";ctx.lineWidth=.6;ctx.strokeStyle="rgba(40,90,130,.22)";outline(grid);
    area(land);ctx.fillStyle="#f7f5ee";ctx.fill();area(mexico);ctx.fillStyle="#bfe3c4";ctx.fill();
    if(zoom>1.8){ctx.lineWidth=.6;ctx.strokeStyle="rgba(0,0,0,.28)";outline(states)}
    ctx.lineWidth=.8;ctx.strokeStyle="#666";outline(land);ctx.lineWidth=1.2;ctx.strokeStyle="#222";outline(mexico);
    const shade=ctx.createRadialGradient(cx-R*.35,cy-R*.4,R*.2,cx,cy,R);shade.addColorStop(0,"rgba(255,255,255,.28)");shade.addColorStop(.55,"rgba(255,255,255,0)");shade.addColorStop(1,"rgba(0,35,70,.34)");
    ctx.fillStyle=shade;disc();ctx.fill();
    const size=clamp(zoom,1,2);
    for(const f of ways){if(f.sea)continue;ctx.lineWidth=1.5;ctx.strokeStyle="rgba(0,20,40,.16)";trail(f,false)}
    for(const f of ways){
      const on=lit&&f.ends.includes(lit)||chosen&&f.ends.includes(chosen);
      ctx.lineWidth=Math.min(5,1.3+f.n*.4);ctx.setLineDash(f.seen?[]:[7,5]);ctx.strokeStyle=on?"#d00":"rgba(25,25,25,.8)";trail(f,true);ctx.setLineDash([]);
    }
    ways.forEach((f,i)=>plane(f,calm?.5:(now/(3500+f.g*4500)+i*.37)%1));
    // Airports facing us; the busiest get their label first, and a label that would cover another is left out
    shown=airports.map(a=>{const [x,y,z]=look(...a.v);return{a,x,y,z,r:(4+1.3*Math.sqrt(a.n))*(.8+.2*size)}}).filter(s=>s.z>.02);
    const marked=s=>s.a.c===lit||s.a.c===chosen,boxes=shown.map(s=>[s.x-s.r,s.y-s.r,s.x+s.r,s.y+s.r]);
    for(const s of [...shown].sort((p,q)=>p.a.n-q.a.n)){ctx.beginPath();ctx.arc(s.x,s.y,s.r,0,TAU);ctx.fillStyle=C[s.a.kind];ctx.fill();ctx.lineWidth=marked(s)?3:1.5;ctx.strokeStyle=marked(s)?"#111":"#fff";ctx.stroke()}
    ctx.font='700 12px "Helvetica Neue",Arial,sans-serif';ctx.textBaseline="middle";ctx.lineWidth=3.5;ctx.strokeStyle="#fff";ctx.fillStyle="#111";
    for(const s of [...shown].sort((p,q)=>marked(q)-marked(p)||q.a.n-p.a.n||p.a.num-q.a.num)){
      const t=s.a.a.iata||s.a.c,tw=ctx.measureText(t).width,own=[s.x-s.r,s.y-s.r,s.x+s.r,s.y+s.r].join();
      const spot=[[s.x+s.r+4,s.y],[s.x-s.r-4-tw,s.y],[s.x-tw/2,s.y+s.r+9],[s.x-tw/2,s.y-s.r-9]].find(([x,y])=>!boxes.some(b=>b.join()!==own&&x<b[2]&&x+tw>b[0]&&y-6<b[3]&&y+6>b[1]));
      if(!spot)continue;
      boxes.push([spot[0],spot[1]-6,spot[0]+tw,spot[1]+6]);ctx.strokeText(t,...spot);ctx.fillText(t,...spot);
    }
  }
  function frame(now){
    pending=0;const dt=Math.min(60,now-last);last=now;
    if(flight){const t=clamp((now-flight.at)/800,0,1),e=t*t*(3-2*t);lon=wrap(flight.lon+flight.dlon*e);lat=flight.lat+flight.dlat*e;zoom=flight.zoom+flight.dzoom*e;if(t===1)flight=null}
    else if(spinning)lon=wrap(lon+dt*.004);
    paint(now);if(!calm)wake();
  }
  const wake=()=>{if(!pending&&running&&visible)pending=requestAnimationFrame(frame)};
  function fly(lo,la,z=zoom){
    spinning=false;la=clamp(la,-85,85);
    if(calm){lon=lo;lat=la;zoom=z}else flight={at:performance.now(),lon,lat,zoom,dlon:wrap(lo-lon),dlat:la-lat,dzoom:z-zoom};
    wake();
  }
  const scale=f=>{spinning=false;flight=null;zoom=clamp(zoom*f,1,9);wake()};
  const near=(x,y,reach)=>shown.map(s=>[Math.hypot(s.x-x,s.y-y)-s.r,s.a]).filter(d=>d[0]<reach).sort((a,b)=>a[0]-b[0])[0]?.[1];
  const at=e=>{const b=canvas.getBoundingClientRect();return[e.clientX-b.left,e.clientY-b.top]};
  const fingers=new Map();let moved=0;
  const gap=()=>{const [a,b]=[...fingers.values()];return Math.hypot(a[0]-b[0],a[1]-b[1])};
  canvas.onpointerdown=e=>{if(!fingers.size)moved=0;fingers.set(e.pointerId,at(e));canvas.setPointerCapture(e.pointerId);spinning=false;flight=null;if(fingers.size>1)moved=99};
  canvas.onpointermove=e=>{
    const p=at(e),o=fingers.get(e.pointerId);
    if(!o){const a=near(...p,8);canvas.style.cursor=a?"pointer":"grab";canvas.title=a?on.name(a):"";if((a?.c??null)!==lit)on.hover(a?.c??null);return}
    if(fingers.size===2){const before=gap();fingers.set(e.pointerId,p);scale(gap()/Math.max(1,before));return}
    fingers.set(e.pointerId,p);moved+=Math.hypot(p[0]-o[0],p[1]-o[1]);
    if(moved>4){canvas.style.cursor="grabbing";lon=wrap(lon-(p[0]-o[0])/R/RAD);lat=clamp(lat+(p[1]-o[1])/R/RAD,-85,85);wake()}
  };
  canvas.onpointerup=e=>{const p=at(e);fingers.delete(e.pointerId);canvas.style.cursor="grab";if(moved<=4){const a=near(...p,e.pointerType==="touch"?18:8);if(a)on.pick(a)}};
  canvas.onpointercancel=e=>fingers.delete(e.pointerId);
  canvas.onpointerleave=()=>{if(lit&&!fingers.size)on.hover(null)};
  // At the zoom limits the wheel scrolls the page as usual
  canvas.addEventListener("wheel",e=>{if(e.deltaY>0?zoom<=1:zoom>=9)return;e.preventDefault();scale(Math.exp(-clamp(e.deltaY,-60,60)*.006))},{passive:false});
  canvas.onkeydown=e=>{
    const step=12/zoom,k={ArrowLeft:[-step,0],ArrowRight:[step,0],ArrowUp:[0,step],ArrowDown:[0,-step]}[e.key];
    if(k){e.preventDefault();spinning=false;flight=null;lon=wrap(lon+k[0]);lat=clamp(lat+k[1],-85,85);wake()}
    else if(e.key==="+"||e.key==="=")scale(1.4);else if(e.key==="-")scale(1/1.4);
  };
  new ResizeObserver(()=>{const b=canvas.clientWidth;if(!b)return;w=b;h=canvas.clientHeight;const d=Math.min(2,devicePixelRatio||1);canvas.width=w*d;canvas.height=h*d;paint(last)}).observe(canvas);
  new IntersectionObserver(e=>{visible=e.at(-1).isIntersecting;wake()}).observe(canvas);
  return{
    set(list,routes){
      airports=list;for(const a of list)a.v=vec(a.a.lon,a.a.lat);
      const by=Object.fromEntries(list.map(a=>[a.c,a]));
      ways=Object.entries(routes).map(([k,r])=>{const ends=k.split(" "),[a,b]=ends.map(c=>by[c].v);if(r.path){const sea=follow(r.path);return{...r,ends,sea,g:sea.s.at(-1)}}return{...r,ends,a,b,g:Math.acos(clamp(a[0]*b[0]+a[1]*b[1]+a[2]*b[2],-1,1))}}).filter(f=>f.g>1e-4&&(f.sea||f.g<3.14));
      if(!by[chosen])chosen=null;paint(last);wake()},
    go(a){chosen=a.c;fly(a.a.lon,a.a.lat,Math.max(zoom,1.6))},
    home(){chosen=null;fly(...HOME,1)},
    zoom:scale,light(c){lit=c;wake()},
    active(v){running=v;if(v)paint(last);wake()},
    chosen:()=>chosen,
  };
}
