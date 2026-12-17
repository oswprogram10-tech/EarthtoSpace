"""Generate before comparison. No legacy chart, derived shoreline, review cells or game grid read."""
from pathlib import Path
import hashlib, json, csv
import numpy as np
from PIL import Image
from collections import Counter

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def reproduce(E, L, tile_dirs, O):
    O.mkdir(exist_ok=False, parents=True)
    paths = [L, E / 'baseline_masks.npz', E / 'candidate_map.npz']
    a = dict(np.load(paths[1]))
    z = np.load(paths[2])['candidate']
    assert a['land'].shape == (2048, 4096)
    m = a['land'] & ~a['drawn'] & (z <= 0) & a['holds']
    pending = {tuple(map(int, k)) for k in zip(*np.where(m & np.isin(a['uid'], [2051, 2053, 4413])))}
    groups = []
    while pending:
        q = [pending.pop()]
        g = set(q)
        for r, c in q:
            for b in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                if b in pending:
                    pending.remove(b)
                    g.add(b)
                    q.append(b)
        groups.append(g)
    main = max(groups, key=len)
    other = {k for g in groups if g != main for k in g if a['uid'][k] in (2053, 4413)}
    print(len(main), len(other))
    keys = sorted(main | other)
    r, c = np.array(keys).T
    step = 360 / 4096
    x = (c + 0.5) * step - 180
    y = 90 - (r + 0.5) * step
    ring = np.array(next((f for f in json.loads(L.read_text(encoding='utf8'))['features'] if str(f['ref']) == '1159110427'))['geometry']['coordinates'][0])

    def samples(axis):
        return np.column_stack((x, y))[:, None, :] + np.array([(i, j) for i in axis for j in axis])[None, :, :] * step
    scale = np.array([111.19536 / np.sqrt(2), 111.19536])
    p = samples([-0.5, 0, 0.5]).reshape(-1, 2)
    u = ring[:-1]
    v = ring[1:]
    edge = (v - u) * scale
    signed = []
    for start in range(0, len(p), 192):
        pts = p[start:start + 192, None, :]
        diff = (pts - u) * scale
        t = np.clip(np.sum(diff * edge, axis=2) / np.sum(edge * edge, axis=1), 0, 1)
        dist = np.sqrt(np.min(np.sum((diff - t[:, :, None] * edge) ** 2, axis=2), axis=1))
        px, py = (pts[:, :, 0], pts[:, :, 1])
        dy = v[:, 1] - u[:, 1]
        inside = (((u[:, 1] > py) != (v[:, 1] > py)) & (px < u[:, 0] + (v[:, 0] - u[:, 0]) * (py - u[:, 1]) / np.where(dy == 0, 1, dy))).sum(1) % 2
        signed.extend(np.where(inside, dist, -dist))
    d = np.array(signed).reshape(-1, 9)
    lo, hi = (d.min(1), d.max(1))
    xx, yy = samples((np.arange(13) - 6) / 13).reshape(-1, 2).T
    gx = np.floor((xx + 180) * 65536 / 360).astype(int)
    gy = np.floor((1 - np.arcsinh(np.tan(np.deg2rad(yy))) / np.pi) * 32768).astype(int)
    elev = np.full(xx.shape, np.nan)
    for tx, ty in sorted(set(zip(gx // 256, gy // 256))):
        nm = f'terrarium-8-{tx}-{ty}.png'
        files = [folder / nm for folder in tile_dirs]
        tile = next((f for f in files if f.exists()))
        paths.append(tile)
        q = (gx // 256 == tx) & (gy // 256 == ty)
        rgb = np.asarray(Image.open(tile).convert('RGB'), float)[gy[q] % 256, gx[q] % 256]
        elev[q] = rgb @ np.array([256, 1, 1 / 256]) - 32768
    assert np.isfinite(elev).all()
    e = elev.reshape(-1, 169)
    emin = e.min(1)
    emax = e.max(1)
    margin = np.where((y < 44.1) | (x > 60.75) & (y < 46.3) | (y > 45.83) & (x > 60.82), 22, 12.5)
    wet = (lo >= margin) & (np.percentile(e, 95, axis=1) <= 44) & (emax <= 46) & (emin >= -15)
    dry = (hi <= -7.5) & (emin >= 63) | (hi <= 0) & (d[:, 4] <= -2) & (emin >= 85) & ((x < 58.6) | (y > 46.05))
    hold_dry = (hi <= -5) & (emin >= 57)
    out = []
    for i, k in enumerate(keys):
        parent = int(a['uid'][k])
        raw = 'water' if k in main and wet[i] else 'dry' if k in main and dry[i] else 'hold'
        if k == (500, 2729):
            assert d[i, 4] > 0
            raw = 'water'
        view = 'water' if raw == 'water' else 'land' if raw == 'dry' else 'out' if parent not in [2053, 4413] else 'land' if hold_dry[i] else 'water'
        out.append(dict(row=k[0], col=k[1], parent=parent, main=int(k in main), center='water' if d[i, 4] > 0 else 'land', baseline=raw, display=view))
    print(Counter(((q['baseline'], q['display']) for q in out)))
    with (O / 'independent.tsv').open('w', encoding='utf8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]), delimiter='\t', lineterminator='\n')
        w.writeheader()
        w.writerows(out)
    (O / 'input.json').write_text(json.dumps({p.name: sha(p) for p in paths + [O / 'independent.tsv']}, indent=2), encoding='utf8')
    expected = json.loads((Path(__file__).resolve().parents[1] / 'docs/sb05/earth-proof.json').read_bytes())['aral_inputs']
    if json.loads((O / 'input.json').read_bytes()) != expected:
        raise ValueError('Model or source hashes differ from the Earth proof')
if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Verify the Aral model using local source inputs.')
    parser.add_argument('pre_grid', type=Path)
    parser.add_argument('historical_lakes', type=Path)
    parser.add_argument('output', type=Path, help='New output directory')
    parser.add_argument('tiles', type=Path, nargs='+')
    args = parser.parse_args()
    reproduce(args.pre_grid, args.historical_lakes, args.tiles, args.output)
