"""Mercury static state. Loading never allocates simulation regions or changes saves."""
import hashlib
import json
from pathlib import Path
import math
import numpy as np
from .space import N, warp, vector, undo, norm

ROOT=Path(__file__).resolve().parents[2]/'assets/maps/mercury'

class Surface:
    def __init__(self, root=ROOT):
        self.root=Path(root)
        m=self.manifest=json.loads((self.root/'surface_runtime_manifest.json').read_text(encoding='utf-8'))
        if (m['schema_version'],m['body_id'],m['count'])!=(1,'mercury',N):
            raise ValueError('Wrong surface manifest')
        for name in ('surface_provinces.npz','terrain.npz'):
            with (self.root/name).open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=m['files'][name]['sha256']:
                    raise ValueError(f'Pack checksum mismatch: {name}')
        with np.load(self.root/'surface_provinces.npz',allow_pickle=False) as a:
            grid=a['province_index']
            if grid.dtype!=np.int32 or grid.shape!=(2048,4096) or grid.min()!=1 or grid.max()!=N:
                raise ValueError('Invalid province grid')
            self.ids=grid.astype('uint16')
            self.ptr=a['neighbor_ptr']
            self.adj=a['neighbor_idx']
            self.seeds=a['seed_xyz']
            self.centers=a['center_latlon']
            self.area=a['area_km2']
        with np.load(self.root/'terrain.npz',allow_pickle=False) as a:
            self.world=a['world']
            self.detail=a['global8']
            self.patch=a['caloris']
        self.markers=m['terrain']['markers']
        self.nbytes=sum(x.nbytes for x in vars(self).values() if isinstance(x,np.ndarray))
        for a in vars(self).values():
            if isinstance(a,np.ndarray):a.setflags(write=False)

    @staticmethod
    def uid(i):
        if not 1<=i<=N:raise ValueError(i)
        return f'mercury:{int(i)}'

    def neighbors(self,index):
        self.uid(index)
        return self.adj[self.ptr[index-1]:self.ptr[index]]+1

    def raster(self,lat,lon):
        if not -90<=lat<=90 or not math.isfinite(lon):raise ValueError('Invalid coordinates')
        h,w=self.ids.shape
        return int(self.ids[min(int((90-lat)*(h/180)),h-1),int(((lon+180)%360)*(w/360))%w])

    def index(self,lat,lon):
        """Use the ID texel as a seed and ascend the dual hull to the smooth nearest site."""
        d=self.raster(lat,lon)-1
        q=warp(vector(lat,lon))
        for _ in range(8):
            k=np.r_[d,self.adj[self.ptr[d]:self.ptr[d+1]]]
            s=self.seeds[k].astype('f8')
            p=norm(s)-q
            best=int(k[np.argmin((p*p).sum(axis=1))])
            if best==d:return d+1
            d=best
        raise ArithmeticError('Corrupt neighbor graph')

    def terrain(self,lat,lon):
        if not -90<=lat<=90 or not math.isfinite(lon):raise ValueError('Invalid coordinates')
        x=lon%360
        if 138<=x<186 and 12<lat<=52:
            v=self.patch[int((52-lat)*64),int((x-138)*64)]
            return float(v)*.5,64
        return float(self.detail[min(1439,int((90-lat)*8)),int(x*8)%2880])*.5,8

    def describe(self,lat,lon,index=None):
        i=self.index(lat,lon) if index is None else index
        z,ppd=self.terrain(lat,lon)
        return dict(id=self.uid(i),index=i,lat=float(lat),lon=(float(lon)+180)%360-180,
                    area_km2=float(self.area[i-1]),elevation_m=z,ppd=ppd,
                    neighbors=[self.uid(j) for j in self.neighbors(i)])

    def edges(self,steps=8,chunk=4096):
        """Optional shared vector outlines, emitted in bounded chunks (zero-based owners)."""
        if steps<1:raise ValueError('steps must be positive')
        with np.load(self.root/'surface_provinces.npz',allow_pickle=False) as a:
            q,e,p=a['vertex_xyz'],a['edge_vertex'],a['edge_province']
        t=np.linspace(0,1,steps+1)[None,:,None]
        for i in range(0,len(p),chunk):
            v=q[e[i:i+chunk]]
            yield p[i:i+chunk],undo(norm(v[:,0:1]*(1-t)+v[:,1:2]*t))
