// Equivalent JS raytracer — same scene/math as examples/raytrace.kat,
// for the honest Kat-vs-JS comparison on site/raytrace.html.
// In Node: node examples/raytrace.js 640 480 2 > render.ppm
"use strict";
const spheres = [
  {cx:0,cy:0.1,cz:-4.2,r:1.15,cr:0.98,cg:0.72,cb:0.05,reflect:0.25,shine:48},
  {cx:-1.75,cy:-0.35,cz:-3.4,r:0.72,cr:0.85,cg:0.88,cb:0.92,reflect:0.85,shine:96},
  {cx:1.65,cy:-0.45,cz:-3.1,r:0.62,cr:0.82,cg:0.16,cb:0.14,reflect:0.15,shine:40},
  {cx:2.6,cy:0.55,cz:-5.6,r:0.9,cr:0.16,cg:0.36,cb:0.85,reflect:0.35,shine:64},
  {cx:-0.95,cy:-0.72,cz:-2.2,r:0.38,cr:0.18,cg:0.72,cb:0.32,reflect:0.2,shine:56},
];
function intersect(o,d){
  let best=null,bestT=1e30;
  for(const s of spheres){
    const ocx=o[0]-s.cx,ocy=o[1]-s.cy,ocz=o[2]-s.cz;
    const b=ocx*d[0]+ocy*d[1]+ocz*d[2];
    const c=ocx*ocx+ocy*ocy+ocz*ocz-s.r*s.r;
    const disc=b*b-c;
    if(disc>0){
      let t=-b-Math.sqrt(disc);
      if(t<0.001)t=-b+Math.sqrt(disc);
      if(t>0.001&&t<bestT){
        bestT=t;
        const px=o[0]+d[0]*t,py=o[1]+d[1]*t,pz=o[2]+d[2]*t;
        let nx=px-s.cx,ny=py-s.cy,nz=pz-s.cz;
        const l=Math.sqrt(nx*nx+ny*ny+nz*nz);nx/=l;ny/=l;nz/=l;
        best={t,nx,ny,nz,cr:s.cr,cg:s.cg,cb:s.cb,reflect:s.reflect,shine:s.shine};
      }
    }
  }
  if(d[1]<-0.0001){
    const t=(-1.1-o[1])/d[1];
    if(t>0.001&&t<bestT){
      const px=o[0]+d[0]*t,pz=o[2]+d[2]*t;
      const check=Math.abs(Math.floor(px)+Math.floor(pz))%2;
      const col=check===1?[0.16,0.16,0.18]:[0.92,0.90,0.84];
      best={t,nx:0,ny:1,nz:0,cr:col[0],cg:col[1],cb:col[2],reflect:0.12,shine:24};
    }
  }
  return best;
}
function inShadow(p,ld,dist){
  for(const s of spheres){
    const ocx=p[0]-s.cx,ocy=p[1]-s.cy,ocz=p[2]-s.cz;
    const b=ocx*ld[0]+ocy*ld[1]+ocz*ld[2];
    const c=ocx*ocx+ocy*ocy+ocz*ocz-s.r*s.r;
    const disc=b*b-c;
    if(disc>0){const t=-b-Math.sqrt(disc);if(t>0.001&&t<dist)return true;}
  }
  return false;
}
function trace(o,d,depth){
  const hit=intersect(o,d);
  if(!hit){const t=0.5*(d[1]+1);return[0.72+0.24*t,0.82+0.14*t,0.98];}
  const p=[o[0]+d[0]*hit.t,o[1]+d[1]*hit.t,o[2]+d[2]*hit.t];
  const n=[hit.nx,hit.ny,hit.nz],alb=[hit.cr,hit.cg,hit.cb];
  const lp=[4,6,-1],tl=[lp[0]-p[0],lp[1]-p[1],lp[2]-p[2]];
  const dist=Math.sqrt(tl[0]*tl[0]+tl[1]*tl[1]+tl[2]*tl[2]);
  const ld=[tl[0]/dist,tl[1]/dist,tl[2]/dist];
  let col=[alb[0]*0.16,alb[1]*0.16,alb[2]*0.16];
  const so=[p[0]+n[0]*0.002,p[1]+n[1]*0.002,p[2]+n[2]*0.002];
  if(!inShadow(so,ld,dist)){
    const diff=Math.max(n[0]*ld[0]+n[1]*ld[1]+n[2]*ld[2],0);
    col=[col[0]+alb[0]*diff*0.95,col[1]+alb[1]*diff*0.95,col[2]+alb[2]*diff*0.95];
    let hx=ld[0]-d[0],hy=ld[1]-d[1],hz=ld[2]-d[2];
    const hl=Math.sqrt(hx*hx+hy*hy+hz*hz);hx/=hl;hy/=hl;hz/=hl;
    const spec=Math.pow(Math.max(n[0]*hx+n[1]*hy+n[2]*hz,0),hit.shine)*0.55;
    col=[col[0]+spec,col[1]+spec,col[2]+spec];
  }
  if(depth>0&&hit.reflect>0.01){
    const dn=d[0]*n[0]+d[1]*n[1]+d[2]*n[2];
    let r=[d[0]-2*dn*n[0],d[1]-2*dn*n[1],d[2]-2*dn*n[2]];
    const rl=Math.sqrt(r[0]*r[0]+r[1]*r[1]+r[2]*r[2]);r=[r[0]/rl,r[1]/rl,r[2]/rl];
    const bounce=trace(so,r,depth-1);
    col=[col[0]*(1-hit.reflect)+bounce[0]*alb[0]*hit.reflect,
         col[1]*(1-hit.reflect)+bounce[1]*alb[1]*hit.reflect,
         col[2]*(1-hit.reflect)+bounce[2]*alb[2]*hit.reflect];
  }
  return col;
}
function renderJS(width,height,aa){
  const aspect=width/height,origin=[0,0.35,0.6];
  const out=new Uint8ClampedArray(width*height*4);
  for(let y=0;y<height;y++)for(let x=0;x<width;x++){
    let r=0,g=0,b=0;
    for(let sy=0;sy<aa;sy++)for(let sx=0;sx<aa;sx++){
      const u=(x+(sx+0.5)/aa)/width,v=(y+(sy+0.5)/aa)/height;
      let d=[(u*2-1)*aspect*0.72,(1-v*2)*0.72,-1];
      const l=Math.sqrt(d[0]*d[0]+d[1]*d[1]+d[2]*d[2]);d=[d[0]/l,d[1]/l,d[2]/l];
      const c=trace(origin,d,3);r+=c[0];g+=c[1];b+=c[2];
    }
    const inv=1/(aa*aa),i=(y*width+x)*4;
    out[i]=Math.min(Math.sqrt(Math.max(r*inv,0)),1)*255+0.5;
    out[i+1]=Math.min(Math.sqrt(Math.max(g*inv,0)),1)*255+0.5;
    out[i+2]=Math.min(Math.sqrt(Math.max(b*inv,0)),1)*255+0.5;
    out[i+3]=255;
  }
  return out;
}
if(typeof module!=="undefined"&&require.main===module){
  const w=parseInt(process.argv[2]||"640"),h=parseInt(process.argv[3]||"480"),aa=parseInt(process.argv[4]||"2");
  const t0=performance.now();
  const px=renderJS(w,h,aa);
  let s=`P3\n${w} ${h}\n255\n`;
  for(let i=0;i<px.length;i+=4)s+=`${px[i]} ${px[i+1]} ${px[i+2]}\n`;
  process.stdout.write(s);
  console.error(`js raytrace ${w}x${h} aa=${aa} in ${Math.round(performance.now()-t0)}ms`);
}
