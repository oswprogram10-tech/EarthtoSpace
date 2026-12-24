"""Save-envelope bytes of the existing 5201/5202/5203/5204 sessions (seed 1000, W0 and W3), in three named versions.

PINNED_5F31C86 - written by main 5f31c86 (PR #44), before the LEO ice supply rule. KEPT unchanged: it is the proof that this
                 branch's changes (and everything since) leave every existing envelope as it was when the rule is off.
PINNED_1EDBBD3 - written by main 1edbbd3 (PR #48, "LEO approved ice split": ``shares_exports_by_volume``, only the uncrewed
                 Shackleton start). Exactly two entries differ from the old version: 5201_shackleton_W3 and
                 5204_shackleton_power_W3 (the other eight are equal). The branch proves that this is the only effect:
                 with that one rule switched off the newest code writes PINNED_5F31C86 byte for byte
                 (tests/test_m5b_eligible_sites.py).
PINNED_EVEN_HIRING - written by the branch of docs/bennu_long_staffing_r1_report.md: the people left over by the proportional
                 hiring share go to the building with the largest open share of its jobs, not to the first one in index
                 order. Every W3 entry differs from PINNED_1EDBBD3, no W0 entry does; with the old hiring kernel put back
                 (tests/old_hiring_7f7f2ba.py) the newest code still writes both older tables byte for byte.

A change in any table means an existing save format or an approved rule changed: never part of ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1."""

PINNED_5F31C86 = {
    "5201_shackleton_W0": {
        "sha256": "adf5d2070878328cd8b38563f9b6aebd84c8cd2e3c6ed0cd8bef0b8489a7fdc9",
        "bytes": 10656,
        "state_hash": "0d9157e66af4df7e516c7c65a2017b2f74421e5b9ee74ef7596e1cf7c7b50028"
    },
    "5201_shackleton_W3": {
        "sha256": "dacedae1d4fc467023c73d869e9c53a1482f022d40f97a6839f358a49d3abf56",
        "bytes": 29722,
        "state_hash": "1fcd80bc012af5518faa47589808a3f81b4c40bed81a39876d7ea67244b01a56"
    },
    "5203_arcadia_W0": {
        "sha256": "23597dc4108fe78d9b5b1a46bb1460157175f572f5abb65c3a65ddec58d8d660",
        "bytes": 10580,
        "state_hash": "d32e5bfefd634eae77b20501082f2f48ff44c4a54d0a50ff7d19d64359f3fafc"
    },
    "5203_arcadia_W3": {
        "sha256": "a363dfa0e1397c7aada6ec028191aefbaf7897078b6d853ab00367ba77200f1e",
        "bytes": 30108,
        "state_hash": "f37542fb716cc8451ded0908c4a6a27c0e7e7fdbba29471299ef0c9815d792ff"
    },
    "5202_power_W0": {
        "sha256": "0880214a2c239e8d70fc646d1542577ef6a92fa47ea62270d1f376a189afcef4",
        "bytes": 10460,
        "state_hash": "8630d73321281f86cc5c87ccb8c3417b8165941ef8383a17e7e6a29a1e50e53f"
    },
    "5202_power_W3": {
        "sha256": "7546699e1acf3394855e9cacd96ac764ca4867404379bf505307ce791708c13f",
        "bytes": 29992,
        "state_hash": "ae94ca51c785bac2947077f2514712065ffa4f3104551763ea47a3ed093a0958"
    },
    "5204_shackleton_power_W0": {
        "sha256": "f4a0da6f189a464e6d7c85cc123fa49321cd304769bb96968a5fcc6ad7e68052",
        "bytes": 10675,
        "state_hash": "67ba9ea43e61c41e7fe47914de2e2dbc65a399dd0187171cb61f1b8d8ac3fb62"
    },
    "5204_shackleton_power_W3": {
        "sha256": "00e4cca373b6ee58163024c6e4b21236c276f21e4edd903999673dcb6159fed4",
        "bytes": 29728,
        "state_hash": "b4a56ef5e69d693f1008312a7d0ba870ba1d180b648584753918f39d6e84ac86"
    },
    "5204_arcadia_power_W0": {
        "sha256": "29167e6ad0fda4b8948bb173f62851d2e8098f4cbd34bc7cf55e1a2cd4550229",
        "bytes": 10594,
        "state_hash": "9a0ebebdecd72e19cc61c2ea7d1e44df7a9e20d31326ad841ce316851deb6d8e"
    },
    "5204_arcadia_power_W3": {
        "sha256": "77a1addf8f091a2bb0144c32737333de4291e07858bf63ad7a164a312ba31606",
        "bytes": 30128,
        "state_hash": "167f7bd0228f846d9c3982da2f45658c02a1665a300b72d0e1af3c8e11ff894e"
    }
}

