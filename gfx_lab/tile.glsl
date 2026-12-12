uniform sampler2DArray localDem;
uniform sampler2D priorDem;
uniform int localOn, fullDepth;
uniform vec2 pages[21],region;
uniform float transition;
vec2 tileUV(vec2 t){return vec2(mod(t.x*360.-180.-region.x+360.,360.),t.y*180.-90.+region.y)/6.;}
// Child pages interpolate from the parent. At a shared edge, both sides
// use the lesser readiness and sample matching cell-centred gutters.
vec4 terrain(vec2 q, float distance, out float amount, out float level){
    vec4 result=vec4(0.);
    amount=level=0.;
    if(any(lessThan(q,vec2(0.)))||any(greaterThanEqual(q,vec2(1.))))return result;
    vec2 edge=min(q,1.-q);
    float cover=smoothstep(0.,.055,min(edge.x,edge.y))*(1.-smoothstep(.16,.28,distance));
    // A fully weighted child erases all parent contributions. Never take
    // this branch while a page is missing or the SSE blend is fractional.
    if(fullDepth>=0){
        int side=1<<fullDepth;
        vec2 at=q*float(side);
        int index=(fullDepth==0?0:fullDepth==1?1:5)+int(at.x)+side*int(at.y);
        amount=cover;
        level=float(fullDepth);
        return textureLod(localDem,vec3((fract(at)*360.+1.)/362.,pages[index].x),0.);
    }
    for(int l=0;l<3;l++){
        int d=1<<l;
        vec2 cell=q*float(d);
        ivec2 xy=ivec2(cell);
        int idx=(l==0?0:l==1?1:5)+xy.x+xy.y*d;
        vec2 page=pages[idx];
        if(page.y<=0.)break;
        vec2 f=fract(cell);
        float blend=page.y;
        if(l>0){
            vec2 b=min(f,1.-f);
            int sx=f.x<.5?-1:1, sy=f.y<.5?-1:1;
            bool lateral=xy.x+sx>=0 && xy.x+sx<d;
            bool vertical=xy.y+sy>=0 && xy.y+sy<d;
            vec2 ramp=smoothstep(vec2(.0),vec2(.055),b);
            if(lateral)blend=min(blend,mix(pages[idx+sx].y,1.,ramp.x));
            if(vertical)blend=min(blend,mix(pages[idx+d*sy].y,1.,ramp.y));
            if(lateral && vertical)blend=min(blend,mix(pages[idx+sx+d*sy].y,1.,max(ramp.x,ramp.y)));
        }else amount=cover*blend;
        vec4 data=textureLod(localDem,vec3((f*360.+1.)/362.,page.x),0.);
        result=mix(result,data,l==0?1.:blend);
        level=mix(level,float(l),blend);
    }
    return result;
}
