#version 330
in vec3 pos;
in vec3 normal;
in vec2 uv;
out vec3 n,world;
out vec2 tex;
uniform mat4 matrix;
uniform mat3 frame;
uniform sampler2D dem;
uniform int mode;
uniform float exaggeration;
uniform vec2 patchScale;
uniform sampler2D localDem;
uniform int localOn;
vec2 tileUV(vec2 t){return (t*vec2(360.,180.)-vec2(260.,60.))/vec2(10.,6.);}
float weight(vec2 a){
    vec2 b=min(a,1.-a);
    return smoothstep(.0,.065,min(b.x,b.y));
}
void main(){
    vec3 p=pos;
    n=normal;
    tex=uv;
    if(mode==1){
        if(patchScale.x>0.0){
            p=normalize(frame*vec3(pos.xy*patchScale,1.0));
            n=p;
            tex=vec2(atan(p.x,p.z)*0.159154943+0.5,0.5-asin(clamp(p.y,-1.,1.))*0.318309886);
        }
        float z=textureLod(dem,tex,0.).r;
        if(localOn==1){
            vec2 q=tileUV(tex);
            z=mix(z,textureLod(localDem,q,1.).r,weight(q)*(1.-smoothstep(.14,.28,patchScale.y/.76)));
        }
        p*=1.+max(0.,z)*exaggeration/6371.;
    }
    world=p;
    gl_Position=matrix*vec4(p,1.);
}