PINNED_1EDBBD3 = {
    "5201_shackleton_W0": {
        "sha256": "adf5d2070878328cd8b38563f9b6aebd84c8cd2e3c6ed0cd8bef0b8489a7fdc9",
        "bytes": 10656,
        "state_hash": "0d9157e66af4df7e516c7c65a2017b2f74421e5b9ee74ef7596e1cf7c7b50028"
    },
    "5201_shackleton_W3": {
        "sha256": "a0f7617fb1810a9ac16beaab746d188e8b66dd452263ee77ee68da5ec346aa4f",
        "bytes": 29726,
        "state_hash": "91c502d5b75fe8ebf1c4ae3284f7d4d674c86610c713d068d56570404cfce6c9"
    },
    "5203_arcadia_W0": {
        "sha256": "23597dc4108fe78d9b5b1a46bb1460157175f572f5abb65c3a65ddec58d8d660",
        "bytes": 10580,
        "state_hash": "d32e5bfefd634eae77b20501082f2f48ff44c4a54d0a50ff7d19d64359f3fafc"
    },
    "5203_arcadia_W3": {
        "sha256": "a363dfa0e1397c7aada6ec028191aefbaf7897078b6d853ab00367ba77200f1e",
        "bytes": 30108,
        "state_hash": "f37542fb716cc8451ded0908c4a6a27c0e7e7fdbba29471299ef0c9815d792ff"
    },
    "5202_power_W0": {
        "sha256": "0880214a2c239e8d70fc646d1542577ef6a92fa47ea62270d1f376a189afcef4",
        "bytes": 10460,
        "state_hash": "8630d73321281f86cc5c87ccb8c3417b8165941ef8383a17e7e6a29a1e50e53f"
    },
    "5202_power_W3": {
        "sha256": "7546699e1acf3394855e9cacd96ac764ca4867404379bf505307ce791708c13f",
        "bytes": 29992,
        "state_hash": "ae94ca51c785bac2947077f2514712065ffa4f3104551763ea47a3ed093a0958"
    },
    "5204_shackleton_power_W0": {
        "sha256": "f4a0da6f189a464e6d7c85cc123fa49321cd304769bb96968a5fcc6ad7e68052",
        "bytes": 10675,
        "state_hash": "67ba9ea43e61c41e7fe47914de2e2dbc65a399dd0187171cb61f1b8d8ac3fb62"
    },
    "5204_shackleton_power_W3": {
        "sha256": "f47c8e536e5b439ef29008e1c7df09508d17aa485632fd558949bdd8a5375f72",
        "bytes": 29737,
        "state_hash": "8659aa8fd2cedc95755eeca8fe9ba71ec55520b9696dafa040de47298af9448b"
    },
    "5204_arcadia_power_W0": {
        "sha256": "29167e6ad0fda4b8948bb173f62851d2e8098f4cbd34bc7cf55e1a2cd4550229",
        "bytes": 10594,
        "state_hash": "9a0ebebdecd72e19cc61c2ea7d1e44df7a9e20d31326ad841ce316851deb6d8e"
    },
    "5204_arcadia_power_W3": {
        "sha256": "77a1addf8f091a2bb0144c32737333de4291e07858bf63ad7a164a312ba31606",
        "bytes": 30128,
        "state_hash": "167f7bd0228f846d9c3982da2f45658c02a1665a300b72d0e1af3c8e11ff894e"
    }
}

