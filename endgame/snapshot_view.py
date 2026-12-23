"""Read the raw settlement values from a read-only StateSnapshot (what the UI holds), never from the live SimState.

``collect_raw_metrics`` reads SimState attribute names. The snapshot keeps the same facts under a few other names
(``country_codes``, ``region_layers``, ``bldg_ids``, milestone records as sorted tuples) and keeps the population as
per-region sums (``region_pop``: sizes > 0, which is exactly what the collector and the independence model add up).
``SnapshotView`` presents the snapshot under the SimState names and nothing else: no value is computed or changed
here, and the snapshot's arrays stay read-only. tests/test_endgame_ui_raw.py checks that the collector gives the
same result from a snapshot as from the state it was taken from.
"""

from __future__ import annotations

import numpy as np


class SnapshotView:
    """SimState-named, read-only access to a StateSnapshot for ``endgame.raw_metrics.collect_raw_metrics``."""

    __slots__ = ("_s", "country_id", "country_idx_to_code", "country_code_to_idx", "country_uid", "region_id",
                 "region_idx_to_code", "region_layer", "bldg_id", "pop_id", "pop_region_id", "pop_size",
                 "global_milestones", "country_milestones", "country_completed_missions")

    def __init__(self, snap) -> None:
        self._s = snap
        self.country_id = snap.country_ids
        self.country_idx_to_code = list(snap.country_codes)
        self.country_code_to_idx = {t: i for i, t in enumerate(self.country_idx_to_code)}
        self.country_uid = snap.country_uids
        self.region_id = snap.region_ids
        self.region_idx_to_code = list(snap.region_codes)
        self.region_layer = snap.region_layers
        self.bldg_id = snap.bldg_ids
        # One entry per region carrying that region's population sum (sizes > 0).
        n_r = int(snap.region_ids.shape[0])
        self.pop_id = np.arange(n_r, dtype=np.int64)
        self.pop_region_id = np.arange(n_r, dtype=np.int64)
        self.pop_size = snap.region_pop
        self.global_milestones = {k: list(v) for k, v in snap.global_milestones}
        self.country_milestones = {k: list(v) for k, v in snap.country_milestones}
        self.country_completed_missions = {k: list(v) for k, v in snap.country_completed_missions}

    def __getattr__(self, name):  # every other field has the same name in the snapshot
        return getattr(object.__getattribute__(self, "_s"), name)
