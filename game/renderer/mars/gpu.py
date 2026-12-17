"""OpenGL 3.3 Mars renderer, one fullscreen triangle, same shader for frame and query."""
import math
import numpy as np
import moderngl
from game.renderer.globe import gpu as stock
from game.renderer.globe.camera import basis, eye_position

# Keep the game's precise atan routine (A02 CPU/GPU parity, including Mesa).
_angles = stock.FRAGMENT_SHADER.split("float atan01",1)[1].split("ivec2 texel_of",1)[0]
FRAGMENT = "#version 330\nfloat atan01" + _angles + """
uniform isampler2D ids;
uniform sampler2D mola, hires;
uniform sampler2D sites;
uniform vec3 eye, rightV, upV, forwardV;
uniform vec2 full, offset, tanFov;
uniform vec4 bounds;
uniform float zoom;
uniform int selected, idMode, showLines;
out vec4 color;

vec2 spin(vec2 v,float a) {
    float c=cos(a), s=sin(a);
    return vec2(c*v.x-s*v.y,s*v.x+c*v.y);
}
vec3 warp(vec3 p){
    p.yz=spin(p.yz,0.00082*sin(193.*p.x));
    p.zx=spin(p.zx,0.00102*sin(151.*p.y));
    p.xy=spin(p.xy,0.00092*sin(226.*p.z));
    p.yz=spin(p.yz,0.00063*sin(307.*p.x));
    p.zx=spin(p.zx,0.00057*sin(343.*p.y));
    p.xy=spin(p.xy,0.00052*sin(461.*p.z));
    p.yz=spin(p.yz,0.00043*sin(538.*p.x));
    p.zx=spin(p.zx,0.00042*sin(628.*p.y));
    return p;
}
vec4 site(int i,int k) {
    int slot=(i-1)*9+k;
    return texelFetch(sites,ivec2(slot%1024,slot/1024),0);
}
int closest(vec3 p,int start,out float gap) {
    float best=10., runner=10.;
    int id=start;
    vec3 first=vec3(0), second=vec3(0);
    for(int k=0;k<9;++k) {
        vec4 v=site(start,k);
        if(v.w<0.5) break;
        vec3 d=v.xyz-p;
        float dist=dot(d,d);
        if(dist<best) {runner=best;best=dist;id=int(v.w);second=first;first=v.xyz;}
        else if(dist<runner){runner=dist;second=v.xyz;}
    }
    gap=(runner-best)/max(.00001,2.*length(second-first));
    return id;
}
float heightAt(vec2 xy,bool detail) {
    if(detail) return textureLod(hires,xy/1024.,0.).r-2550.;
    return textureLod(mola,xy/vec2(2880,1440),0.).r;
}
void main() {
    vec2 coord=gl_FragCoord.xy+offset;
    vec2 ndc=coord*2./full-1.;
    vec3 d=normalize(forwardV+rightV*ndc.x*tanFov.x+upV*ndc.y*tanFov.y);
    vec3 q=eye-dot(eye,d)*d;
    float disc=1.-dot(q,q);
    vec3 p=normalize(q-sqrt(max(0.,disc))*d);
    vec2 ll=lat_lon_deg(p);
    vec2 uv=vec2(fract((ll.y+180.)/360.),clamp((90.-ll.x)/180.,0.,1.));
    ivec2 dim=textureSize(ids,0);
    int uid=texelFetch(ids,min(ivec2(uv*vec2(dim)),dim-1),0).r;
    float gap=1.;
    if(zoom<1.05 || selected>0 || idMode!=0) {
        vec3 t=warp(p);
        for(int passIndex=0;passIndex<4;++passIndex) {
            int refined=closest(t,uid,gap);
            if(refined==uid) break;
            uid=refined;
        }
    }
    if(idMode!=0) {
        if(disc<0.) uid=0;
        color=vec4(float(uid&255),float((uid>>8)&255),float(uid>>16),255.)/255.;
        return;
    }
    vec2 j=vec2((ll.y-bounds.x)/(bounds.z-bounds.x),(bounds.w-ll.x)/(bounds.w-bounds.y));
    bool local=zoom<=0.012 && all(greaterThanEqual(j,vec2(0))) && all(lessThan(j,vec2(1)));
    vec2 xy=local?j*1024.:uv*vec2(2880,1440);
    float z=heightAt(xy,local);
    float dx=(heightAt(xy+ivec2(1,0),local)-heightAt(xy-ivec2(1,0),local))/max(.23,length(p.xz));
    float dy=heightAt(xy+ivec2(0,1),local)-heightAt(xy-ivec2(0,1),local);
    float lift=local?1.2:350.;
    float relief=1.+.48*(dx+dy)/sqrt(dx*dx+dy*dy+lift*lift);
    float a=local?(z+2617.)/174.:(z+6900.)/12400.;
    vec3 rock=mix(vec3(.21,.105,.14),vec3(.77,.335,.175),smoothstep(.01,.56,a));
    rock=mix(rock,vec3(.98,.715,.445),smoothstep(.48,.97,a));
    rock=mix(rock,vec3(1.,.92,.77),smoothstep(.94,1.75,a));
    float light=clamp(.4+.65*dot(p,-forwardV)+.18*dot(p,upV-rightV),.21,1.07);
    vec3 result=rock*relief*light;
    float width=2.*zoom*tanFov.y/full.y/max(.42,sqrt(max(0.,disc)));
    float edges=(1.-smoothstep(.12,1.02,gap/width))*(1.-smoothstep(.40,1.05,zoom));
    result=mix(result,vec3(.14,.075,.065),edges*.88*float(showLines));
    if(selected==uid) {
        result=mix(result,vec3(1.,.76,.36),local?.05:.24);
        result=mix(result,vec3(1.,.94,.72),1.-smoothstep(.35,1.6,gap/width));
    }
    vec3 space=vec3(.031,.055,.086)+vec3(.05,.035,.027)*exp(min(0.,disc*9.));
    color=vec4(mix(space,result,smoothstep(-.5,.5,disc/max(fwidth(disc),1e-10))),1.);
}
"""

