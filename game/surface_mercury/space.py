"""Static surface math, with the EarthtoSpace globe axes (+Y north, +Z prime meridian)."""
import numpy as np

RADIUS = 2439.4
EARTH_LAND_PROVINCE_AREA_KM2 = 149078979.4 / 79974
N = round(4*np.pi*RADIUS**2/EARTH_LAND_PROVINCE_AREA_KM2)
AMPLITUDE = 0.00104
FREQ = (-41., 264., 97.)

def norm(p):
    return p / np.linalg.norm(p, axis=-1, keepdims=True)

def offset(p):
    a,b,c = FREQ
    x,y,z = np.moveaxis(p,-1,0)
    return AMPLITUDE*np.sin(np.stack((a*x+b*y+c*z, a*y+b*z+c*x, a*z+b*x+c*y),-1))

def warp(p):
    return norm(p+offset(p))

def undo(q):
    """Invert warp by solving p = lambda*q - offset(p) with |p|=1."""
    p=q
    for _ in range(32):
        d=offset(p)
        u=(q*d).sum(-1,keepdims=True)
        p=(u+np.sqrt(1+u*u-(d*d).sum(-1,keepdims=True)))*q-d
    return p

def vector(lat,lon):
    a,b=np.broadcast_arrays(np.deg2rad(lat),np.deg2rad(lon))
    return np.stack((np.cos(a)*np.sin(b),np.sin(a),np.cos(a)*np.cos(b)),axis=-1)

def angles(p):
    return np.stack((np.rad2deg(np.arcsin(np.clip(p[...,1],-1,1))),
                     np.rad2deg(np.arctan2(p[...,0],p[...,2]))),axis=-1)
