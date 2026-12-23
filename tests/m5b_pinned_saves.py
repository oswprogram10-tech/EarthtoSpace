"""Save-envelope bytes of the existing 5201/5202/5203/5204 sessions (seed 1000, W0 and W3), in three named versions.

PINNED_5F31C86 - written by main 5f31c86 (PR #44), before the LEO ice supply rule. KEPT unchanged: it is the proof that this
                 branch's changes (and everything since) leave every existing envelope as it was when the rule is off.
PINNED_1EDBBD3 - written by main 1edbbd3 (PR #48, "LEO approved ice split": ``shares_exports_by_volume``, only the uncrewed
                 Shackleton start). Exactly two entries differ from the old version: 5201_shackleton_W3 and
                 5204_shackleton_power_W3 (the other eight are equal). The branch proves that this is the only effect:
                 with that one rule switched off the newest code writes PINNED_5F31C86 byte for byte
                 (tests/test_m5b_eligible_sites.py).

PINNED_COLONY_R1 - after the approved independence rule (imported alloys/steel count as dependence). The five W3 entries differ
                 from PINNED_1EDBBD3, only in the stored independence scores; with that rule off both older tables come back.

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
# COLONY-R1: imported alloys/steel in the independence score (docs/colony_longrun_rules_r2_report.md). Only the W3 saves differ
# from PINNED_1EDBBD3; with the rule off the test still gets the two older versions byte for byte.
PINNED_COLONY_R1 = {
    "5201_shackleton_W0": {
        "sha256": "adf5d2070878328cd8b38563f9b6aebd84c8cd2e3c6ed0cd8bef0b8489a7fdc9",
        "bytes": 10656,
        "state_hash": "0d9157e66af4df7e516c7c65a2017b2f74421e5b9ee74ef7596e1cf7c7b50028",
    },
    "5201_shackleton_W3": {
        "sha256": "f636ba52a09196acec9ec361d167afb95991e1b92de2703a171cae11bca7208b",
        "bytes": 29732,
        "state_hash": "9929febf10abb4fa7716d898e267bc483125554758230bc9c4b621bf3d8eb95d",
    },
    "5203_arcadia_W0": {
        "sha256": "23597dc4108fe78d9b5b1a46bb1460157175f572f5abb65c3a65ddec58d8d660",
        "bytes": 10580,
        "state_hash": "d32e5bfefd634eae77b20501082f2f48ff44c4a54d0a50ff7d19d64359f3fafc",
    },
    "5203_arcadia_W3": {
        "sha256": "69c5ae652fdddbfd645a95ba0c956d0875cdbf842786094ee6328dc5808f4f09",
        "bytes": 30113,
        "state_hash": "659a345c09b2214bf7ec6e234ee7d069af8120879c63b1b7e95b6a5c04fb85ca",
    },
    "5202_power_W0": {
        "sha256": "0880214a2c239e8d70fc646d1542577ef6a92fa47ea62270d1f376a189afcef4",
        "bytes": 10460,
        "state_hash": "8630d73321281f86cc5c87ccb8c3417b8165941ef8383a17e7e6a29a1e50e53f",
    },
    "5202_power_W3": {
        "sha256": "0c433ac3d1d350fec606504c189de03e259ef6ac8721368ed79802dbff3a55f8",
        "bytes": 29997,
        "state_hash": "e6facfc3ad0e01b8a5129817b0d8fea4970a9d78beda086955cc19457d26dc40",
    },
    "5204_shackleton_power_W0": {
        "sha256": "f4a0da6f189a464e6d7c85cc123fa49321cd304769bb96968a5fcc6ad7e68052",
        "bytes": 10675,
        "state_hash": "67ba9ea43e61c41e7fe47914de2e2dbc65a399dd0187171cb61f1b8d8ac3fb62",
    },
    "5204_shackleton_power_W3": {
        "sha256": "0b146fa3b50142b7a89c8d0217bd2317cc9f0ca05c638d7b2185061e2bef58de",
        "bytes": 29744,
        "state_hash": "dbe3001b66ea9cbfd43543c087c906518e442e977f1897e8f50cd4415949bb3b",
    },
    "5204_arcadia_power_W0": {
        "sha256": "29167e6ad0fda4b8948bb173f62851d2e8098f4cbd34bc7cf55e1a2cd4550229",
        "bytes": 10594,
        "state_hash": "9a0ebebdecd72e19cc61c2ea7d1e44df7a9e20d31326ad841ce316851deb6d8e",
    },
    "5204_arcadia_power_W3": {
        "sha256": "f2954c20deab05c28be42afa05f259a68e445c3c065bde3bb1445103da7b3c11",
        "bytes": 30134,
        "state_hash": "f3b1969e80ce25735234fa72c2b6897853a2f71fe8eca2179ec34729bdfffb4c",
    },
}


PINNED = PINNED_5F31C86  # the name the first versions of the test imported