class Renderer:
    def __init__(self, ctx, data):
        self.ctx=ctx
        self.prog=ctx.program(vertex_shader=stock.VERTEX_SHADER,fragment_shader=FRAGMENT)
        self.vao=ctx.vertex_array(self.prog,[])
        self.textures=[]
        self.gpu_bytes=0
        def upload(name,a,kind):
            components=a.shape[2] if a.ndim==3 else 1
            t=ctx.texture((a.shape[1],a.shape[0]),components,a,dtype=kind)
            t.filter=(moderngl.NEAREST,moderngl.NEAREST)
            self.prog[name].value=len(self.textures)
            self.textures.append(t)
            self.gpu_bytes+=a.nbytes
        upload("ids",data.start,"i4")
        upload("mola",data.dem[0].astype(np.float16),"f2")
        self.textures[-1].filter=(moderngl.LINEAR,moderngl.LINEAR)
        self.textures[-1].repeat_y=False
        upload("hires",((data.dem[1].astype(np.float32)+25500)*.1).astype(np.float16),"f2")
        self.textures[-1].filter=(moderngl.LINEAR,moderngl.LINEAR)
        self.textures[-1].repeat_x=False
        self.textures[-1].repeat_y=False
        atlas=np.zeros((math.ceil(data.count*9/1024)*1024,4),np.float32)
        slots=atlas[:data.count*9].reshape(-1,9,4)
        slots[:,0,:3]=data.seeds
        slots[:,0,3]=np.arange(1,data.count+1)
        count=np.diff(data.ptr)
        row=np.repeat(np.arange(data.count),count)
        col=1+np.arange(len(row))-data.ptr[row]
        slots[row,col,:3]=data.seeds[data.idx]
        slots[row,col,3]=data.idx+1
        upload("sites",atlas.reshape(-1,1024,4),"f4")
        self.prog["bounds"].value=tuple(data.bounds)
        self.pixel=ctx.simple_framebuffer((1,1),components=4)

    def draw(self,fbo,snapshot,size,selected=0,encode=False,offset=(0,0)):
        fbo.use()
        self.ctx.viewport=(0,0,*fbo.size)
        self.ctx.disable(moderngl.BLEND|moderngl.CULL_FACE|moderngl.DEPTH_TEST)
        for i,t in enumerate(self.textures):
            t.use(i)
        t=math.tan(math.radians(snapshot.fov_deg)*.5)
        r,u,f=basis(snapshot)
        values=dict(full=size,eye=tuple(eye_position(snapshot)),rightV=tuple(r),upV=tuple(u),
            forwardV=tuple(f),tanFov=(t*size[0]/size[1],t),offset=offset,selected=int(selected),
            zoom=snapshot.distance,idMode=int(encode),showLines=int(getattr(self,"borders",True)))
        for key,val in values.items():
            self.prog[key].value=val
        self.vao.render(moderngl.TRIANGLES,vertices=3)

    def pick_pixel(self,snapshot,size,x,y):
        w,h=size
        if not (0<=x<w and 0<=y<h):
            return 0
        self.draw(self.pixel,snapshot,size,encode=True,offset=(x,h-1-y))
        return int.from_bytes(self.pixel.read(components=3),"little")

    def release(self):
        for obj in [self.vao,self.prog,self.pixel,*self.textures]:
            obj.release()
