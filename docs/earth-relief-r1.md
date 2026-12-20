# Earth globe relief R1 (opt-in experiment)

Use a source checkout with the normal Windows game environment. No runtime network, data in Git,
save migration, launcher changes, or automatic activation. On the 3D Earth view, leave the review
overlay off. The flat fallback is unchanged.

## Offline installation

Put the unmodified Earth-Relief-R1-manifest.json and Earth-15deg-R1-L4-row00.zip through
Earth-15deg-R1-L4-row11.zip together in a directory. Keep the ZIPs unopened. Optionally add any
L2 or L1 latitude rows from the same release, including all twelve per level for global detail.
For example, row03 covers 30–45°N and row04 covers 15–30°N. A complete 4′ basis is mandatory.
Choose a **new** destination every time. An incomplete build without r1.json cannot activate.
The compiler checks the pinned manifest, sizes, ZIP SHA-256s and ETD1 headers.
Use a trusted local output directory. Runtime checks detect accidental corruption, not malicious
replacement of the cache and its index together.

From the repository root in PowerShell with the game's environment active, adjust the two paths.

```powershell
python -m game.renderer.globe.earth_relief D:\EarthZips D:\EarthCacheR1
$env:ETS_EARTH_RELIEF_R1 = 'D:\EarthCacheR1'
python -m build.m2_app
```

To turn off, exit the game and clear the process setting before launching again.

```powershell
Remove-Item Env:ETS_EARTH_RELIEF_R1 -ErrorAction SilentlyContinue
python -m build.m2_app
```

## Rendering and limits

- NOAA NCEI, ETOPO 2022 v1 ice surface, [DOI 10.25921/fd45-gt74](https://doi.org/10.25921/fd45-gt74),
  CC0 1.0. Modern elevation in metres. The R1 manifest SHA-256 is
  f4a55fc9ad71b10909763696693a5b99f692903cd5418e7e52aabb56a4c66b43.
- Hillshade uses halo neighbours and latitude-adjusted metric gradients with a NW light.
  The sphere displacement is zero. Existing ray, ID lookup, camera, hover, coast mask, scenario
  water, owner colours, lines and labels keep their roles. Elevation sign never classifies water.
  The effect applies only to ordinary land fills under the borders. No surface mesh or LOD geometry.
- A 5400 × 2700 R8 wrapped world texture remains visible while a single worker loads at most
  one pending 3 × 3 detail patch. Two RG8 patches at 1350 and 2700 square, plus world and mipmaps,
  total about 42 MiB of additional texture payload before driver overhead. Cache storage ranges from
  14.6 MB to 306.2 MB. Only the compiler reads ZIPs. The largest source row is under 32 MiB.
- Coarse-to-fine blending depends on zoom, angular distance from the camera and availability.
  Longitudes wrap, latitudes clamp, shading fades at poles and incomplete latitude bands.
  On a window change the base can be visible briefly while finer levels arrive. GL uploads run on
  the render thread. Missing or damaged base disables the feature. A damaged detail tile drops
  its level for that renderer session. Restart after repairing the cache.
- Regression command `python -m pytest tests/test_earth_relief.py tests/test_globe_gpu.py tests/test_globe_math.py tests/test_globe_widget.py tests/test_m4_1_globe_ui.py`.
