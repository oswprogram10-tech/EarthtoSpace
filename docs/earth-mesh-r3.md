# Earth R3 local interaction experiment

Base R2 is 276668420cf06d621c4444fddbadc05238241e1d. Use a separate checkout.
Use the same verified optional caches as [R2](earth-mesh-r2.md). NOAA NCEI ETOPO 2022
v1 ice surface, [DOI 10.25921/fd45-gt74](https://doi.org/10.25921/fd45-gt74), CC0 1.0.
No new data, downloads or activation. Run in PowerShell from the checkout with the normal game environment.

```powershell
$env:ETS_EARTH_RELIEF_R1 = 'D:\ets-relief-r1\terrain'
$env:ETS_EARTH_MESH_R2 = 'D:\ets-relief-r2\height'
python -m build.m2_app
```

Omit the mesh variable for the R1 globe. Omit both variables for the standard globe.
R3 keeps R2's scenario mask, map identities and province ownership lookup. It changes no
simulation or save data. Globe hover clears on leave and tracks a stationary pointer after
camera changes. The far view and the standard globe keep their original wheel calculation.

## Near view

The pick shader uses the same front-surface lookup and water test as the color pass.
One RGBA32F sample carries XYZ and the exact dense province index. Mouse moves and
clicks retain their event-time read. A click publishes its current hover before selection.
After a camera or height change, hover clears until a matching sample arrives.
One outstanding read per stream uses a pixel buffer and a zero-timeout OpenGL fence.
Keys include the mesh generation, camera, device size and pixel. Stale results are
discarded. A matching stationary pointer needs no new read. Uncached wheel input
coalesces while waiting for a sample and is cancelled on leave, press or view replacement.

A wheel action projects the resolved geographic point at its changing displayed radius.
The last zoom interval retains full terrain height. The camera can move up to 0.012 radians
from the patch centre during a zoom sequence before the mesh recentres.
A different elevation tile, terrain occlusion, camera clamp or patch reset can still
change the frontmost point. The new visible province always takes precedence.

Existing marker and country anchors use the mesh vertex function and triangle planes.
A batched GPU pass compares their depth to the front surface. Unresolved and hidden
anchors are suppressed. The batch caps at 256 nearby candidates, markers first.
During continuous motion annotations can temporarily disappear until a frame settles.
There are no new map labels.

## Regression

Run `python -m pytest -q tests/test_surface_feedback.py tests/test_earth_mesh.py tests/test_earth_relief.py tests/test_globe_gpu.py tests/test_globe_math.py tests/test_globe_widget.py tests/test_m4_1_globe_ui.py`.

For the Windows repro open the 1836 Earth globe, centre on 27.985 N, 86.925 E,
distance 0.12 with a 626 by 701 logical viewport at 125 percent scaling.
Hover at logical (313,289), wheel out one notch without moving, then click.
Confirm Nepal in hover and details. With the pointer still there, move the view
north to 28.55 N at 0.12 and confirm the Qing hover replaces Nepal. Move to
Tongyeong and back during tile loads. Leave while a read is pending and verify
that no hover returns. Compare against the ID frame, including at the shoreline.
