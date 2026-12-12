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
// TILE_FUNCTIONS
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
        if(transition<1.) z=mix(textureLod(priorDem,tex,0.).r,z,transition);
        if(localOn==1){
            float f,l;
            vec4 hi=terrain(tileUV(tex),patchScale.y/.76,f,l);
            z=mix(z,hi.x,f);
        }
        p*=1.+max(0.,z)*exaggeration/6371.;
    }
    world=p;
    gl_Position=matrix*vec4(p,1.);
}
