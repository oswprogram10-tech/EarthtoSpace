"""Save-envelope bytes of the existing 5201/5202/5203/5204 sessions (seed 1000, W0 and W3), in two named versions.

PINNED_5F31C86 - written by main 5f31c86 (PR #44), before the LEO ice supply rule. KEPT unchanged: it is the proof that this
                 branch's changes (and everything since) leave every existing envelope as it was when the rule is off.
PINNED_1EDBBD3 - written by main 1edbbd3 (PR #48, "LEO approved ice split": ``shares_exports_by_volume``, only the uncrewed
                 Shackleton start). Exactly two entries differ from the old version: 5201_shackleton_W3 and
                 5204_shackleton_power_W3 (the other eight are equal). The branch proves that this is the only effect:
                 with that one rule switched off the newest code writes PINNED_5F31C86 byte for byte
                 (tests/test_m5b_eligible_sites.py).
PINNED_4096_ROWS - the 2035 table of cargo in flight has 4,096 rows instead of 1,024 (docs/cargo_table_full_r1_report.md, option C).
                 Every entry differs, because every save holds the whole table; with 1,024 rows the same code still writes
                 PINNED_1EDBBD3 byte for byte, so nothing else in the format or in these sessions changed.

A change in any of these tables means an existing save format or an approved rule changed: never part of ETS-M5B-ELIGIBLE-EXISTING-SITE-FLOW-R1."""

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

PINNED_4096_ROWS = {
    "5201_shackleton_W0": {
        "sha256": "fda21909aecbe2e7507f014d545c9af89836cfdd96bd29d94a5d35bbf3564cce",
        "bytes": 10765,
        "state_hash": "08028d5f57e2dc3b05ad4dc50a9cb7584d4d25934574ba2ee2e4bc0066e2a54e"
    },
    "5201_shackleton_W3": {
        "sha256": "d37a034e9feaf9a82fd2d59b41f10256011f33e2a14425836090b6623eecc963",
        "bytes": 29869,
        "state_hash": "e4a39392a822aa78645edbc4e95bd2a2c9eac8d845bf244a50a232b03ef9b733"
    },
    "5203_arcadia_W0": {
        "sha256": "42fa89a3111c97886815f51f348411b99705cd3883bed4abbad63630652c994b",
        "bytes": 10685,
        "state_hash": "13eabfafda0c46858999093fcc6db4a8697dfd7c001100b6d7078bc5ed7d36b1"
    },
    "5203_arcadia_W3": {
        "sha256": "7d79fa9e6d5c5e8dd7f4c0ffbefea889a116c1edda146048f9838c958f49ad7e",
        "bytes": 30250,
        "state_hash": "88ffb76ed80910c4d2fd0c18aeecb76a5a97671661d02321db9f45a276a6e2a7"
    },
    "5202_power_W0": {
        "sha256": "77caa1d2ff0c18fb3766b80f65db120a5883adaca7ecd807e5c0721c81c34634",
        "bytes": 10561,
        "state_hash": "c723365ad51d78278ed88f895b6010601d54e2675a9afc0c7055d40146940aa9"
    },
    "5202_power_W3": {
        "sha256": "25f63303247d5aac5e6632e12eb760908c80a88fab8cdb2818f357eb0a6ffc30",
        "bytes": 30138,
        "state_hash": "db8e6c067e84459c45ea45fc497d82f6a06e911d832dcfbb59e5818541c2f9b4"
    },
    "5204_shackleton_power_W0": {
        "sha256": "b44022bed734c3bffd96b0228782b5589dab995092054ec627aad3fc32e58626",
        "bytes": 10785,
        "state_hash": "04990ebfb0e973351d16aefec64b7571efa5751f408d79ba398afb347632c432"
    },
    "5204_shackleton_power_W3": {
        "sha256": "582204ed3edc734bd57e197f0d97d5468a2bc45f7520cf9335890fd42cfce5bb",
        "bytes": 29880,
        "state_hash": "a0604d0237af0c8028822abcbc8f5bd7475bc8ba8b56a657149053e414e995cf"
    },
    "5204_arcadia_power_W0": {
        "sha256": "274de493c3f855d996fa922c7089154c6ff4b8d00e243988bd2bcfc933202d96",
        "bytes": 10705,
        "state_hash": "f0a9f20ed2f466f238f68b4f222a7e318e7d9cc51d671d4887fd643cb5eed537"
    },
    "5204_arcadia_power_W3": {
        "sha256": "c13741cb6254ed4835061f858defd0266d530de530a34175789616986ef345e0",
        "bytes": 30309,
        "state_hash": "8d312e6daeab7be10eead09afe1248c4a64d4173cec84fcdc3e6e4027954546a"
    }
}

PINNED = PINNED_5F31C86  # the name the first versions of the test imported
