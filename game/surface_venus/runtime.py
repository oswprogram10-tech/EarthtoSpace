"""Venus geometry, lookup and software ray renderer. No simulation/ownership API."""
from __future__ import annotations
import hashlib
import json
import math
from pathlib import Path

from numba import njit
import numpy as np
from game.geo.schema import pixel_of_latlon
from game.renderer.globe.camera import basis, eye_position, ndc_of_pixel
from game.renderer.globe.picking import surface_hit_at_ndc

ROOT=Path(__file__).resolve().parents[2] / "assets/maps/venus"
WIDTH,HEIGHT=12288,6144
W,NORTH,STEP=186.064453125,6.328125,.0439453125
NO_DATA=-32768

@njit(cache=True)
def _lookup(rowptr,ends,ids,x,y):
    lo=int(rowptr[y])
    hi=int(rowptr[y+1])
    while lo<hi:
        mid=(lo+hi)//2
        if x<ends[mid]:
            hi=mid
        else:
            lo=mid+1
    return ids[lo]

@njit(cache=True)
def _height(lat,lon,world,maat):
    east=lon%360.
    x=int(math.floor((east-W)/STEP))
    y=int(math.floor((NORTH-lat)/STEP))
    if 0<=x<384 and 0<=y<256:
        return maat[y,x],True,y*384+x
    i=min(2047,int(east/360*2048))
    j=max(0,min(1023,int((90.-lat)/180*1024)))
    return world[j,i],False,j*2048+i

@njit(cache=True)
def _shade(a,x,y,k,wrap):
    h,w=a.shape
    v=int(a[y,x])
    l=a[y,(x-1)%w] if wrap or x else v
    u=a[max(0,y-1),x]
    r=a[y,(x+1)%w] if wrap or x<w-1 else v
    d=a[min(h-1,y+1),x]
    dx=((r if r!=NO_DATA else v)-(l if l!=NO_DATA else v))*k
    dy=((d if d!=NO_DATA else v)-(u if u!=NO_DATA else v))*k
    return .42+.58*max(0.,(1.+dx*.85+dy*.8)/math.sqrt(1.+dx*dx+dy*dy))

