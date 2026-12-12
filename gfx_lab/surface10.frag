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
// TILE_FUNCTIONS
uniform int inspect,material,softShore;
uniform vec4 effect,airSheen;
uniform float exponent;
uniform sampler2D priorRelief,priorSurface,lakes;
float ringBand(float r){
    float v=(r-1.18)/1.07;
    return step(.03,v)*step(v,1.)*(1.-step(.67,v)*step(v,.71));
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
            float along=dot(world,sun);
            float shade=step(along,0.)*(1.-smoothstep(.96,1.04,length(world-sun*along)));
            color=vec4(base*(.47+.66*abs(light))*(1.-.82*effect.z*shade),1.);
            return;
        }
        if(mode==3){
            float granules=noise(floor(t*vec2(2300.,1150.)));
            color=vec4(base*(1.56-.53*rim+.11*granules)+vec3(.12,.045,.008),1.);
            return;
        }
        float visibility=1.;
        if(material==3 && abs(sun.y)>.001){
            float a=-world.y/sun.y;
            float r=length((world+sun*a).xz);
            visibility-=.62*ringBand(r)*step(0.,a)*effect.z*effect.w;
        }
        if(material==7)base=vec3(.54,.52,.49);
        if(material==8)base=vec3(.80,.70,.60);
        if(material==4)base=vec3(.88,.89,.92);
        if(material==5){
            vec3 b=floor(world*164.);
            float rough=noise(b.xy+b.z*13.);
            base=vec3(.51,.48,.44)*(.78+.32*rough);
        }
        vec3 air=airSheen.rgb;
        float twilight=smoothstep(-.22,.27,light);
        float glint=pow(max(0.,dot(N,normalize(sun+normalize(eye-world)))),exponent);
        float sheen=airSheen.w;
        vec3 lit=base*(.112+visibility*sqrt(max(.0,light))*.99)+effect.y*sheen*glint*twilight;
        lit+=air*effect.x*(.13+.64*twilight)*(rim+.09);
        color=vec4(lit,1.);
        return;
    }
    vec2 dx=dFdx(t),dy=dFdy(t);
    dx.x-=round(dx.x); dy.x-=round(dy.x);
    vec4 field=textureGrad(relief,t,dx,dy);
    vec3 natural=vec3(0.);
    if(style==2) natural=textureGrad(surface,t,dx,dy).rgb;
    float km=textureGrad(dem,t,dx,dy).x;
    if(transition<1.){
        field=mix(textureGrad(priorRelief,t,dx,dy),field,transition);
        if(style==2)natural=mix(textureGrad(priorSurface,t,dx,dy).rgb,natural,transition);
        km=mix(textureGrad(priorDem,t,dx,dy).x,km,transition);
    }
    float shade=field.r-.5;
    float f=0.,page=0.,mask=field.g;
    vec2 q=tileUV(t);
    if(localOn==1){
        vec4 hi=terrain(q,length(eye)-1.,f,page);
        km=mix(km,hi.r,f);
        if(hi.w>=0.)mask=mix(mask,hi.w,f);
        vec3 slope=normalize(vec3(-hi.y,-hi.z,1.));
        float shadeLocal=dot(slope,normalize(vec3(-.58,.54,.61)))-.61;
        shade=mix(shade,shadeLocal*1.48,f);
        if(style==2){
            float grade=length(hi.yz);
            float snow=smoothstep(4.8,5.9,km)*(1.-smoothstep(.48,1.1,grade));
            natural=mix(natural,vec3(.51,.44,.36),smoothstep(.08,.45,grade)*.43*f);
            natural=mix(natural,vec3(.86,.87,.85),snow*.82*f);
        }
    }
    int i=province(t);
    vec4 data=state(i);
    bool solid=data.a>0.;
    float depth=smoothstep(0.,5.,-km);
    vec3 base=solid?land:mix(ocean,deep,.18+.82*depth);

    float high=smoothstep(.15,4.,km);
    float line=0.;
    if(style!=2)line=grid(t*vec2(24.,12.));
    float contour=0.;
    if(style==1 || style==3)contour=1.-smoothstep(.08,.55,abs(fract(km*1.5+.5)-.5)/max(.04,fwidth(km)*1.5));
    if(style==0){
        float grain=noise(floor(gl_FragCoord.xy))-.5;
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
        base=mix(base,river,min(.9,field.b*1.8)*(.34+.66*smoothstep(.09,.75,length(eye)-1.)));
    }
    // Fractional coverage from the existing filtered land channel.
    // Never use this value to assign a geographic ID or move the pick.
    float shoreZoom=softShore==1 ? 1.-smoothstep(.16,.35,length(eye)-1.) : 0.;
    vec2 x=dx*border*.5,y=dy*border*.5;
    ivec4 neighbors=ivec4(province(t-x),province(t+x),province(t-y),province(t+y));
    if(any(notEqual(neighbors,ivec4(i)))){
        vec4 groups=vec4(state(neighbors.x).a,state(neighbors.y).a,state(neighbors.z).a,state(neighbors.w).a);
        if(any(notEqual(groups,vec4(data.a)))){
            bool shore=!solid || any(equal(groups,vec4(0.)));
            base=mix(base,shore?coast:ink,(style==2?.57:.75)*(shore?1.-shoreZoom:1.));
        }else if(solid) base=mix(base,ink,detail*.39);
    }
    if(shoreZoom>0.){
        float width=max(.055,min(.35,fwidth(mask)*border*.68));
        float band=1.-smoothstep(.0,width+.12,abs(mask-.5));
        float coverage=smoothstep(.1,.9,mask);
        vec3 other=solid?mix(ocean,deep,.18+.82*depth):((style==2?mix(land,natural,.35):land)+shade*.45);
        float incoming=solid?1.-coverage:coverage;
        base=mix(base,other,incoming*shoreZoom);
        base=mix(base,coast,band*shoreZoom*(style==2?.57:.75));
    }
    float lake=textureGrad(lakes,t,dx,dy).x;
    base=mix(base,river,lake*.67);
    if(!solid){
        float gloss=pow(max(0.,dot(N,normalize(sun+normalize(eye-world)))),64.);
        base+=(1.-mask*shoreZoom)*(effect.y*gloss*.18+f*.12*exp(-abs(km)*9.)*vec3(.15,.87,.83));
    }
    if(i==selected) base=mix(base,accent,.65);
    base=mix(base,vec3(1.),field.a*clouds*(style==2?.68:.21));
    float day=smoothstep(-.18,.65,light);
    base*=mix(style<2?.65:.32,1.05,day);
    base=mix(base,sky,rim*.57*effect.x);
    if(inspect==1 && localOn==1){
        vec3 ramp=mix(vec3(1.,.34,.11),vec3(.14,.93,.69),page*.5);
        base=mix(base,ramp,.24*f);
        base=mix(base,ramp,grid(q*4.)*.85);
        base=mix(base,vec3(1.),grid(q));
    }
    color=vec4(base,1.);
}
