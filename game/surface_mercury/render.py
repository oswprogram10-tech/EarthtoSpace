"""Qt-independent Mercury single-draw renderer. Same ray and camera as the game globe."""
import math
import numpy as np
import moderngl as gl
from game.renderer.globe.camera import basis,eye_position
from game.renderer.globe.gpu import VERTEX_SHADER
from .space import N,FREQ,AMPLITUDE

FRAG="""
#version 330
uniform usampler2D grid;
uniform sampler2D sites;
uniform sampler2D overview;
uniform sampler2D detail;
uniform sampler2D patch;
uniform vec3 eye,side,up,front,freq;
uniform vec2 halfView,size,origin;
uniform float dist,amt,relief;
uniform int selected;
uniform bool borders,picking;
out vec4 color;
const float PI=3.141592653589793;
float angle(float y,float x){
    float a=abs(x), b=abs(y);
    float t=min(a,b)/max(1.e-20,max(a,b));
    bool fold=t>0.2679491924;
    if(fold)t=(1.732050808*t-1.)/(1.732050808+t);
    float v=t*t;
    float r=t*(1.+v*(-1./3.+v*(.2+v*(-1./7.+v/9.))));
    if(fold)r+=PI/6.;
    if(b>a)r=PI*.5-r;
    if(x<0.)r=PI-r;
    return y<0.?-r:r;
}
vec4 getSite(int id,int j){
    int k=(id-1)*9+j;
    return texelFetch(sites,ivec2(k%1024,k/1024),0);
}
// Convex-hull walk from the nearest grid sample to the exact curved cell.
int province(vec3 p,vec2 uv,out float edge){
    ivec2 ij=ivec2(floor(uv*vec2(4096.,2048.)));
    ij.y=clamp(ij.y,0,2047);ij.x=ij.x&4095;
    int id=int(texelFetch(grid,ij,0).x);
    vec3 q=normalize(p+amt*sin(freq.x*p+freq.y*p.yzx+freq.z*p.zxy));
    for(int pass=0;pass<8;pass++){
        vec3 s=getSite(id,0).xyz;
        vec3 diff=s-q;float best=dot(diff,diff);
        int nextId=id;edge=1.;
        for(int j=1;j<=8;j++){
            vec4 t=getSite(id,j);
            if(t.w==0.)break;
            vec3 delta=t.xyz-q;
            float d=dot(delta,delta);
            if(d<best){best=d;nextId=int(t.w);}
            edge=min(edge,.5*(d-dot(diff,diff))/length(t.xyz-s));
        }
        if(id==nextId)break;
        id=nextId;
    }
    return id;
}
vec3 heights(sampler2D tex,vec2 uv,float km,float cosine){
    vec2 stepUV=1./vec2(textureSize(tex,0));
    float z=textureLod(tex,uv,0.).r;
    float x=textureLod(tex,uv+vec2(stepUV.x,0.),0.).r-textureLod(tex,uv-vec2(stepUV.x,0.),0.).r;
    float y=textureLod(tex,uv+vec2(0.,stepUV.y),0.).r-textureLod(tex,uv-vec2(0.,stepUV.y),0.).r;
    return vec3(z,x/(km*2000.*max(.04,cosine)),y/(km*2000.));
}
void main(){
    vec2 ndc=(gl_FragCoord.xy+origin)/size*2.-1.;
    vec3 ray=normalize(front+side*ndc.x*halfView.x+up*ndc.y*halfView.y);
    vec3 foot=eye-dot(eye,ray)*ray;
    float r2=dot(foot,foot);
    if(r2>1.){color=picking?vec4(0.):vec4(.033,.059,.091,1.);return;}
    vec3 p=normalize(foot-sqrt(max(0.,1.-r2))*ray);
    float ca=length(p.xz);
    vec2 ll=vec2(angle(p.x,p.z),angle(p.y,ca))/PI;
    vec2 uv=vec2(.5+.5*ll.x,.5-ll.y);
    float edge;
    int id=province(p,uv,edge);
    if(picking){color=vec4(float(id&255),float(id>>8),0.,255.)/255.;return;}
    vec2 tc=vec2(fract(uv.x+.5),uv.y);
    vec3 h;
    if(dist>1.4)h=heights(overview,tc,10.64389,ca);
    else h=heights(detail,tc,5.321945,ca);
    vec2 local=(tc*vec2(360.,180.)-vec2(138.,38.))/vec2(48.,40.);
    vec2 inside=min(local,1.-local);
    if(dist<1.0 && min(inside.x,inside.y)>0.){
        float fade=smoothstep(0.,.012,min(inside.x,inside.y))*(1.-smoothstep(.38,1.,dist));
        h=mix(h,heights(patch,local,.665243,ca),fade);
    }
    vec3 normal=normalize(vec3(-relief*h.y,-relief*h.z,1.));
    float shade=.48+.65*dot(normal,normalize(vec3(-.56,-.5,.77)));
    vec3 stone=mix(vec3(.15,.31,.39),vec3(.79,.72,.57),smoothstep(-3200.,650.,h.x));
    stone=mix(stone,vec3(.78,.405,.21),smoothstep(450.,3100.,h.x));
    stone=mix(stone,vec3(1.,.89,.69),smoothstep(3000.,4500.,h.x));
    float rim=clamp(-dot(ray,p),0.,1.);
    vec3 base=stone*shade*(.58+.42*sqrt(rim));
    float pixel=2.*halfView.y*length(p-eye)/size.y;
    float line=1.-smoothstep(.16,1.03,edge/max(.000001,pixel));
    if(borders)base=mix(base,vec3(.068,.085,.10),line*.82*(1.-smoothstep(.68,1.7,dist)));
    if(id==selected)base=mix(mix(base,vec3(.28,.91,.89),.48),vec3(.88,1.,1.),line);
    color=vec4(base,1.);
}
"""

