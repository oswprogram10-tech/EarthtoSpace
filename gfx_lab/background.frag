#version 330
layout(location=0) out vec4 color;
layout(location=1) out vec4 hit;
uniform vec3 halo;
uniform vec2 size;
uniform vec3 glow;
float hash(vec2 p){
    vec3 q=fract(p.xyx*.1031);
    q+=dot(q,q.yzx+33.33);
    return fract((q.x+q.y)*q.z);
}
void main(){
    vec2 p=gl_FragCoord.xy;
    vec2 c=p/size-.5;
    float h=hash(floor(p/5.));
    float s=h>.975?max(0.,1.-length(mod(p,5.)-vec2(1.+fract(h*61.)*3.,1.+fract(h*94.)*3.))*.94):0.;
    float d=abs(length(p-halo.xy)-halo.z);
    vec3 b=vec3(.025,.046,.081)+vec3(.022,.043,.082)*max(0.,1.-length(c)*1.6);
    b+=glow*(.28*exp(-d/6.)+.078*exp(-d/52.))*smoothstep(2.,90.,halo.z);
    color=vec4(b+vec3(.74,.84,1.)*s*(.15+.77*fract(h*397.)),1.);
    hit=vec4(0.);
}
