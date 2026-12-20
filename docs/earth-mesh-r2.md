# Earth R2 local experiment

R2 is disabled by default. Use an isolated source checkout with the normal game dependencies.
Keep the R1 cache. Build a second, independent height cache using the same verified R1 ZIPs
and pinned manifest described in [Earth relief R1](earth-relief-r1.md). Neither the R1 checkout
nor its cache needs modification. The following commands run from the R2 repository root.

```powershell
python -m game.renderer.globe.earth_relief D:\EarthZips D:\EarthShading
python -m game.renderer.globe.earth_relief D:\EarthZips D:\EarthHeights --metres
$env:ETS_EARTH_RELIEF_R1 = 'D:\EarthShading'
$env:ETS_EARTH_MESH_R2 = 'D:\EarthHeights'
python -m build.m2_app
```

Use new destinations. Skip the first command if an R1 shading cache already exists.
The signed metre cache uses FP16 and requires all 12 global 4′ rows. Add matching 2′ and 1′
rows before compiling for finer terrain. No data is fetched at run time. NOAA NCEI ETOPO 2022
v1 ice surface, [DOI 10.25921/fd45-gt74](https://doi.org/10.25921/fd45-gt74), CC0 1.0.
The modern DEM supplies elevations only. Scenario data supplies all territories and water.

Choose the Earth globe. Zoom into Tongyeong (34.84 N, 128.43 E) or Everest (27.985 N, 86.925 E).
The final zoom interval from distance 0.22 to 0.12 progressively banks the view to 60 degrees
from vertical and changes displacement from zero to 1.5 times positive elevation. Low-lying
land stays land even at or below sea level. The camera still orbits the geographic target.
The R1 far view stays intact. Exit and clear the height setting to restore R1 on restart.

```powershell
Remove-Item Env:ETS_EARTH_MESH_R2 -ErrorAction SilentlyContinue
python -m build.m2_app
```

For a matched camera control, set ETS_EARTH_MESH_COMPARE to 1 **with** the height cache
enabled. This retains the oblique camera but skips the displacement pass. Clear it for normal R2.

## Implementation and limits

A single indexed 321 × 321 tangent grid (204,800 triangles) follows the camera. One common topology
samples wrapped world heights and the available detail windows. Zero displacement at the outer
edge, at the poles, in mixed coast cells and at water makes the analytic sphere the continuous
fallback. A slope taper uses neighbouring scenario cells. No plate split at the date line.
Surface heights and lighting are a visual approximation. Sub-grid features are not resolved.

A depth-tested RGBA32F target stores the front surface XYZ and facet light. The globe renderer,
review overlay and single-pixel ID pass resolve the same visible coordinates and keep analytic
water pixels. The map itself, country/state assignments and province IDs never change.
The same screen pixel can hit a different province when a ridge occludes the previous surface.
Qt text/marker anchors and the wheel zoom target use the tilted camera's reference sphere,
so small offsets are possible on steep terrain. The CPU-only sphere picker is not a mesh picker.
A failed interactive near GPU pick returns no selection. No save or simulation code changes.

The additional buffers are bounded by a 2560 × 1440 pixel budget, about 70.4 MiB for position
and depth at that cap. There are about 62.6 MiB of height textures plus a 2.35 MiB index buffer
on top of R1. No per-world triangle mesh is retained. One pending height window is read at a
time. R1 and R2 detail may settle at different times. A stationary camera can reuse the last
resolved surface. Missing/corrupt global heights disable R2. Invalid detail drops that level.
Excessive viewport size returns to the spherical view. This has not been evaluated for release.

Run the R1 regression command with tests/test_earth_mesh.py added. Use a fresh environment
without the opt-in variables for the baseline tests.