class Renderer:
    def __init__(self,ctx,model):
        self.ctx=ctx
        self.prog=ctx.program(vertex_shader=VERTEX_SHADER,fragment_shader=FRAG)
        self.vao=ctx.vertex_array(self.prog,[])
        self.pick_target=ctx.simple_framebuffer((1,1),components=4)
        self.textures=[]
        self.texture_bytes=0
        def texture(name,a,dtype,wrap=False):
            tex=ctx.texture((a.shape[1],a.shape[0]),a.shape[2] if a.ndim==3 else 1,a,dtype=dtype,alignment=1)
            tex.repeat_x=wrap
            tex.repeat_y=False
            tex.filter=(gl.LINEAR,gl.LINEAR) if dtype=='f2' else (gl.NEAREST,gl.NEAREST)
            self.prog[name].value=len(self.textures)
            self.textures.append(tex)
            self.texture_bytes+=a.nbytes
        table=np.zeros((((N*9+1023)//1024)*1024,4),np.float32)
        d=np.arange(N)*9
        table[d,:3]=model.seeds
        table[d,3]=1+np.arange(N)
        row=np.repeat(np.arange(N),np.diff(model.ptr))
        slot=9*row+1+np.arange(len(row))-model.ptr[row]
        table[slot,:3]=model.seeds[model.adj]
        table[slot,3]=model.adj+1
        texture('grid',model.ids,'u2')
        texture('sites',table.reshape(-1,1024,4),'f4')
        for name,a in [('overview',model.world),('detail',model.detail),('patch',model.patch)]:
            texture(name,a.astype('f2')*np.float16(.5),'f2',name!='patch')
        self.prog['freq'].value=FREQ
        self.prog['amt'].value=AMPLITUDE

    def draw(self,target,snapshot,size,selected=0,borders=True,relief=9.,pick=None):
        w,h=size
        side,up,front=basis(snapshot)
        t=math.tan(math.radians(snapshot.fov_deg*.5))
        target.use()
        self.ctx.viewport=(0,0,w,h) if pick is None else (0,0,1,1)
        self.ctx.disable(gl.BLEND|gl.DEPTH_TEST|gl.CULL_FACE)
        for i,tex in enumerate(self.textures):tex.use(i)
        for k,v in dict(eye=tuple(eye_position(snapshot)),side=tuple(side),up=tuple(up),front=tuple(front),
             halfView=(t*w/h,t),size=(w,h),dist=snapshot.distance,relief=relief,
             selected=selected,borders=borders,picking=pick is not None,
             origin=(0,0) if pick is None else (pick[0],h-1-pick[1])).items():
            self.prog[k].value=v
        self.vao.render(vertices=3)

    def pick(self,snapshot,size,x,y):
        if not (0<=x<size[0] and 0<=y<size[1]):return 0
        self.draw(self.pick_target,snapshot,size,pick=(int(x),int(y)))
        rgba=self.pick_target.read(components=4)
        return rgba[0]+256*rgba[1]

    def release(self):
        for t in self.textures:t.release()
        self.pick_target.release()
        self.vao.release()
        self.prog.release()