@njit(cache=True,nogil=True)
def _draw(w,h,eye,r,u,f,t,rowptr,ends,ids,world,maat,palette,borders,selected):
    rgb=np.empty((h,w,3),dtype=np.uint8)
    hits=np.zeros((h,w),dtype=np.int32)
    for j in range(h):
        dy=(1.-2*(j+.5)/h)*t
        for i in range(w):
            dx=(2*(i+.5)/w-1.)*t*(w/h)
            a=f[0]+dx*r[0]+dy*u[0]
            b=f[1]+dx*r[1]+dy*u[1]
            c=f[2]+dx*r[2]+dy*u[2]
            inv=1./math.sqrt(a*a+b*b+c*c)
            a*=inv;b*=inv;c*=inv
            dot=eye[0]*a+eye[1]*b+eye[2]*c
            x=eye[0]-dot*a;y=eye[1]-dot*b;z=eye[2]-dot*c
            q=1.-(x*x+y*y+z*z)
            if q<0.:
                rgb[j,i,0]=10;rgb[j,i,1]=16;rgb[j,i,2]=24
                continue
            hit=math.sqrt(q)
            x-=hit*a;y-=hit*b;z-=hit*c
            lat=math.degrees(math.atan2(y,math.sqrt(x*x+z*z)))
            lon=math.degrees(math.atan2(x,z))
            col=int((lon+180.)%360./360.*WIDTH)%WIDTH
            row=max(0,min(HEIGHT-1,int((90.-lat)/180.*HEIGHT)))
            pid=_lookup(rowptr,ends,ids,col,row)
            hits[j,i]=pid
            val,patch,idx=_height(lat,lon,world,maat)
            if val==NO_DATA:
                light=.85 if (i+j)%9<3 else .59
                k0,k1,k2=73.,95.,119.
            else:
                if patch:
                    light=_shade(maat,idx%384,idx//384,.00145,False)
                else:
                    light=_shade(world,idx%2048,idx//2048,.0008,True)
                color=palette[min(15000,max(0,int(val)+4000))]
                k0,k1,k2=float(color[0]),float(color[1]),float(color[2])
            light*=.49+.51*math.sqrt(hit)
            if selected==pid:
                k0=k0*light*.35+35
                k1=k1*light*.35+160
                k2=k2*light*.35+148
                light=1.
            rgb[j,i,0]=min(255.,k0*light)
            rgb[j,i,1]=min(255.,k1*light)
            rgb[j,i,2]=min(255.,k2*light)
    # Fade only the display color at shared edges. IDs remain integer and
    # identical at all quality levels. The two-pixel stencil softens stair steps.
    if borders:
        for j in range(2,h-2):
            for i in range(2,w-2):
                pid=hits[j,i]
                if pid==0 or pid==selected:continue
                if (pid==hits[j,i-2] and pid==hits[j,i+2] and
                    pid==hits[j-2,i] and pid==hits[j+2,i]):continue
                diff=0
                for dy in range(-2,3):
                    for dx in range(-2,3):
                        if hits[j+dy,i+dx]!=pid:
                            diff+=1
                alpha=max(.48,1.-max(0,diff-5)*.082)
                for channel in range(3):
                    rgb[j,i,channel]=int(rgb[j,i,channel]*alpha)
    return rgb,hits

class Venus:
    """One read-only set of arrays per open surface. Grid ID zero is off-sphere."""
    def __init__(self,folder=ROOT):
        root=Path(folder)
        m=json.loads((root/'surface_runtime_manifest.json').read_text(encoding='utf-8'))
        if (m['schema_version'],m['body_id'],m['lookup']['width'],m['lookup']['height'],m['count'])!=(1,'venus',WIDTH,HEIGHT,246894):
            raise ValueError('금성 지도 형식 오류')
        self.manifest=m
        self.count=m['count']
        for name in ('surface_runtime.npz','terrain/world.i16le','terrain/maat.i16le','terrain/error.u8','terrain/manifest.json'):
            with (root/name).open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=m['sha256'][name]:
                    raise ValueError('검증 실패 '+name)
        with np.load(root/'surface_runtime.npz',allow_pickle=False) as data:
            self.rowptr,self.ends,self.ids,self.area,self.adjptr,self.adj=(data[k] for k in ('rowptr','end','id','area_km2','adjptr','adj'))
        if not (self.rowptr.size==HEIGHT+1 and self.rowptr[0]==0 and self.rowptr[-1]==len(self.ends)==len(self.ids)
            and (np.diff(self.rowptr)>0).all() and (self.ends[self.rowptr[1:]-1]==WIDTH).all()
            and self.ids.min()==1 and self.ids.max()==self.count and len(self.area)==self.count+1
            and len(self.adjptr)==self.count+2 and self.adjptr[-1]==len(self.adj)):
            raise ValueError('금성 지도 범위 오류')
        self.world=np.fromfile(root/'terrain/world.i16le','<i2').reshape(1024,2048)
        self.maat=np.fromfile(root/'terrain/maat.i16le','<i2').reshape(256,384)
        self.error=np.fromfile(root/'terrain/error.u8','u1')
        self.markers=json.loads((root/'terrain/manifest.json').read_text(encoding='utf-8'))['markers']
        channels=np.array([[35,52,73],[84,72,78],[165,89,53],[220,132,70],[240,188,125],[255,242,218]])
        self.palette=np.column_stack([np.interp(np.arange(-4000,11001),[-4000,-1000,0,1000,4000,11000],ch) for ch in channels.T]).astype('u1')
        for array in vars(self).values():
            if isinstance(array,np.ndarray):
                array.flags.writeable=False

    def province_at(self,lat,lon):
        if not math.isfinite(lon) or not -90<=lat<=90:
            raise ValueError('Invalid coordinates')
        x,y=pixel_of_latlon([lat],[lon],WIDTH,HEIGHT)
        start,stop=self.rowptr[y[0]:y[0]+2]
        return int(self.ids[start+np.searchsorted(self.ends[start:stop],x[0],side='right')])

    def neighbors(self,index):
        if not 1<=index<=self.count: raise IndexError(index)
        return self.adj[self.adjptr[index]:self.adjptr[index+1]]

    def describe(self,lat,lon,index=None):
        pid=self.province_at(lat,lon) if index is None else int(index)
        if not 1<=pid<=self.count: raise IndexError(pid)
        v,patch,idx=_height(lat,lon,self.world,self.maat)
        error=int(self.error[idx]) if patch else 0
        return dict(body_id='venus',province_index=pid,id=f'venus:{pid}',area_km2=float(self.area[pid]),
            neighbors=[f'venus:{v}' for v in self.neighbors(pid)],lat=float(lat),lon=float(lon),
            elevation_m=None if v==NO_DATA else int(v),source_grid='maat' if patch else 'world',
            radius_error_m=(error-1)*5 if error else None)

    def render(self,snapshot,size,selected=0,show_borders=True):
        w,h=size
        if not (1<=w<=4096 and 1<=h<=4096): raise ValueError(size)
        rgb,hits=_draw(w,h,eye_position(snapshot),*basis(snapshot),math.tan(math.radians(snapshot.fov_deg)*.5),
            self.rowptr,self.ends,self.ids,self.world,self.maat,self.palette,
            bool(show_borders and snapshot.distance<.88),int(selected))
        return Frame(self,snapshot,rgb,hits)

    def dense_csr(self):
        """Convert to EarthtoSpace's zero-based *body-local* CSR. Never mix with Earth UIDs."""
        return self.adjptr[1:],self.adj-1

    def dense_tile(self,x,y,w,h):
        """Optional conversion for a foreground texture. Wrap longitude at tile boundaries."""
        if not (1<=w<=WIDTH and 0<=y<y+h<=HEIGHT): raise ValueError('Invalid tile')
        cols=(np.arange(w)+x)%WIDTH
        out=np.empty((h,w),np.int32)
        for j in range(h):
            lo,hi=self.rowptr[j+y:j+y+2]
            out[j]=self.ids[lo+np.searchsorted(self.ends[lo:hi],cols,side='right')]-1
        return out

class Frame:
    """The rendered integer attachment is authoritative even on a projection boundary."""
    def __init__(self,surface,snapshot,rgb,hits):
        self.surface=surface
        self.snapshot=snapshot
        self.rgb=rgb
        self.hits=hits

    def pick(self,x,y):
        h,w=self.hits.shape
        if not (0<=x<w and 0<=y<h) or self.hits[y,x]==0: return None
        hit=surface_hit_at_ndc(self.snapshot,*ndc_of_pixel(x,y,w,h),w/h)
        if hit is None: return None
        return self.surface.describe(hit.lat,hit.lon,self.hits[y,x])

def mesh_tile(model,x,y,w=128,h=128):
    """Optional physical mesh export. IDs are per triangle, positions in km.

    Weld by vertex_key, not floating point proximity. Geometry is the reference
    sphere; the separate altimetry layer always retains its no-data mask.
    """
    if not (0<=x<WIDTH and 0<=y<HEIGHT and 1<=w<=512 and 1<=h<=512 and
            y+h<=HEIGHT and x+w<=WIDTH):
        raise ValueError('Tile outside Venus or over 512 cells')
    yy,xx=np.meshgrid(np.arange(y,y+h+1),np.arange(x,x+w+1)%WIDTH,indexing='ij')
    xx[(yy==0)|(yy==HEIGHT)]=0
    keys,idx=np.unique((yy*WIDTH+xx).ravel(),return_inverse=True)
    idx=idx.reshape(h+1,w+1)
    lat=np.pi*(.5-(keys//WIDTH)/HEIGHT)
    lon=2*np.pi*((keys%WIDTH)/WIDTH-.5)
    r=model.manifest['radius_km']
    pos=r*np.column_stack((np.cos(lat)*np.sin(lon),np.sin(lat),np.cos(lat)*np.cos(lon)))
    pos[(keys//WIDTH==0)|(keys//WIDTH==HEIGHT),0::2]=0
    nw,ne,sw,se=idx[:-1,:-1],idx[:-1,1:],idx[1:,:-1],idx[1:,1:]
    # Outward winding. Drop the collapsed polar half of each polar cell.
    tri=np.stack([nw,sw,se,nw,se,ne],axis=-1).reshape(-1,3)
    keep=(tri[:,0]!=tri[:,2])&(tri[:,1]!=tri[:,2])&(tri[:,0]!=tri[:,1])
    pids=np.repeat(model.dense_tile(x,y,w,h).ravel()+1,2)
    return dict(vertex_key=keys.astype('i4'),position_km=pos,triangle=tri[keep].astype('i4'),
                province_index=pids[keep])
