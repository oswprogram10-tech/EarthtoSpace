"""Test helper: anchors for a synthetic copy of the credit record (R4).

The real anchors live in tools/asset_credit_candidates_check.py and only know the six files whose source is known. A
synthetic copy that gives every file a made-up reference can only reach PASS against anchors fixed from that copy
*before* any tampering: that is what this helper builds. It is never used with the real record.
"""

from types import MappingProxyType


def anchors_from(T, doc):
    """Approved, immutable anchors for ``doc`` as it is now (call it before tampering)."""
    out = {}
    for r in doc["rows"]:
        if r["status"] != "CANDIDATE":
            continue
        real = T.ANCHORS.get(r["id"])
        roles = {}
        for f in r["input_files"]:
            page = real.roles[f["role"]].page if real and real.roles.get(f["role"]) else None
            roles[f["role"]] = None if f["reference_sha256"] is None else T.FileAnchor(
                f["expected_file"], tuple(T.approved_urls(f)), f["reference_sha256"], f["reference_bytes"], page)
        out[r["id"]] = T.RowAnchor(r["body_id"], r["source"], MappingProxyType(roles))
    return MappingProxyType(out)
