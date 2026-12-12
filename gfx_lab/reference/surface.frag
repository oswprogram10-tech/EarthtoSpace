#version 330
in vec3 n,world;
in vec2 tex;
layout(location=0) out vec4 color;
layout(location=1) out vec4 hit;
uniform sampler2D surface,relief,dem,albedo,states;
uniform isampler2D ids;
uniform int mode,style,lens,selected;
uniform vec3 eye,sun,land,ocean,deep,ink,accent,river,coast,sky;
uniform float border,tint,clouds,detail;
int province(vec2 p){
    ivec2 s=textureSize(ids,0);
    return texelFetch(ids,clamp(ivec2(vec2(fract(p.x),p.y)*vec2(s)),ivec2(0),s-1),0).x;
}
vec4 state(int i){ if(i<0) return vec4(0.); return texelFetch(states,ivec2(i%1024,i/1024),0); }
float noise(vec2 p) {
    vec3 t=fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));
    t+=dot(t,t.yzx+33.33);
    return fract((t.x+t.y)*t.z);
}
float grid(vec2 p){
    vec2 q=abs(fract(p-.5)-.5)/max(fwidth(p),vec2(.00001));
    return 1.-smoothstep(.1,.85,min(q.x,q.y));
}
uniform sampler2D localDem;
uniform int localOn;
vec2 tileUV(vec2 t){return (t*vec2(360.,180.)-vec2(260.,60.))/vec2(10.,6.);}
float weight(vec2 a){
    vec2 b=min(a,1.-a);
    return smoothstep(.0,.065,min(b.x,b.y));
}
void main(){
    vec3 N=normalize(n);
    float light=dot(N,sun), facing=clamp(dot(N,normalize(eye-world)),0.,1.);
    float rim=pow(1.-facing,3.);
    vec2 t=tex;
    if(mode==1){
        vec3 dir=normalize(world);
        t=vec2(atan(dir.x,dir.z)*.159154943+.5,.5-asin(clamp(dir.y,-1.,1.))*.318309886);
    }
    ivec2 ij=clamp(ivec2(vec2(fract(t.x),t.y)*vec2(4096,2048)),ivec2(0),ivec2(4095,2047));
    int pixel=ij.x+4096*ij.y+1;
    hit=vec4(float(pixel&255),float((pixel>>8)&255),float(pixel>>16),mode==1?255.:128.)/255.;
    if(mode!=1){
        vec3 base=texture(albedo,t).rgb;
        if(mode==2){
            float v=t.y;
            if((v>.67 && v<.71) || v<.03) discard;
            base=vec3(.92,.8,.62)*(.78+.07*cos(160.*v)+.1*cos(61.*v)-.27*step(.72,v));
            hit=vec4(0.);
            light=abs(light);
        }
        color=vec4(mode==3?base*1.35+.08:base*(.21+.93*sqrt(max(0.,light)))+vec3(.15,.17,.21)*rim,1.);
        return;
    }
    vec2 dx=dFdx(t),dy=dFdy(t);
    dx.x-=round(dx.x); dy.x-=round(dy.x);
    vec4 field=textureGrad(relief,t,dx,dy);
    vec3 natural=textureGrad(surface,t,dx,dy).rgb;
    float km=textureGrad(dem,t,dx,dy).x;
    float shade=field.r-.5;
    if(localOn==1){
        vec2 q=tileUV(t);
        vec2 hi=texture(localDem,q).rg;
        float f=weight(q)*(1.-smoothstep(.14,.28,length(eye)-1.));
        km=mix(km,hi.r,f);
        shade=mix(shade,hi.g*1.62,f);
        natural=mix(natural,vec3(.86,.87,.85),smoothstep(4.9,6.,km)*.68*f);
    }
    int i=province(t);
    vec4 data=state(i);
    bool solid=data.a>0.;
    float depth=smoothstep(0.,5.,-km);
    vec3 base=solid?land:mix(ocean,deep,.18+.82*depth);
    float grain=noise(floor(gl_FragCoord.xy))-.5;
    float high=smoothstep(.15,4.,km);
    float line=grid(t*vec2(24.,12.));
    float contour=1.-smoothstep(.08,.55,abs(fract(km*1.5+.5)-.5)/max(.04,fwidth(km)*1.5));
    if(style==0){
        float hatch=smoothstep(.15,.85,sin(dot(gl_FragCoord.xy,vec2(1.35,.81))));
        base+=vec3(.062*grain+.42*shade);
        if(solid) base-=vec3(.21,.24,.24)*high*(.45+hatch);
        base=mix(base,ink,.13*line);
    }else if(style==1){
        base=mix(base,vec3(.73,.56,.39),high*.75)+shade*.55;
        if(km>.12) base=mix(base,ink,.29*contour);
        base=mix(base,ink,.22*line);
    }else if(style==2){
        if(solid) base=natural*1.06;
        base+=shade*.48;
    }else{
        base+=shade*.45+high*vec3(.21,.29,.28);
        base+=accent*(line*.14+contour*.12*smoothstep(.05,.25,abs(km)));
    }
    if(solid){
        vec3 paint=data.rgb;
        if(lens==7) paint=mix(vec3(.153,.412,.514),vec3(1.,.824,.447),sin(t.y*3.141593));
        base=mix(base,paint,(lens==0?tint:.68));
        base=mix(base,river,min(.9,field.b*1.8)*smoothstep(.09,.75,length(eye)-1.));
    }
    vec2 x=dx*border*.5,y=dy*border*.5;
    ivec4 neighbors=ivec4(province(t-x),province(t+x),province(t-y),province(t+y));
    if(any(notEqual(neighbors,ivec4(i)))){
        vec4 groups=vec4(state(neighbors.x).a,state(neighbors.y).a,state(neighbors.z).a,state(neighbors.w).a);
        if(any(notEqual(groups,vec4(data.a)))){
            bool shore=!solid || any(equal(groups,vec4(0.)));
            base=mix(base,shore?coast:ink,style==2?.57:.75);
        }else if(solid) base=mix(base,ink,detail*.39);
    }
    if(i==selected) base=mix(base,accent,.65);
    base=mix(base,vec3(1.),field.a*clouds*(style==2?.68:.21));
    float day=smoothstep(-.18,.65,light);
    base*=mix(style<2?.65:.32,1.05,day);
    color=vec4(mix(base,sky,rim*.57),1.);
}