PINNED = PINNED_5F31C86  # the name the first versions of the test imported

PINNED_EVEN_HIRING = {
    "5201_shackleton_W0": {
        "sha256": "adf5d2070878328cd8b38563f9b6aebd84c8cd2e3c6ed0cd8bef0b8489a7fdc9",
        "bytes": 10656,
        "state_hash": "0d9157e66af4df7e516c7c65a2017b2f74421e5b9ee74ef7596e1cf7c7b50028"
    },
    "5201_shackleton_W3": {
        "sha256": "4983dae8967705cadb6461e64822a0b7c52d9ba4fa014dec35e5948a9f72d228",
        "bytes": 29746,
        "state_hash": "78e391c3c187fca0054b1a7a0cc8496f0f38accd145517254d911ee4dc89b3e4"
    },
    "5203_arcadia_W0": {
        "sha256": "23597dc4108fe78d9b5b1a46bb1460157175f572f5abb65c3a65ddec58d8d660",
        "bytes": 10580,
        "state_hash": "d32e5bfefd634eae77b20501082f2f48ff44c4a54d0a50ff7d19d64359f3fafc"
    },
    "5203_arcadia_W3": {
        "sha256": "00e4833c6e874feafa75b991fa9285132dfacaf939c43792ad93266a9b59255c",
        "bytes": 30089,
        "state_hash": "d90a05a0cc71752e188790b70c258e0f70acb7450e8074099bb7410ebe034c65"
    },
    "5202_power_W0": {
        "sha256": "0880214a2c239e8d70fc646d1542577ef6a92fa47ea62270d1f376a189afcef4",
        "bytes": 10460,
        "state_hash": "8630d73321281f86cc5c87ccb8c3417b8165941ef8383a17e7e6a29a1e50e53f"
    },
    "5202_power_W3": {
        "sha256": "24ce3e731f372a70193db06612115043389d9f602e6477f603866fb3e1a648b2",
        "bytes": 29972,
        "state_hash": "99b2411b8eddb999ab7f307173d032a9c522c79dff2ce965eb47b0ff537f07c5"
    },
    "5204_shackleton_power_W0": {
        "sha256": "f4a0da6f189a464e6d7c85cc123fa49321cd304769bb96968a5fcc6ad7e68052",
        "bytes": 10675,
        "state_hash": "67ba9ea43e61c41e7fe47914de2e2dbc65a399dd0187171cb61f1b8d8ac3fb62"
    },
    "5204_shackleton_power_W3": {
        "sha256": "e20fe7f9654fc19670110803f7b3afcced367b5d4b86cda4741726c86a5f2faa",
        "bytes": 29751,
        "state_hash": "73c07897293a4140aa108d4999fdc48ab5ebcfa42ea0e0a7add466867bc23de6"
    },
    "5204_arcadia_power_W0": {
        "sha256": "29167e6ad0fda4b8948bb173f62851d2e8098f4cbd34bc7cf55e1a2cd4550229",
        "bytes": 10594,
        "state_hash": "9a0ebebdecd72e19cc61c2ea7d1e44df7a9e20d31326ad841ce316851deb6d8e"
    },
    "5204_arcadia_power_W3": {
        "sha256": "38099b34df7bfdd5febef204c9779c4b67c7ad60cc2a58274d2c7f20218511ed",
        "bytes": 30109,
        "state_hash": "4ab9b259ff707068c36c3f700ceeeff1a597a91ca20ef91a38c297cb06f9fb94"
    }
}
