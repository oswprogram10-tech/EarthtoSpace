"""R2D-DPLUS-09 D-group release gate v3.3 (Claude). Candidate tool for UD-DPLUS-E1; not an approved product tool.

Version 3.3 changes the release tool only. The release contract (D-RELEASE-CONTRACT/1), the policy schema
(r2d-dplus06-release-policy/2), the policy, the compiler, the inputs and every release byte are unchanged.

Commands and options are the same as the R2D-DPLUS-05/06 gate:
  build   --policy P --inputs DIR --compiler COPY --baselines DIR --root ROOT --label ID [--diagnostic] [--lock-timeout S]
  verify  --root ROOT --label ID [--policy P] [--lock-timeout S]
  recover --root ROOT [--policy P] [--lock-timeout S]
  contract                      print the release contract (JSON) and exit

Validation levels (RELEASE_VALIDATION_CONTRACT.md). Every path (build staging and promoted folder, verify, recover,
journal targets, the build's own recovery) evaluates a release with the same function, evaluate_release():
  L1 structure   the folder, MANIFEST.json and the trusted RELEASE_CONTRACT agree (files, names, types, links, keys)
  L2 integrity   every file matches the manifest hash and the outputs agree with each other: counts, long/36x34,
                 cell_diff, and every R4 and RC row (unique keys, cells read from the long matrix, R4 and RC results
                 recomputed); a self-consistent folder passes L1+L2
  L3 approval    only with a trusted policy: the 7 data outputs equal the approved outputs bound in the policy
                 (SHA-256 and size), INPUT_MANIFEST.json equals the receipt the policy defines, MANIFEST names the
                 policy and the approval reference, the counts equal the policy, and the long-matrix, R4, RC and
                 cell-diff key sets equal the sets derived from the policy's pinned ideologies, laws and compiled
                 constraints. The approved outputs come from the policy, never from the release under test.
  L1+L2 alone never report a release as approved: without --policy the result line says "approval NOT_CHECKED".

R2D-DPLUS-08 changes (R2D-AUDIT-07 D07-A01..A04 under the user-approved contract UD07-01..05; see
FIX08_CHANGE_REPORT.md, RELEASE_STATE_CONTRACT.md, LABEL_RECOVERY_CONTRACT.md and DIAGNOSTIC_REPORT_CONTRACT.md):
  FIX08-01 after a stage C failure the build measures CURRENT again and, when it can be read and names the requested
    version, checks it again under the same policy (L1-L3, the "final CURRENT check"). PUBLISHED_WITH_ERROR (exit 9)
    is reported only when that check passes (UD07-01 A). CURRENT that names the new version but whose check could not
    be completed (read failure) is PUBLISHED_UNVERIFIED; one whose check fails is PUBLISHED_VALIDATION_FAILED; CURRENT
    that cannot be read after the write is PUBLICATION_UNKNOWN and is never reported as changed. These three end with
    exit 10 and name the re-verification and recovery under the approved policy that is required (nothing is rolled
    back). Every stage C failure line also reports the final CURRENT check (APPROVED, NOT_APPROVED, NOT_CHECKED,
    NO_CURRENT or UNKNOWN), so an existing approved release that was kept is told apart from no release.
  FIX08-02 the reads a label's recovery depends on (label folder listing, CURRENT, the version CURRENT names, the
    journal, and the journal target that would restore CURRENT) are all made before any change. A label whose recovery
    stops on such a read failure or on a path-rule problem of its own folders (releases/<label>, diagnostics/<label>)
    is left entirely as it is: CURRENT, journal, temp files, version folders and its own staging under .staging/.
    Other labels are recovered normally. recover prints one "RECOVER STOPPED" line per stopped label and its
    "RECOVER CHANGES" lines include each label's staging entries, all from measured state.
  FIX08-03 a build whose given policy cannot be used (G-POLICY at stage A) writes nothing under ROOT: no lock file, no
    folder, no rejection report (the DPLUS-07 policy-argument contract). Other rejections keep writing their report
    under ROOT/diagnostics/<label>/<run>/ (a diagnostic record, not release state).

R2D-DPLUS-09 changes (R2D-AUDIT-08 D08-A01..A03 under the user-approved contracts UD07-01..05 and UD08-01..03; see
FIX09_CHANGE_REPORT.md, RELEASE_STATE_CONTRACT.md, LABEL_RECOVERY_CONTRACT.md and DIAGNOSTIC_REPORT_CONTRACT.md):
  FIX09-01 a label that has dead staging under ROOT/.staging but no ROOT/releases/<label> entry (a first build that
    died) gets the same label path rule as every other label, before anything is changed. When ROOT/diagnostics/<label>
    is not absent or a plain directory (a file, a symlink, a junction, or a path that cannot be examined) the label is
    stopped (UD07-05): all of its staging stays in place and recover reports RECOVER STOPPED and exits 7. Other labels
    are recovered as before; dead staging of a label whose paths pass the rule is still moved to .failed/ (exit 0).
  FIX09-02 one judgement (recover_judgement) gives recover's exit code and outcome on every return path (normal end,
    error, lock release), from the measured states and what each label's recovery did. A label whose CURRENT this run
    rewrote is "confirmed" only when the rewritten CURRENT was read back and passed L1-L3 (L1+L2 without --policy).
    When the state after a change cannot be confirmed (CURRENT not measurable, the new CURRENT's check not completed,
    or failed) recover exits 10 with the re-verification text (UD08-01), on the normal path too (3.2 returned 7 there).
    A run that rewrote CURRENT and was confirmed, then failed later, exits 9; nothing changed and failed exits 6; on a
    normal end problems left give 7 and none give 0. When labels with a confirmed change and labels whose state is not
    confirmed meet in one run, the exit is 10 and each label's measured result is printed (RECOVER OUTCOME); this order
    is derived from UD08-01 A and is listed for the user's confirmation (USER_DECISIONS_REQUIRED.md UD09-01). The build
    reports a CURRENT changed by its own-label recovery, or by its own steps to another version, as exit 9 only when the
    final CURRENT check is APPROVED; otherwise exit 10 (..._UNVERIFIED / ..._VALIDATION_FAILED). A version conflict
    after the own-label recovery changed CURRENT is judged the same way; an existing version folder that only cannot be
    read is a read failure (exit 6), not a conflict (exit 5). A rejection report that cannot be written no longer ends
    the build with a traceback: the rejection keeps its exit code and the result line says "report not written".
  FIX09-03 the recover summary line counts non-current version folders by what was measured: damaged (contract
    violation confirmed), unreadable (a read failure; the check was not completed; never counted as damaged),
    quarantined in this run. CURRENT that cannot be read is shown as UNKNOWN, not as invalid. Preservation and the
    limited cleaning of UD08-02 are unchanged.

R2D-DPLUS-07 changes (Codex R2D-AUDIT-06 D06-A01..A04; see previous/dplus07_docs/FIX07_CHANGE_REPORT.md):
  FIX07-01 one path rule for the managed root (layout_problems): ROOT, ROOT/releases, .staging, .failed, .quarantine,
    diagnostics, and for a label releases/<label> and diagnostics/<label> must each be absent or a plain directory
    (not a symlink, junction or other reparse point, not a file); ROOT/.gate.lock and .gate.lock.owner absent or a
    regular file. build (stage A, stage B and before writing a rejection report), verify and recover apply the same
    function before anything under ROOT is read, written or cleaned, and again under the lock. A root-level problem
    refuses the whole command with nothing read, written or cleaned (verify/recover 7, build 2 G-LAYOUT); recover
    reports a label folder that breaks the rule and leaves it untouched (7). Missing folders are created one level at
    a time, never through a link (ensure_dir).
  FIX07-02 --policy omitted means no policy; any given value, the empty string included, must load as a policy
    (verify/recover 7, build 4 when it cannot be used). An empty value is never treated as "no policy".
  FIX07-03 the result reports the measured release state. Stage C writes and checks the staging folder before it
    repairs anything (validate before repair); a failure there changes no release state.
    The build's own-label recovery comes next, then promotion. Every build prints a "BUILD RESULT" line computed from
    the label's CURRENT, journal and version folders measured before and after (never from the code path taken):
    REJECTED (stage A/B), NOT_PUBLISHED, NOT_PUBLISHED_AFTER_RECOVERY, RECOVERED_EXISTING, PUBLISHED, ALREADY_CURRENT,
    PUBLISHED_WITH_ERROR, ALREADY_CURRENT_WITH_ERROR, RECOVERED_EXISTING_WITH_ERROR or DIAGNOSTIC_WRITTEN, with the
    CURRENT/journal/version-folder changes and the own-label recovery (APPLIED, NO_ACTION or NONE); the state right
    after the recovery is measured too, so a CURRENT restored by recovery is never reported as a publication.
    recover prints "RECOVER CHANGES" the same way.
    Exit 9 (new): CURRENT was changed by this command (published, or restored by recovery) and a later step failed;
    exit 6 now always means CURRENT was not changed by this command (the journal or an unreferenced version folder may
    have been added: the result line says so).
  FIX07-04 a read failure is not damage. read_pointer/read_journal tell a missing file (P-MISSING/J-MISSING), a file
    that cannot be read (P-IO/J-IO, also when lstat fails) and corrupt content apart. recover leaves a label untouched
    when its folder, CURRENT, journal or CURRENT's version folder cannot be read (7, state preserved) and never
    quarantines a version folder whose only problem is a read failure; build stops before staging when its label's
    control state cannot be read (6, nothing changed). When the gate replaces CURRENT or the journal it keeps the
    POSIX mode bits of the file it replaces. Every result line names the SHA-256 of the policy bytes used.

R2D-DPLUS-06 changes (Codex R2D-AUDIT-FIX D05-A01..A06; see previous/dplus06_docs/PATCH_REPORT.md):
  FIX-06-01 a given policy is applied on every path: verify, recover, the build's own recovery, staging and promotion.
    A label outside the policy's allowlist is reported and its CURRENT, journal and versions are left untouched; a
    damaged CURRENT is restored only to a journal target that passes L1-L3 under that same policy; an intact CURRENT
    that is not approved under the policy is reported and left as it is. A policy that cannot be read or fails the
    policy schema is an error (verify/recover 7, build 4); it is never replaced by "no policy".
  FIX-06-02 build order: A) request checks without the lock (policy, label, input/compiler/baseline hashes, paths);
    B) lock, then the same checks again on bytes read once and kept (inputs changed while waiting = exit 4);
    input values, structure, compile, semantic and approved-output checks; C) staging, L1-L3 of the staging folder
    (DPLUS-07: before the recovery of the build's own label under the same policy), promotion, journal, CURRENT. A
    rejected request (exit 1-4) changes no CURRENT, journal, release folder, other label or staging; it writes only
    its own report under ROOT/diagnostics/<label>/<run>/ while holding the lock (the report is not release state).
  FIX-06-03 L3 approval binding (policy approved_outputs, schema r2d-dplus06-release-policy/2).
  FIX-06-04 L2/L3 key and result checks of r4_pairs.csv and rc_results.csv (duplicates, missing, extra, renamed,
    reversed rows; R4 dS/kind and RC results recomputed from the long matrix; key sets from the policy, not the CSV).
  FIX-06-05 typed validation of every JSON control file and the policy before use (no traceback for a JSON root
    list, files as an integer, nested wrong types); the journal and CURRENT must be regular files; expected I/O errors
    are reported as contract failures (exit 7) with nothing changed. Unexpected internal errors still end with a
    traceback and exit 1: they are not hidden.
  FIX-06-06 verify checks every version folder of the label: a non-current folder that fails L1/L2 makes verify exit 7
    (CURRENT's own result is printed separately; verify stays read-only). recover moves such folders to .quarantine/
    when CURRENT is valid under the policy given (when CURRENT is not valid, folders named by CURRENT or the journal
    stay in place as evidence) and prints the re-verification of every label it handled. A non-current folder that
    is intact but not approved under the given policy is reported, kept, and never promoted.
  Without --policy: verify checks L1+L2 and prints "approval NOT_CHECKED" (exit 0 never means approved); recover removes
    temp files of dead runs, moves dead staging to .failed/ and quarantines damaged non-current folders when CURRENT
    passes L1+L2, but never writes CURRENT (a damaged CURRENT is reported, exit 7): restoring CURRENT needs --policy.

Unchanged from R2D-DPLUS-05/06: release contract D-RELEASE-CONTRACT/1 (8 outputs + MANIFEST.json + COMPLETE), root lock
(FIX-02), CURRENT form and hash-chained journal (FIX-03), exact 0.5-grid anchor checks (FIX-04), compile and outputs,
policy schema v2. Release bytes do not depend on the gate version.
Not claimed: durability after power loss or an OS crash; atomicity beyond the operating system's rename/replace;
  network file systems, several hosts sharing one root, macOS (not run); mixing this gate with older gates (they do
  not take the lock); protection of the release root against a writer that bypasses the gate, including a path
  replaced while a command runs (the checks see the state at the time they run); the policy file itself is the trust
  root (D-A05, D06-L01: pin its SHA-256 outside the release, see POLICY_APPROVAL_PROCEDURE.md).
Test hook (only with environment D_GATE_TEST_MODE=1): D_GATE_TEST_FAULT=<stage>, D_GATE_TEST_FAULT_MODE=raise|exit,
  stages locked, compile, staging, write_file, manifest, validate, pre_promote, mid_promote, journal, pointer, post_pointer,
  unlock.
R2D-DPLUS-10 (gate 3.4, DEC-0258 option A "the whole collision set is held"):
  FIX10-01 (D09-O02, D10-F01): before anything is changed, recover and build identify every label name of the root in a
    collision relation: two names equal after normalisation (NFC + casefold), or a name the file system resolves to an
    entry of ROOT/releases or ROOT/diagnostics listed under another spelling (a case-insensitive volume such as
    default NTFS). Every label of such a set is held: recover reads nothing of it for repair and changes nothing of it
    (CURRENT, journal, temp files, version folders, staging; "RECOVER HELD", exit 7 when nothing else decides), build
    publishes nothing for it (G-COLLISION, exit 2, nothing written under ROOT). Labels outside a set are recovered as
    before. Original spellings are kept: the normalised name only groups names; approvals are looked up by the exact
    name and nothing is renamed. There is no automatic release of a hold (the names are resolved by hand).
  FIX10-02 (D10-F02): a staging owner that is not an entry of ROOT/releases under its exact spelling is measured as
    having no label folder; it is never measured through another entry the file system resolves it to.
  FIX10-03 (D10-F03): with no ROOT/releases folder the staging of every owner is still measured (a recover that moves
    it reports the move).
  FIX10-04 (D09-O01): build --diagnostic that cannot write its report ends DIAGNOSTIC_NOT_WRITTEN, exit 6 (a write
    failure; CURRENT is never changed by a diagnostic build), instead of a traceback (exit 1).
UD10-05 B (gate 3.5, approved 2026-12-13 with UD10-01..07; the other six decisions keep the gate 3.4 behaviour):
  verify, under the root lock, after its policy, layout and lock checks and before anything is read, identifies the
  label name with the same collision rules as recover and build (UD10-01 equivalence, UD10-02 participants, UD10-07
  uncertainty). A label in a collision set found under ROOT ends "V-COLLISION", exit 7, even when the release read
  under the approved spelling is valid; a name whose identity cannot be established ends "V-IDENTITY", exit 7 (not a
  confirmed collision, never a success). No CURRENT, approval or OK is printed for a held name and nothing is written.
  The check runs again after the release is read; a spelling that appeared meanwhile discards the result (exit 7).
  A label with no collision and no unknown identity verifies as before (same output, same exit code). Names that only
  the policy and the request spell are not a collision; an unknown name outside the label's set does not hold it.
Exit codes: 0 released / already current / diagnostic written / verify OK / recover clean, 1 compile-semantic-consumer-
  output or approved-output error (and unexpected internal errors), 2 structure, argument, input value or root layout
  error, or (gate 3.4) a label collision set held by build, 3 id not releasable, 4 input or policy mismatch or unusable policy, 5 version conflict, 6 write or promotion
  failure with CURRENT not changed by this command, 7 verify failed or recovery could not repair or a given policy is
  unusable or the root layout is not supported (verify/recover) or (gate 3.5) the verified label name is held
  (V-COLLISION, V-IDENTITY), 8 root lock not acquired, 9 CURRENT was changed by
  this command (published or restored), the change is confirmed by this command's own check, and a later step failed,
  10 (DPLUS-08; DPLUS-09 for recover and for the own-label recovery of build) the release state after this command is
  not confirmed: CURRENT could not be read after a write (publication unknown), or a CURRENT this command changed
  (published, restored or rewritten) could not be checked or failed its check, or the state after a recover could not
  be measured; it takes priority over 0, 5, 6, 7 and 9; re-verify and recover under the approved policy.
"""
import argparse
import contextlib
import csv
import errno
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import stat
import sys
import time
import traceback
import types
import unicodedata
import uuid
from fractions import Fraction

GATE_VERSION = ("r2d-ud10-05-release-gate/3.5 (release tool only; release contract, policy schema and data unchanged; "
                "verify holds label collision sets: UD10-05 B)")
POLICY_SCHEMA = "r2d-dplus06-release-policy/2"
STATUS = "RELEASE_CANDIDATE_NOT_APPROVED"
TIERS = ("core", "explicit", "tag", "vector", "none")
SUF = {"core": "C", "explicit": "E", "tag": "T", "vector": "V", "none": ""}
MANIFEST_NOTE = ("D static release candidate for independent audit; not the user's final D approval and "
                 "not a canonical product file.")
VERSION_RULE = "folder name = first 16 hex of SHA-256(MANIFEST.json)"

# ---------------------------------------------------------------- trusted release contract (FIX-01, unchanged)
RELEASE_CONTRACT = {
    "id": "D-RELEASE-CONTRACT/1",
    "source": "R2D-DPLUS-04 release_gate_v2.py OUTPUTS (the 8 outputs of version 64454a3434761450, audited by Codex "
              "R2D-AUDIT-FINAL) + the 2 control files; defined in this file, not read from a manifest or a policy",
    "required_outputs": ["dlaw_dplus_matrix_long.csv", "dlaw_dplus_matrix_36x34.csv", "dlaw_dplus_cell_diff.csv",
                         "r4_pairs.csv", "rc_results.csv", "counts.json", "validation.log", "INPUT_MANIFEST.json"],
    "control_files": ["MANIFEST.json", "COMPLETE"],
    "control_rules": {"MANIFEST.json": "lists exactly the 8 outputs (path, sha256, bytes); never lists itself or COMPLETE",
                      "COMPLETE": "exactly SHA-256(MANIFEST.json) + LF, ASCII"},
    "layout": "one flat folder named with the first 16 hex of SHA-256(MANIFEST.json); exactly the 8 outputs and the 2 "
              "control files; regular files only; no subfolders, links, junctions or other entries",
    "manifest_keys": ["config_approval", "counts", "files", "label", "note", "policy_sha256", "release_contract",
                      "status", "version_rule"],
    "file_entry_keys": ["bytes", "path", "sha256"],
    "input_manifest_keys": ["baseline", "compiler_sha256", "input_files", "label", "policy_sha256"],
    "pointer": {"file": "releases/<label>/CURRENT", "keys": ["label", "manifest_sha256", "status", "version"],
                "status": STATUS, "form": "canonical JSON (sort_keys, indent 1, UTF-8, LF)"},
    "journal": {"file": "releases/<label>/JOURNAL.jsonl",
                "keys": ["event", "label", "manifest_sha256", "prev_record_sha256", "prev_version", "seq", "version"]},
    "label_dir_entries": "CURRENT, JOURNAL.jsonl, version folders; CURRENT.tmp.<run> and JOURNAL.jsonl.tmp.<run> only "
                         "while the lock holder writes them",
    "validation_levels": {
        "L1_structure": "folder, MANIFEST.json and this contract agree (names, types, links, keys, entry form)",
        "L2_integrity": "manifest hashes; counts, long/36x34, cell_diff; r4_pairs and rc_results rows unique, cells "
                        "equal to the long matrix, R4 dS/kind and RC result recomputed",
        "L3_approval": "with a trusted policy only: approved output SHA-256/size bound in the policy (7 data outputs), "
                       "INPUT_MANIFEST receipt, policy SHA, approval reference, counts, key sets derived from the "
                       "policy's pinned ideologies, laws and compiled constraints",
        "rule": "L1+L2 never report approval; without a policy approval is NOT_CHECKED"},
    "approval_binding": {"policy_schema": "r2d-dplus06-release-policy/2",
                         "bound_outputs": ["dlaw_dplus_matrix_long.csv", "dlaw_dplus_matrix_36x34.csv",
                                           "dlaw_dplus_cell_diff.csv", "r4_pairs.csv", "rc_results.csv", "counts.json",
                                           "validation.log"],
                         "receipt": "INPUT_MANIFEST.json is rebuilt from the policy and compared byte for byte"},
}
OUTPUTS = list(RELEASE_CONTRACT["required_outputs"])
CONTROL = list(RELEASE_CONTRACT["control_files"])
DATA_OUTPUTS = list(RELEASE_CONTRACT["approval_binding"]["bound_outputs"])
POINTER_KEYS = RELEASE_CONTRACT["pointer"]["keys"]
JOURNAL = "JOURNAL.jsonl"
JOURNAL_KEYS = RELEASE_CONTRACT["journal"]["keys"]
LOCK_FILE = ".gate.lock"
LOCK_OWNER = ".gate.lock.owner"
DEFAULT_LOCK_TIMEOUT = 60.0
LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9])?$")
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}
HEX16 = re.compile(r"^[0-9a-f]{16}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
ZERO64 = "0" * 64
LONG_HEAD = ["ideology", "law", "score", "tier", "valid"]
R4_HEAD = ["ideology", "category", "current_law", "new_law", "current_cell", "new_cell", "dS", "kind"]
RC_HEAD = ["id", "ideology", "better", "op", "worse", "better_cell", "worse_cell", "result"]
DIFF_HEAD = ["ideology", "law", "before_baseline_F-111-R1", "after_release", "ref", "check"]
RC_OPS = (">", ">=", "==")
RESERVED_LABEL_ENTRIES = ("CURRENT", JOURNAL)


class Fault(Exception):
    pass


class LockBusy(Exception):
    pass


class PolicyError(Exception):
    """A given policy could not be used. args[0] is the list of problems."""


def fault(stage):
    if os.environ.get("D_GATE_TEST_MODE") == "1" and os.environ.get("D_GATE_TEST_FAULT") == stage:
        if os.environ.get("D_GATE_TEST_FAULT_MODE", "raise") == "exit":
            os._exit(97)
        raise Fault(f"injected fault at {stage}")


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    with open(p, "rb") as f:
        return sha_bytes(f.read())


def read_bytes(p):
    with open(p, "rb") as f:
        return f.read()


def jload(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def jbytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def _no_dup(pairs):
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"duplicate key {k!r}")
        d[k] = v
    return d


def _no_const(x):
    raise ValueError(f"non-finite number {x}")


def strict_json(raw):
    """Release control files and the policy: UTF-8 JSON, no duplicate keys, no NaN/Infinity."""
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dup, parse_constant=_no_const)


def input_json_bytes(raw):
    """Input files: duplicate keys refused (they would hide a value); NaN/Infinity parsed so the value checks report them."""
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dup)


def input_json(p):
    with open(p, "rb") as f:
        return input_json_bytes(f.read())


def fsync_dir(d):
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return  # Windows cannot open a directory this way; not claimed there
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_bytes(path, data, inject=False):
    with open(path, "wb") as f:
        if inject and os.environ.get("D_GATE_TEST_MODE") == "1" and os.environ.get("D_GATE_TEST_FAULT") == "write_file":
            f.write(data[: len(data) // 2])
            f.flush()
            fault("write_file")
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def replace_file(path, data, run, stage=None):
    """temp file in the same folder, fsync, one os.replace, fsync of the folder where the platform allows it."""
    tmp = f"{path}.tmp.{run}"
    write_bytes(tmp, data)
    # FIX07-04: replacing a file keeps its permissions. POSIX: the mode bits of the file being replaced are copied to
    # the new file before the replace (a new file keeps the process default). Windows has no mode bits to carry over.
    if os.name != "nt":
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        if st is not None and stat.S_ISREG(st.st_mode):
            os.chmod(tmp, stat.S_IMODE(st.st_mode))
    if stage:
        fault(stage)
    os.replace(tmp, path)
    fsync_dir(os.path.dirname(path))


def load_module(path):
    spec = importlib.util.spec_from_file_location("d_copy_gate_v2", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def load_module_bytes(raw, path):
    """FIX-06-02: the compiler is executed from the exact bytes whose SHA-256 was checked under the lock."""
    m = types.ModuleType("d_copy_gate_v2")
    m.__file__ = os.path.abspath(path)
    exec(compile(raw, m.__file__, "exec"), m.__dict__)  # noqa: S102 - the pinned compiler copy is the code under test
    return m


def canon_ideologies(src):
    return sha_bytes(json.dumps([[i["ordinal"], i["id"], i["vector"]] for i in src["ideologies"]],
                                separators=(",", ":")).encode("utf-8"))


def cell_text(c):
    return f"{c[0]:.2f}{SUF[c[1]]}" if c[2] else "NS"


def read_baseline_bytes(raw):
    out = {}
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8"))):
        v = r["valid"] == "true"
        out[(r["ideology"], r["law"])] = cell_text((float(r["score"]), r["tier"], v))
    return out


def read_baseline(path):
    return read_baseline_bytes(read_bytes(path))


def list_files(d):
    out = []
    for root, _, files in os.walk(d):
        for n in files:
            out.append(os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/"))
    return sorted(out)


# ---------------------------------------------------------------- path safety
def label_ok(label):
    return isinstance(label, str) and bool(LABEL_RE.match(label)) and label.split(".")[0].upper() not in WIN_RESERVED


def is_link(p):
    """symbolic link, Windows junction or any other reparse point."""
    try:
        st = os.lstat(p)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    isj = getattr(os.path, "isjunction", None)
    if isj is not None and isj(p):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def inside(root, p):
    r, q = os.path.realpath(root), os.path.realpath(p)
    try:
        return os.path.commonpath([r, q]) == r and q != r
    except ValueError:
        return False


def norm_name(n):
    return unicodedata.normalize("NFC", n).casefold()


# ---------------------------------------------------------------- managed root layout (FIX07-01)
LAYOUT_DIRS = ("releases", ".staging", ".failed", ".quarantine", "diagnostics")
CREATED_LAYOUT_DIRS = (".staging", ".failed", ".quarantine", "releases")
ROOT_FILES = (LOCK_FILE, LOCK_OWNER)


class LayoutError(Exception):
    """A managed path of the root is not a supported plain directory or regular file. args[0] is the list of problems."""


def path_kind(p):
    """What is at p, without following anything: 'missing', 'link' (symlink, junction or other reparse point), 'dir',
    'file', 'other', or 'io:<error>' when p cannot be examined (a read failure, never reported as missing)."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return "missing"
    except OSError as x:
        return "io:" + type(x).__name__
    if stat.S_ISLNK(st.st_mode) or is_link(p):
        return "link"
    if stat.S_ISDIR(st.st_mode):
        return "dir"
    if stat.S_ISREG(st.st_mode):
        return "file"
    return "other"


def describe_kind(k):
    if k.startswith("io:"):
        return f"not examinable ({k[3:]})"
    return {"link": "a link, junction or reparse point", "dir": "a directory", "file": "a file", "missing": "missing",
            "other": "a special file"}.get(k, k)


def layout_problems(root, label=None):
    """FIX07-01: the one path rule of the managed root. build (stage A, stage B, and before a rejection report is
    written), verify and recover apply it before anything under ROOT is read, written or cleaned, and again under the
    lock. Each managed path must be absent or of its plain kind; nothing is followed:
      ROOT                                              a plain directory (absent: build/recover create it)
      ROOT/releases .staging .failed .quarantine diagnostics   plain directories
      ROOT/.gate.lock, ROOT/.gate.lock.owner            regular files
      ROOT/releases/<label>, ROOT/diagnostics/<label>   plain directories (when a label is given)
    A plain directory is a directory that is not a symlink, junction or other reparse point. A path that cannot be
    examined is a problem as well. Returns the problems (empty = the layout may be used)."""
    k = path_kind(root)
    if k == "missing":
        return []
    if k != "dir":
        return [f"L-ROOT the root path is {describe_kind(k)}, not a plain directory"]
    e = []
    for d in LAYOUT_DIRS:
        k = path_kind(os.path.join(root, d))
        if k not in ("missing", "dir"):
            e.append(f"L-LAYOUT ROOT/{d} is {describe_kind(k)}, not a plain directory")
    for f in ROOT_FILES:
        k = path_kind(os.path.join(root, f))
        if k not in ("missing", "file"):
            e.append(f"L-LAYOUT ROOT/{f} is {describe_kind(k)}, not a regular file")
    if label is not None and not e:  # never examine a label path below a management folder that breaks the rule
        for d in ("releases", "diagnostics"):
            k = path_kind(os.path.join(root, d, label))
            if k not in ("missing", "dir"):
                e.append(f"L-LABEL ROOT/{d}/{label} is {describe_kind(k)}, not a plain directory")
    return e


def ensure_dir(root, *parts):
    """Create ROOT/<parts> one level at a time (lock held). An existing level must be a plain directory; nothing is
    created through a link. Raises LayoutError."""
    p = root
    for i, part in enumerate(parts):
        p = os.path.join(p, part)
        k = path_kind(p)
        if k == "missing":
            try:
                os.mkdir(p)
            except FileExistsError:
                k = path_kind(p)
        if k not in ("missing", "dir"):
            raise LayoutError([f"L-LAYOUT ROOT/{'/'.join(parts[:i + 1])} is {describe_kind(k)}, not a plain directory"])
    return p


def path_problem(p):
    if not isinstance(p, str) or not p:
        return "not a non-empty string"
    if "\x00" in p or "/" in p or "\\" in p or ":" in p or p in (".", "..") or os.path.isabs(p):
        return "path separator, drive, parent or absolute path"
    if p != p.strip() or p.endswith("."):
        return "leading/trailing space or trailing dot"
    return None


def is_hex64(x):
    return isinstance(x, str) and bool(HEX64.match(x))


def is_int(x):
    return isinstance(x, int) and not isinstance(x, bool)


def is_str_list(x):
    return isinstance(x, list) and all(isinstance(v, str) for v in x)


# ---------------------------------------------------------------- policy (FIX-06-01, FIX-06-05)
class PolicyCtx:
    """A trusted policy that was read and passed the policy schema. Passed unchanged to every check of one command."""

    def __init__(self, raw, pol, path):
        self.raw, self.pol, self.path = raw, pol, path
        self.sha = sha_bytes(raw)
        self.allow = pol["release_allowlist"]
        self.diagnostic_only = set(pol["diagnostic_only"])


def validate_spec(label, s):
    """Typed schema of one allowlist entry. Returns problems (empty = usable)."""
    e = []
    if not label_ok(label):
        e.append(f"allowlist label {label!r} is not a valid label")
    if not isinstance(s, dict):
        return e + [f"{label}: entry is not an object"]
    need = {"approval_ref", "input_files", "compiler_sha256", "baseline", "approved_changes_vs_baseline", "expected",
            "pinned", "approved_outputs"}
    if need - set(s):
        return e + [f"{label}: missing keys {sorted(need - set(s))}"]
    if not isinstance(s["approval_ref"], str) or not s["approval_ref"]:
        e.append(f"{label}: approval_ref is not a non-empty string")
    inf = s["input_files"]
    if not isinstance(inf, dict) or not inf or not all(isinstance(k, str) and is_hex64(v) for k, v in inf.items()):
        e.append(f"{label}: input_files is not a non-empty map of SHA-256 values")
    if not is_hex64(s["compiler_sha256"]):
        e.append(f"{label}: compiler_sha256 is not a SHA-256")
    b = s["baseline"]
    if not isinstance(b, dict) or set(b) != {"path", "sha256", "format"} or path_problem(b.get("path")) or \
            not is_hex64(b.get("sha256")) or not isinstance(b.get("format"), str):
        e.append(f"{label}: baseline is not {{path, sha256, format}} with a plain file name and a SHA-256")
    ch = s["approved_changes_vs_baseline"]
    if not isinstance(ch, list) or not all(isinstance(c, dict) and set(c) == {"ideology", "law", "before", "after", "ref"}
                                           and all(isinstance(v, str) for v in c.values()) for c in ch):
        e.append(f"{label}: approved_changes_vs_baseline is not a list of {{ideology, law, before, after, ref}} strings")
    ex = s["expected"]
    if not isinstance(ex, dict) or not all(isinstance(k, str) and is_int(v) for k, v in ex.items()) or \
            not {"cells", "core", "explicit", "tag", "vector", "none"} <= set(ex):
        e.append(f"{label}: expected is not a map of integer counts with the six tier keys")
    pin = s["pinned"]
    pneed = {"ideologies_sha256", "ideology_ids", "laws", "category_axes", "exceptions", "rc_ids", "rc_definitions",
             "rc_registered_not_compiled"}
    if not isinstance(pin, dict) or pneed - set(pin):
        e.append(f"{label}: pinned is not an object with {sorted(pneed)}")
    else:
        if not is_hex64(pin["ideologies_sha256"]):
            e.append(f"{label}: pinned.ideologies_sha256 is not a SHA-256")
        # repeated ids are not refused here: the compiler's structure check reports them (E-ID, exit 2) and the
        # approval checks compare exact key sets and row counts taken from the release, so a repeat cannot widen them
        ids = pin["ideology_ids"]
        if not is_str_list(ids) or not ids:
            e.append(f"{label}: pinned.ideology_ids is not a non-empty list of strings")
        laws = pin["laws"]
        if not isinstance(laws, list) or not laws or not all(is_str_list(x) and len(x) == 2 for x in laws):
            e.append(f"{label}: pinned.laws is not a list of [category, law] pairs")
        if not isinstance(pin["category_axes"], dict) or not isinstance(pin["exceptions"], dict):
            e.append(f"{label}: pinned.category_axes / pinned.exceptions are not objects")
        if not is_str_list(pin["rc_ids"]) or len(set(pin["rc_ids"])) != len(pin["rc_ids"]):
            e.append(f"{label}: pinned.rc_ids is not a list of distinct strings")
        rd = pin["rc_definitions"]
        if not isinstance(rd, list) or not all(isinstance(d, dict) and set(d) == {"id", "ideology", "better", "op", "worse"}
                                               and isinstance(d["id"], str) and isinstance(d["ideology"], str)
                                               and is_str_list(d["better"]) and d["better"] and is_str_list(d["worse"])
                                               and d["worse"] and d["op"] in RC_OPS for d in rd):
            e.append(f"{label}: pinned.rc_definitions is not a list of {{id, ideology, better[], op, worse[]}}")
        elif is_str_list(pin["rc_ids"]) and sorted(d["id"] for d in rd) != sorted(pin["rc_ids"]):
            e.append(f"{label}: pinned.rc_definitions ids differ from pinned.rc_ids")
        nc = pin["rc_registered_not_compiled"]
        if not is_str_list(nc) or (is_str_list(pin["rc_ids"]) and set(nc) & set(pin["rc_ids"])):
            e.append(f"{label}: pinned.rc_registered_not_compiled is not a list of ids outside rc_ids")
    ao = s["approved_outputs"]
    if not isinstance(ao, dict) or set(ao) != {"source", "files"} or not isinstance(ao.get("source"), str) or \
            not isinstance(ao.get("files"), dict) or sorted(ao["files"]) != sorted(DATA_OUTPUTS) or \
            not all(isinstance(v, dict) and set(v) == {"sha256", "bytes"} and is_hex64(v["sha256"]) and is_int(v["bytes"])
                    and v["bytes"] >= 0 for v in ao["files"].values()):
        e.append(f"{label}: approved_outputs is not {{source, files}} with SHA-256 and size of exactly the "
                 f"{len(DATA_OUTPUTS)} bound data outputs")
    return e


def validate_policy(pol):
    if not isinstance(pol, dict):
        return [f"policy root is {type(pol).__name__}, not a JSON object"]
    e = []
    if pol.get("schema") != POLICY_SCHEMA:
        e.append(f"policy schema {pol.get('schema')!r} is not {POLICY_SCHEMA}")
    allow = pol.get("release_allowlist")
    if not isinstance(allow, dict):
        return e + ["release_allowlist is not an object"]
    for label, s in allow.items():
        e += validate_spec(label, s)
    do = pol.get("diagnostic_only")
    if not is_str_list(do):
        e.append("diagnostic_only is not a list of strings")
    elif set(do) & set(allow):
        e.append(f"labels both releasable and diagnostic only: {sorted(set(do) & set(allow))}")
    return e


def load_policy(path):
    """FIX-06-01/05: read and validate a given policy. Raises PolicyError; never returns 'no policy' for a given path."""
    if not isinstance(path, str) or not path:
        raise PolicyError(["no policy path"])
    if is_link(path):
        raise PolicyError(["policy path is a link"])
    if not os.path.exists(path):
        raise PolicyError(["policy file does not exist"])
    if not os.path.isfile(path):
        raise PolicyError(["policy path is not a regular file"])
    try:
        raw = read_bytes(path)
    except OSError as x:
        raise PolicyError([f"policy file cannot be read ({type(x).__name__})"])
    try:
        pol = strict_json(raw)
    except (ValueError, UnicodeDecodeError, RecursionError) as x:
        raise PolicyError([f"policy is not valid JSON ({x})"])
    e = validate_policy(pol)
    if e:
        raise PolicyError(e)
    return PolicyCtx(raw, pol, path)


# ---------------------------------------------------------------- exact value checks (FIX-04)
def value_problem(v, allow_null=False):
    """None if v is an allowed anchor/coordinate/stance value: int or float (not bool), finite, -2 <= v <= 2, v*2 an
    integer. Fraction(v) is the exact binary value of a float, so 0.5000000000000001 or 0.1+0.2 are refused, never
    rounded."""
    if v is None:
        return None if allow_null else "null"
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return f"type {type(v).__name__}"
    if isinstance(v, float) and not math.isfinite(v):
        return "not finite"
    q = Fraction(v)
    if q < -2 or q > 2:
        return "outside [-2, 2]"
    if (q * 2).denominator != 1:
        return "not on the 0.5 grid"
    return None


def anchor_checks(src, design):
    """src: r6 source (laws axes, ideology vectors, stances, tag stances). design: {filename: parsed json} of the
    design-level inputs that carry anchors or values. Same rule everywhere."""
    e = []
    axes10 = src.get("axes") if isinstance(src.get("axes"), list) else None
    for l in src.get("laws", []):
        ax = l.get("axes")
        if not isinstance(ax, dict):
            e.append(f"G-ANCHOR law {l.get('id')}: axes is {type(ax).__name__}, not an object")
            continue
        for k, v in ax.items():
            if axes10 is not None and k not in axes10:
                e.append(f"G-ANCHOR law {l.get('id')} axis {k!r}: not one of the 10 ideology axes")
            pr = value_problem(v)
            if pr:
                e.append(f"G-ANCHOR law {l.get('id')} {k}={v!r}: {pr}")
    for i in src.get("ideologies", []):
        vec = i.get("vector")
        if not isinstance(vec, list) or len(vec) != 10:
            e.append(f"G-COORD ideology {i.get('id')}: vector is not a list of 10")
            continue
        for n, v in enumerate(vec):
            pr = value_problem(v, allow_null=True)
            if pr:
                e.append(f"G-COORD ideology {i.get('id')} axis {n}={v!r}: {pr}")
    for s in src.get("stances", []) + src.get("tag_stances", []):
        pr = value_problem(s.get("value"))
        if pr:
            kind = "type" if pr.startswith(("type", "null", "not finite")) else ("grid" if "grid" in pr else "range")
            e.append(f"G-VALUE {kind} {s.get('ideology')} {s.get('law', s.get('tag'))}: {s.get('value')!r} {pr}")
    ax = design.get("D_AXIS_SPEC_G2.json")
    if ax is not None:
        for c, cd in sorted((ax.get("categories") or {}).items()):
            for lid, a in sorted((cd.get("anchors") or {}).items()):
                for k, v in sorted((a or {}).items()):
                    pr = value_problem(v)
                    if pr:
                        e.append(f"G-ANCHOR D_AXIS_SPEC_G2 {c} {lid} {k}={v!r}: {pr}")
    reg = design.get("D_OPTION_REGISTRY_G2.json")
    if reg is not None:
        for o in reg.get("options", []):
            groups = dict(o.get("axes_by_x") or {})
            groups["axes_g2"] = o.get("axes_g2") or {}
            groups["v1_control_axes"] = o.get("v1_control_axes") or {}
            for g, a in sorted(groups.items()):
                for k, v in sorted((a or {}).items()):
                    pr = value_problem(v)
                    if pr:
                        e.append(f"G-ANCHOR D_OPTION_REGISTRY_G2 {o.get('id')} {g}.{k}={v!r}: {pr}")
    for fn, key in (("D_EXPLICIT_G2.json", "stances"), ("D_TAG_RULES_G2.json", "tag_stances")):
        d = design.get(fn)
        if d is not None:
            for s in d.get(key, []):
                pr = value_problem(s.get("value"))
                if pr:
                    e.append(f"G-VALUE {fn} {s.get('ideology')} {s.get('law', s.get('tag'))}: {s.get('value')!r} {pr}")
    return e


DESIGN_FILES = ("D_AXIS_SPEC_G2.json", "D_OPTION_REGISTRY_G2.json", "D_EXPLICIT_G2.json", "D_TAG_RULES_G2.json")


# ---------------------------------------------------------------- input checks
def gate_input_checks(src, rc, spec, design=None):
    e = anchor_checks(src, design or {})
    if spec is None:
        return e
    pin = spec["pinned"]
    if canon_ideologies(src) != pin["ideologies_sha256"]:
        e.append("G-IDEO ideologies/ordinals/vectors/null masks differ from the pinned ideologies.json (36 x 10)")
    if [[l["category"], l["id"]] for l in src["laws"]] != pin["laws"]:
        e.append("G-LAW law ids/categories/order differ from the pinned D option registry (34)")
    axes = {}
    for l in src["laws"]:
        axes.setdefault(l["category"], set()).update(l["axes"] if isinstance(l["axes"], dict) else {})
    got = {c: sorted(a) for c, a in axes.items()}
    if got != pin["category_axes"]:
        e.append(f"G-AXIS category axes {got} differ from the pinned axis spec {pin['category_axes']}")
    ex = {x["law"]: [x["tag"], sorted(x["no_stance_ideologies"])] for x in src.get("vector_fallback_exceptions", [])}
    if ex != pin["exceptions"]:
        e.append("G-EXC vector_fallback_exceptions differ from the pinned Y1 21 list")
    if sorted(r["id"] for r in rc["ranking_constraints"]) != sorted(pin["rc_ids"]):
        e.append("G-RC compiled constraint ids differ from the pinned 44")
    pdef = {d["id"]: d for d in pin["rc_definitions"]}
    for r in rc["ranking_constraints"]:
        d = pdef.get(r.get("id"))
        if d is not None and (r.get("ideology"), r.get("better"), r.get("op"), r.get("worse")) != \
                (d["ideology"], d["better"], d["op"], d["worse"]):
            e.append(f"G-RC definition of {r.get('id')} differs from the pinned compiled constraint")
    return e


def validate_cells(src, cells):
    e = []
    want = {(i["id"], l["id"]) for i in src["ideologies"] for l in src["laws"]}
    if set(cells) != want or len(cells) != len(want):
        e.append(f"G-CELLS cell set: {len(cells)} cells, missing {len(want - set(cells))}, extra {len(set(cells) - want)}")
    for k, c in cells.items():
        if not (isinstance(c, tuple) and len(c) == 3):
            e.append(f"G-CELL form {k}: {c!r}")
            continue
        s, t, v = c
        if t not in TIERS or not isinstance(v, bool) or v != (t != "none"):
            e.append(f"G-CELL tier/valid {k}: {c!r}")
        if not isinstance(s, float) or not math.isfinite(s) or not -2.0 <= s <= 2.0 or round(s, 2) != s:
            e.append(f"G-CELL score {k}: {s!r}")
        if not v and s != 0.0:
            e.append(f"G-CELL NS score {k}: {s!r}")
    return e


def parse_long(blob):
    rows = list(csv.DictReader(io.StringIO(blob.decode("utf-8"))))
    out, dup = {}, []
    for r in rows:
        k = (r["ideology"], r["law"])
        if k in out:
            dup.append(k)
        out[k] = (float(r["score"]), r["tier"], r["valid"] == "1")
    return rows, out, dup


def counts_of(cells):
    vals = list(cells.values())
    tiers = {t: sum(1 for c in vals if c[1] == t) for t in TIERS}
    return {"cells": len(vals), "valid": sum(1 for c in vals if c[2]), "ns": sum(1 for c in vals if not c[2]),
            "valid_zero": sum(1 for c in vals if c[2] and c[0] == 0.0), "core": tiers["core"],
            "explicit": tiers["explicit"], "tag": tiers["tag"], "vector": tiers["vector"], "none": tiers["none"],
            "strong_abs_ge_1_5": sum(1 for c in vals if c[2] and abs(c[0]) >= 1.5)}


CELL_COUNT_KEYS = ("cells", "valid", "ns", "valid_zero", "core", "explicit", "tag", "vector", "none", "strong_abs_ge_1_5")


# ---------------------------------------------------------------- outputs
def render(src, rc, cells, dc, diff_rows, info, errors_note):
    order = sorted(src["ideologies"], key=lambda x: x["ordinal"])
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(LONG_HEAD)
    for i in order:
        for l in src["laws"]:
            s, t, v = cells[(i["id"], l["id"])]
            w.writerow([i["id"], l["id"], f"{s:.2f}", t, int(v)])
    long_b = b.getvalue().encode("utf-8")
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(["ordinal", "ideology"] + [l["id"] for l in src["laws"]])
    for i in order:
        w.writerow([i["ordinal"], i["id"]] + [cell_text(cells[(i["id"], l["id"])]) for l in src["laws"]])
    wide_b = b.getvalue().encode("utf-8")
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(["ideology", "law", "before_baseline_F-111-R1", "after_release", "ref", "check"])
    w.writerows(diff_rows)
    diff_b = b.getvalue().encode("utf-8")
    groups = dc.cats(src)
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(["ideology", "category", "current_law", "new_law", "current_cell", "new_cell", "dS", "kind"])
    r4 = {}
    for i in order:
        for c, ids in groups.items():
            for new in ids:
                for cur in ids:
                    if new != cur:
                        d, kind = dc.reform_stance(cells[(i["id"], new)], cells[(i["id"], cur)])
                        r4[kind] = r4.get(kind, 0) + 1
                        w.writerow([i["id"], c, cur, new, cell_text(cells[(i["id"], cur)]),
                                    cell_text(cells[(i["id"], new)]), f"{d:+.2f}", kind])
    r4_b = b.getvalue().encode("utf-8")
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(["id", "ideology", "better", "op", "worse", "better_cell", "worse_cell", "result"])
    rc_ok = rc_fail = 0
    for r in rc["ranking_constraints"]:
        o = r["ideology"]
        for bl in r["better"]:
            for wl in r["worse"]:
                cb, cw = cells[(o, bl)], cells[(o, wl)]
                if not cb[2] or not cw[2]:
                    res = "NS"
                else:
                    res = "ok" if {">": cb[0] > cw[0], ">=": cb[0] >= cw[0], "==": cb[0] == cw[0]}[r["op"]] else "FAIL"
                rc_ok += res == "ok"
                rc_fail += res != "ok"
                w.writerow([r["id"], o, bl, r["op"], wl, cell_text(cb), cell_text(cw), res])
    rc_b = b.getvalue().encode("utf-8")
    cnt = counts_of(cells)
    cnt.update({"rc_compiled": len(rc["ranking_constraints"]), "rc_pair_checks_ok": rc_ok, "rc_pair_checks_not_ok": rc_fail,
                "r4_pairs": sum(r4.values()), "r4_by_kind": dict(sorted(r4.items())),
                "fallback_false": sum(1 for l in src["laws"] if l["vector_fallback"] is False),
                "changed_vs_baseline": len(diff_rows)})
    return {"dlaw_dplus_matrix_long.csv": long_b, "dlaw_dplus_matrix_36x34.csv": wide_b,
            "dlaw_dplus_cell_diff.csv": diff_b, "r4_pairs.csv": r4_b, "rc_results.csv": rc_b}, cnt


def diff_vs_baseline(src, cells, base, approved):
    rows, errs = [], []
    appr = {(c["ideology"], c["law"]): c for c in approved}
    for i in sorted(src["ideologies"], key=lambda x: x["ordinal"]):
        for l in src["laws"]:
            k = (i["id"], l["id"])
            now, was = cell_text(cells[k]), base.get(k)
            if was != now:
                c = appr.get(k)
                ok = c is not None and c["before"] == was and c["after"] == now
                rows.append([k[0], k[1], was, now, c["ref"] if c else "", "intended" if ok else "UNEXPECTED"])
                if not ok:
                    errs.append(f"G-DIFF unexpected change {k}: {was} -> {now}")
    changed = {(r[0], r[1]) for r in rows}
    for k, c in appr.items():
        if k not in changed:
            errs.append(f"G-DIFF approved change missing {k}: expected {c['before']} -> {c['after']}")
    return rows, errs


# ---------------------------------------------------------------- R4 and RC rules (independent re-implementation)
def r4_rule(new, cur):
    """R4 consumer contract (compiler docstring R4, design 8.3.28): contribution = score if valid else 0;
    dS = contribution(new) - contribution(cur); both NO_STANCE = abstain; dS > 0 = active_support if the new cell is
    valid and positive, otherwise opposition_relief; dS < 0 = prefers_current; dS = 0 = no_change. Written here
    separately from the compiler so that verify recomputes every R4 row without the compiler."""
    if not new[2] and not cur[2]:
        return 0.0, "abstain"
    d = (new[0] if new[2] else 0.0) - (cur[0] if cur[2] else 0.0)
    if d > 0:
        return d, ("active_support" if new[2] and new[0] > 0 else "opposition_relief")
    return d, ("prefers_current" if d < 0 else "no_change")


def rc_rule(op, cb, cw):
    if not cb[2] or not cw[2]:
        return "NS"
    return "ok" if {">": cb[0] > cw[0], ">=": cb[0] >= cw[0], "==": cb[0] == cw[0]}[op] else "FAIL"


def csv_rows(blob, head, name):
    """Typed CSV read for the integrity checks: UTF-8, exact header, exact field count. -> (rows, errors)."""
    try:
        text = blob.decode("utf-8")
    except UnicodeDecodeError:
        return None, [f"V-CONTENT {name} is not UTF-8"]
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0] != head:
        return None, [f"V-CONTENT {name} header differs from the contract"]
    bad = [n for n, r in enumerate(rows[1:], 2) if len(r) != len(head)]
    if bad:
        return None, [f"V-CONTENT {name} has rows with a wrong field count (first at line {bad[0]})"]
    return rows[1:], []


def r4_integrity(rows, cells):
    """FIX-06-04 (no policy needed): unique keys, cells equal to the long matrix, dS/kind recomputed, complete
    relative to the long matrix and the categories the rows declare."""
    e, seen, cat_of = [], set(), {}
    dups = self_pairs = unknown = cellbad = resbad = catbad = 0
    for ideo, cat, cur, new, cc, nc, ds, kind in rows:
        k = (ideo, cur, new)
        if k in seen:
            dups += 1
        seen.add(k)
        if cur == new:
            self_pairs += 1
        for l in (cur, new):
            if cat_of.setdefault(l, cat) != cat:
                catbad += 1
        c0, c1 = cells.get((ideo, cur)), cells.get((ideo, new))
        if c0 is None or c1 is None:
            unknown += 1
            continue
        if cc != cell_text(c0) or nc != cell_text(c1):
            cellbad += 1
        d, kd = r4_rule(c1, c0)
        if ds != f"{d:+.2f}" or kind != kd:
            resbad += 1
    if dups:
        e.append(f"V-R4-DUP {dups} duplicate (ideology, current_law, new_law) keys in r4_pairs.csv")
    if self_pairs or unknown:
        e.append(f"V-R4-KEYS {self_pairs} rows compare a law with itself, {unknown} rows name a cell not in the long matrix")
    if catbad:
        e.append(f"V-R4-CATEGORY {catbad} rows give a law a second category")
    if cellbad:
        e.append(f"V-R4-CELL {cellbad} rows whose current_cell/new_cell differ from the long matrix")
    if resbad:
        e.append(f"V-R4-RESULT {resbad} rows whose dS/kind differ from the R4 rule applied to the long matrix")
    ideos = {k[0] for k in cells}
    if set(cat_of) != {k[1] for k in cells}:
        e.append("V-R4-KEYS the laws in r4_pairs.csv differ from the laws of the long matrix")
    groups = {}
    for l, c in cat_of.items():
        groups.setdefault(c, []).append(l)
    want = {(i, a, b) for i in ideos for ids in groups.values() for a in ids for b in ids if a != b}
    missing, extra = len(want - seen), len(seen - want)
    if missing or extra:
        e.append(f"V-R4-KEYS {missing} comparison keys missing, {extra} unexpected (relative to the long matrix and "
                 f"the declared categories)")
    return e


def rc_integrity(rows, cells, cnt):
    """FIX-06-04 (no policy needed): unique (id, better, worse) keys, one ideology/op per id, cells equal to the long
    matrix, result recomputed, distinct ids = counts.rc_compiled."""
    e, seen, idinfo = [], set(), {}
    dups = opbad = unknown = cellbad = resbad = idbad = 0
    for cid, ideo, better, op, worse, bc, wc, res in rows:
        k = (cid, better, worse)
        if k in seen:
            dups += 1
        seen.add(k)
        if idinfo.setdefault(cid, (ideo, op)) != (ideo, op):
            idbad += 1
        if op not in RC_OPS:
            opbad += 1
            continue
        cb, cw = cells.get((ideo, better)), cells.get((ideo, worse))
        if cb is None or cw is None or better == worse:
            unknown += 1
            continue
        if bc != cell_text(cb) or wc != cell_text(cw):
            cellbad += 1
        if res != rc_rule(op, cb, cw):
            resbad += 1
    if dups:
        e.append(f"V-RC-DUP {dups} duplicate (id, better, worse) keys in rc_results.csv")
    if idbad or opbad or unknown:
        e.append(f"V-RC-KEYS {idbad} rows change an id's ideology/op, {opbad} unknown operators, {unknown} rows name a "
                 f"cell not in the long matrix")
    if cellbad:
        e.append(f"V-RC-CELL {cellbad} rows whose better_cell/worse_cell differ from the long matrix")
    if resbad:
        e.append(f"V-RC-RESULT {resbad} rows whose result differs from the constraint applied to the long matrix")
    if isinstance(cnt, dict) and len(idinfo) != cnt.get("rc_compiled"):
        e.append(f"V-RC-KEYS {len(idinfo)} distinct constraint ids, counts.json rc_compiled {cnt.get('rc_compiled')!r}")
    return e


def diff_integrity(rows, cells):
    e, seen, dups, bad = [], set(), 0, 0
    for ideo, law, before, after, ref, check in rows:
        k = (ideo, law)
        if k in seen:
            dups += 1
        seen.add(k)
        c = cells.get(k)
        if c is None or after != cell_text(c) or before == after:
            bad += 1
    if dups or bad:
        e.append(f"V-DIFF-INTEGRITY cell_diff: {dups} duplicate cells, {bad} rows whose after_release is not the long "
                 f"matrix cell or that change nothing")
    return e


# ---------------------------------------------------------------- release folder contract L1+L2 (FIX-01), common to build/verify/recover
def _manifest_schema(m, label):
    """L1 typed schema of MANIFEST.json (FIX-06-05: a wrong root/field type is reported once and never iterated)."""
    if not isinstance(m, dict):
        return [f"V-MANIFEST is a JSON {type(m).__name__}, not an object"], False
    e = []
    keys = set(m)
    want = set(RELEASE_CONTRACT["manifest_keys"])
    if keys != want:
        e.append(f"V-MANIFEST keys: missing {sorted(want - keys)}, unexpected {sorted(keys - want)}")
    if m.get("label") != label:
        e.append(f"V-LABEL manifest label {m.get('label')!r} != {label!r}")
    if m.get("status") != STATUS:
        e.append(f"V-STATUS {m.get('status')!r}")
    if m.get("release_contract") != RELEASE_CONTRACT["id"]:
        e.append(f"V-CONTRACT manifest names {m.get('release_contract')!r}, not {RELEASE_CONTRACT['id']}")
    if not is_hex64(m.get("policy_sha256")):
        e.append("V-MANIFEST policy_sha256 is not 64 lowercase hex")
    for k in ("config_approval", "note", "version_rule"):
        if k in m and not isinstance(m[k], str):
            e.append(f"V-MANIFEST {k} is not a string")
    if not isinstance(m.get("counts"), dict):
        e.append("V-MANIFEST counts is not an object")
    files = m.get("files")
    if not isinstance(files, list):
        return e + [f"V-MANIFEST files is a JSON {type(files).__name__}, not a list"], False
    seen, seen_norm = set(), {}
    for n, f in enumerate(files):
        if not isinstance(f, dict) or set(f) != set(RELEASE_CONTRACT["file_entry_keys"]):
            e.append(f"V-ENTRY {n}: not an object with exactly path/sha256/bytes")
            continue
        p = f["path"]
        pr = path_problem(p)
        if pr:
            e.append(f"V-PATH manifest entry {p!r}: {pr}")
            continue
        if p in seen:
            e.append(f"V-DUP manifest lists {p} more than once")
        seen.add(p)
        seen_norm.setdefault(norm_name(p), set()).add(p)
        if p not in OUTPUTS:
            e.append(f"V-EXTRA manifest lists {p!r}, which is not a required output of the contract")
        if not is_hex64(f["sha256"]):
            e.append(f"V-ENTRY {p}: sha256 is not 64 lowercase hex")
        if not is_int(f["bytes"]) or f["bytes"] < 0:
            e.append(f"V-ENTRY {p}: bytes is not a non-negative integer")
    for k, ps in seen_norm.items():
        if len(ps) > 1:
            e.append(f"V-DUP manifest names equal after normalisation {sorted(ps)}")
    for p in OUTPUTS:
        if p not in seen:
            e.append(f"V-MISSING manifest does not list required output {p}")
    return e, True


def _content_checks(blobs, m):
    """L2: the outputs agree with each other, record a passed validation, and every R4/RC/diff row is consistent with
    the long matrix (D-A01 '검증 상태 강제', FIX-06-04)."""
    e = []
    try:
        im = strict_json(blobs["INPUT_MANIFEST.json"])
        cnt = strict_json(blobs["counts.json"])
    except (ValueError, UnicodeDecodeError, RecursionError) as x:
        return [f"V-CONTENT INPUT_MANIFEST.json or counts.json is not valid JSON ({x})"]
    if not isinstance(im, dict) or set(im) != set(RELEASE_CONTRACT["input_manifest_keys"]):
        e.append("V-RECEIPT INPUT_MANIFEST.json keys differ from the contract")
    else:
        if im["label"] != m.get("label"):
            e.append("V-RECEIPT INPUT_MANIFEST label differs from MANIFEST label")
        if im["policy_sha256"] != m.get("policy_sha256"):
            e.append("V-RECEIPT INPUT_MANIFEST policy_sha256 differs from MANIFEST")
        if not isinstance(im["input_files"], dict) or not im["input_files"] or \
                not all(is_hex64(v) for v in im["input_files"].values()):
            e.append("V-RECEIPT INPUT_MANIFEST input_files is not a map of SHA-256 values")
        if not is_hex64(im["compiler_sha256"]):
            e.append("V-RECEIPT INPUT_MANIFEST compiler_sha256 is not a SHA-256")
    if not isinstance(cnt, dict):
        return e + [f"V-COUNTS counts.json is a JSON {type(cnt).__name__}, not an object"]
    if cnt != m.get("counts"):
        e.append("V-COUNTS counts.json differs from MANIFEST counts")
    try:
        vlog = blobs["validation.log"].decode("utf-8").splitlines()
    except UnicodeDecodeError:
        vlog = []
    if "STRUCTURE 0 errors" not in vlog or "COMPILE/SEMANTIC/CONSUMER/COUNT/OUTPUT errors 0" not in vlog:
        e.append("V-STATE validation.log does not record a passed validation")
    try:
        rows, cells, dup = parse_long(blobs["dlaw_dplus_matrix_long.csv"])
        head = blobs["dlaw_dplus_matrix_long.csv"].decode("utf-8").split("\n", 1)[0]
        bad = [r for r in rows if r["tier"] not in TIERS or r["valid"] not in ("0", "1")
               or (r["valid"] == "1") != (r["tier"] != "none") or (r["valid"] == "0" and r["score"] != "0.00")
               or None in r or None in r.values()]
    except (KeyError, ValueError, TypeError, UnicodeDecodeError) as x:
        return e + [f"V-CONTENT long matrix unreadable ({x})"]
    if head != ",".join(LONG_HEAD) or dup or bad:
        e.append(f"V-CONTENT long matrix header/duplicates/cell form ({len(dup)} duplicates, {len(bad)} bad rows)")
        return e
    got = counts_of(cells)
    diffk = [k for k in CELL_COUNT_KEYS if cnt.get(k) != got[k]]
    if diffk:
        e.append(f"V-CONTENT counts.json {diffk} differ from the long matrix")
    try:
        wide = list(csv.reader(io.StringIO(blobs["dlaw_dplus_matrix_36x34.csv"].decode("utf-8"))))
        laws = wide[0][2:]
        wcells = {(r[1], laws[j]): r[2 + j] for r in wide[1:] for j in range(len(laws))}
        if wcells != {k: cell_text(v) for k, v in cells.items()} or any(len(r) != len(wide[0]) for r in wide[1:]):
            e.append("V-CONTENT 36x34 matrix differs from the long matrix")
    except (IndexError, UnicodeDecodeError):
        e.append("V-CONTENT 36x34 matrix unreadable")
    r4, re4 = csv_rows(blobs["r4_pairs.csv"], R4_HEAD, "r4_pairs.csv")
    if re4:
        e += re4
    else:
        kinds = {}
        for r in r4:
            kinds[r[7]] = kinds.get(r[7], 0) + 1
        if len(r4) != cnt.get("r4_pairs") or dict(sorted(kinds.items())) != cnt.get("r4_by_kind"):
            e.append("V-CONTENT r4_pairs.csv rows/kinds differ from counts.json")
        e += r4_integrity(r4, cells)
    rcr, rerc = csv_rows(blobs["rc_results.csv"], RC_HEAD, "rc_results.csv")
    if rerc:
        e += rerc
    else:
        ok = sum(1 for r in rcr if r[7] == "ok")
        if ok != cnt.get("rc_pair_checks_ok") or len(rcr) - ok != cnt.get("rc_pair_checks_not_ok") or \
                cnt.get("rc_pair_checks_not_ok") != 0:
            e.append("V-STATE rc_results.csv has failed or uncounted constraint checks")
        e += rc_integrity(rcr, cells, cnt)
    dif, red = csv_rows(blobs["dlaw_dplus_cell_diff.csv"], DIFF_HEAD, "dlaw_dplus_cell_diff.csv")
    if red:
        e += red
    else:
        if len(dif) != cnt.get("changed_vs_baseline") or any(r[5] != "intended" for r in dif):
            e.append("V-STATE dlaw_dplus_cell_diff.csv has unexpected changes or a wrong count")
        e += diff_integrity(dif, cells)
    return e


def inspect_release(vdir, label, expect_msha=None, root=None, check_name=True):
    """L1+L2. Returns (errors, blobs, manifest): blobs are the bytes that were checked, so the approval check (L3)
    judges exactly the same bytes."""
    k = path_kind(vdir)
    if k == "link":
        return ["V-LINK release folder is a link, junction or reparse point"], None, None
    if k.startswith("io:"):  # FIX07-04: a folder that cannot be examined is a read failure, not a missing folder
        return [f"V-IO release folder cannot be examined ({k[3:]})"], None, None
    if k != "dir":
        return ["V-MISSING release folder"], None, None
    if root is not None and not inside(root, vdir):
        return ["V-PATH release folder resolves outside the release root"], None, None
    e = []
    allowed = set(OUTPUTS) | set(CONTROL)
    entries = {}
    try:
        with os.scandir(vdir) as it:
            for de in it:
                entries[de.name] = de
    except OSError as x:
        return [f"V-IO release folder cannot be listed ({type(x).__name__})"], None, None
    by_norm = {}
    for n in entries:
        by_norm.setdefault(norm_name(n), []).append(n)
    for k, ns in sorted(by_norm.items()):
        if len(ns) > 1:
            e.append(f"V-DUP folder names equal after normalisation {sorted(ns)}")
    regular = set()
    for n, de in sorted(entries.items()):
        if n not in allowed:
            e.append(f"V-EXTRA unauthorised entry {n!r}")
        elif de.is_symlink() or is_link(de.path):
            e.append(f"V-LINK {n} is a link")
        elif not de.is_file(follow_symlinks=False):
            e.append(f"V-TYPE {n} is not a regular file")
        else:
            regular.add(n)
    for n in sorted(allowed - set(entries)):
        e.append(f"V-MISSING required file {n}")
    if not {"MANIFEST.json", "COMPLETE"} <= regular:
        return e, None, None
    try:
        raw = read_bytes(os.path.join(vdir, "MANIFEST.json"))
        complete = read_bytes(os.path.join(vdir, "COMPLETE"))
    except OSError as x:
        return e + [f"V-IO MANIFEST.json or COMPLETE cannot be read ({type(x).__name__})"], None, None
    msha = sha_bytes(raw)
    if complete != (msha + "\n").encode("ascii"):
        e.append("V-COMPLETE is not SHA-256(MANIFEST.json) + LF")
    if expect_msha is not None and msha != expect_msha:
        e.append("V-POINTER manifest SHA-256 differs from the expected (pointer/journal/staging) value")
    if check_name and os.path.basename(os.path.normpath(vdir)) != msha[:16]:
        e.append("V-VERSION folder name is not the manifest SHA-256 prefix")
    try:
        m = strict_json(raw)
    except (ValueError, UnicodeDecodeError, RecursionError) as x:
        return e + [f"V-MANIFEST not valid JSON ({x})"], None, None
    me, usable = _manifest_schema(m, label)
    e += me
    if not usable:
        return e, None, None
    listed = {f["path"]: f for f in m["files"] if isinstance(f, dict) and isinstance(f.get("path"), str)
              and f.get("path") in OUTPUTS}
    blobs = {}
    for p in OUTPUTS:
        if p in regular:
            try:
                b = read_bytes(os.path.join(vdir, p))
            except OSError as x:
                e.append(f"V-IO {p} cannot be read ({type(x).__name__})")
                continue
            blobs[p] = b
            f = listed.get(p)
            if f is not None and (sha_bytes(b) != f.get("sha256") or len(b) != f.get("bytes")):
                e.append(f"V-HASH {p}")
    if not e and len(blobs) == len(OUTPUTS):
        e += _content_checks(blobs, m)
    return e, (blobs if not e else None), (m if not e else None)


def check_release_dir(vdir, label, expect_msha=None, root=None, check_name=True):
    """FIX-01 + FIX-06-04/05: L1+L2 errors (empty = structurally intact and self-consistent; not an approval)."""
    return inspect_release(vdir, label, expect_msha, root, check_name)[0]


# ---------------------------------------------------------------- L3 approval (FIX-06-03/04)
def expected_receipt(label, spec, policy_sha):
    return jbytes({"label": label, "input_files": spec["input_files"], "compiler_sha256": spec["compiler_sha256"],
                   "baseline": spec["baseline"], "policy_sha256": policy_sha})


def check_approval(blobs, m, label, ctx):
    """L3 on bytes that passed L1+L2. The reference values come only from the trusted policy (ctx): the release under
    test never supplies its own approval reference."""
    spec = ctx.allow.get(label)
    if spec is None:
        return [f"V-POLICY label {label} is not in the policy allowlist"]
    e = []
    if m.get("policy_sha256") != ctx.sha:
        e.append("V-POLICY manifest policy SHA-256 differs from the given policy")
    im = strict_json(blobs["INPUT_MANIFEST.json"])
    if im.get("input_files") != spec["input_files"]:
        e.append("V-INPUTS input hashes differ from the policy")
    if im.get("compiler_sha256") != spec["compiler_sha256"] or im.get("baseline") != spec["baseline"]:
        e.append("V-INPUTS compiler or baseline differs from the policy")
    if blobs["INPUT_MANIFEST.json"] != expected_receipt(label, spec, ctx.sha):
        e.append("V-RECEIPT INPUT_MANIFEST.json differs from the receipt the given policy defines")
    if m.get("config_approval") != spec["approval_ref"] or m.get("note") != MANIFEST_NOTE or \
            m.get("version_rule") != VERSION_RULE:
        e.append("V-APPROVAL MANIFEST approval reference, note or version rule differs from the policy and the gate")
    for k, v in spec["expected"].items():
        if m.get("counts", {}).get(k) != v:
            e.append(f"V-COUNTS {k}: {m.get('counts', {}).get(k)} expected {v}")
    bound = spec["approved_outputs"]["files"]
    for n in DATA_OUTPUTS:
        b = blobs[n]
        if sha_bytes(b) != bound[n]["sha256"] or len(b) != bound[n]["bytes"]:
            e.append(f"V-APPROVED-OUTPUT {n}: SHA-256/size differs from the approved output bound in the policy")
    # key sets derived from the policy, never from the CSV under test
    pin = spec["pinned"]
    ideo_ids = pin["ideology_ids"]
    laws = pin["laws"]
    cat_of = {l: c for c, l in laws}
    _, cells, _ = parse_long(blobs["dlaw_dplus_matrix_long.csv"])
    if set(cells) != {(i, l) for i in ideo_ids for _, l in laws}:
        e.append(f"V-KEYS long matrix cell keys differ from the pinned {len(ideo_ids)} x {len(laws)} set")
    groups = {}
    for c, l in laws:
        groups.setdefault(c, []).append(l)
    want_r4 = {(i, a, b) for i in ideo_ids for ids in groups.values() for a in ids for b in ids if a != b}
    r4, _ = csv_rows(blobs["r4_pairs.csv"], R4_HEAD, "r4_pairs.csv")
    got_r4 = [(r[0], r[2], r[3]) for r in r4]
    if set(got_r4) != want_r4 or len(got_r4) != len(want_r4):
        e.append(f"V-R4-KEYS r4_pairs.csv keys: {len(want_r4 - set(got_r4))} missing, {len(set(got_r4) - want_r4)} "
                 f"unexpected, {len(got_r4) - len(set(got_r4))} repeated against the {len(want_r4)} keys of the policy")
    if any(cat_of.get(r[2]) != r[1] or cat_of.get(r[3]) != r[1] for r in r4):
        e.append("V-R4-CATEGORY r4_pairs.csv categories differ from the pinned law categories")
    want_rc = {(d["id"], d["ideology"], b, d["op"], w) for d in pin["rc_definitions"] for b in d["better"] for w in d["worse"]}
    rcr, _ = csv_rows(blobs["rc_results.csv"], RC_HEAD, "rc_results.csv")
    got_rc = [tuple(r[:5]) for r in rcr]
    if set(got_rc) != want_rc or len(got_rc) != len(want_rc):
        e.append(f"V-RC-KEYS rc_results.csv rows: {len(want_rc - set(got_rc))} missing, {len(set(got_rc) - want_rc)} "
                 f"unexpected, {len(got_rc) - len(set(got_rc))} repeated against the {len(want_rc)} compiled checks of the policy")
    stray = sorted({r[0] for r in rcr} & set(pin["rc_registered_not_compiled"]))
    if stray:
        e.append(f"V-RC-UNREGISTERED registered but not compiled constraints appear in rc_results.csv: {stray}")
    dif, _ = csv_rows(blobs["dlaw_dplus_cell_diff.csv"], DIFF_HEAD, "dlaw_dplus_cell_diff.csv")
    want_d = {(c["ideology"], c["law"], c["before"], c["after"], c["ref"]) for c in spec["approved_changes_vs_baseline"]}
    if {tuple(r[:5]) for r in dif} != want_d or len(dif) != len(want_d):
        e.append("V-DIFF dlaw_dplus_cell_diff.csv differs from the approved changes of the policy")
    return e


def evaluate_release(vdir, label, root, expect_msha=None, ctx=None, check_name=True):
    """The one release evaluation used by build, verify and recover (invariant 1).
    Returns (integrity_errors, approval) where approval is None without a policy (NOT_CHECKED), [] when approved and
    a list of reasons otherwise."""
    ie, blobs, m = inspect_release(vdir, label, expect_msha, root, check_name)
    if ctx is None:
        return ie, None
    if ie:
        return ie, ["V-APPROVAL not evaluated: the release fails structure/integrity"]
    return ie, check_approval(blobs, m, label, ctx)


def release_errors(vdir, label, root, expect_msha=None, ctx=None, check_name=True):
    ie, ae = evaluate_release(vdir, label, root, expect_msha, ctx, check_name)
    return ie or (ae or [])


def approval_word(ae):
    return "NOT_CHECKED (no --policy)" if ae is None else ("APPROVED" if not ae else "NOT_APPROVED")


def check_against_policy(vdir, label, spec, policy_raw):
    """R2D-DPLUS-05 name kept for callers: L3 of a folder under a policy given as raw bytes."""
    ctx = PolicyCtx(policy_raw, strict_json(policy_raw), None)
    return release_errors(vdir, label, None, None, ctx, False)


def verify_version(vdir, label=None):
    """R2D-DPLUS-04 name kept for callers; L1+L2."""
    return check_release_dir(vdir, label if label is not None else "", None, None)


# ---------------------------------------------------------------- CURRENT pointer and journal (FIX-03, FIX-06-05)
def label_dir(root, label):
    return os.path.join(root, "releases", label)


def read_pointer(ld, label):
    p = os.path.join(ld, "CURRENT")
    k = path_kind(p)  # FIX07-04: missing, unreadable and corrupt are told apart
    if k == "link":
        return None, ["P-LINK CURRENT is a link"]
    if k == "missing":
        return None, ["P-MISSING no CURRENT"]
    if k.startswith("io:"):
        return None, [f"P-IO CURRENT cannot be examined ({k[3:]})"]
    if k != "file":
        return None, ["P-TYPE CURRENT is not a regular file"]
    try:
        raw = read_bytes(p)
    except OSError as x:
        return None, [f"P-IO CURRENT cannot be read ({type(x).__name__})"]
    try:
        ptr = strict_json(raw)
    except (ValueError, UnicodeDecodeError, RecursionError) as x:
        return None, [f"P-JSON CURRENT is not valid JSON ({x})"]
    if not isinstance(ptr, dict):
        return None, ["P-TYPE CURRENT is not a JSON object"]
    e = []
    if set(ptr) != set(POINTER_KEYS):
        e.append(f"P-KEYS missing {sorted(set(POINTER_KEYS) - set(ptr))}, unexpected {sorted(set(ptr) - set(POINTER_KEYS))}")
    for k in POINTER_KEYS:
        if k in ptr and not isinstance(ptr[k], str):
            e.append(f"P-TYPE {k} is {type(ptr[k]).__name__}, not a string")
    if e:
        return None, e
    if ptr["label"] != label or not label_ok(ptr["label"]):
        e.append(f"P-LABEL CURRENT label {ptr['label']!r} != {label!r}")
    if ptr["status"] != STATUS:
        e.append(f"P-STATUS {ptr['status']!r} is not {STATUS}")
    if not HEX16.match(ptr["version"]):
        e.append(f"P-VERSION {ptr['version']!r} is not 16 lowercase hex (no paths allowed)")
    if not HEX64.match(ptr["manifest_sha256"]):
        e.append("P-HASH manifest_sha256 is not 64 lowercase hex")
    elif HEX16.match(ptr["version"]) and ptr["manifest_sha256"][:16] != ptr["version"]:
        e.append("P-HASH version is not the manifest_sha256 prefix")
    if raw != jbytes(ptr):
        e.append("P-FORM CURRENT is not in the canonical form the gate writes")
    return (ptr if not e else None), e


def evaluate_pointer(root, label, ctx=None):
    """CURRENT and its target. Returns (ptr_or_None, pointer_errors, integrity_errors, approval)."""
    ld = label_dir(root, label)
    ptr, pe = read_pointer(ld, label)
    if pe:
        return None, pe, [], None
    vdir = os.path.join(ld, ptr["version"])
    ie, ae = evaluate_release(vdir, label, root, ptr["manifest_sha256"], ctx)  # link, inside-the-root, L1, L2, L3
    return ptr, [], ie, ae


def check_pointer(root, label, ctx=None):
    """(ptr, errors): ptr only when CURRENT is valid at every level requested (L3 when a policy is given)."""
    ptr, pe, ie, ae = evaluate_pointer(root, label, ctx)
    e = pe or ie or (ae or [])
    return (ptr if not e else None), e


def raw_pointer_version(ld):
    p = os.path.join(ld, "CURRENT")
    try:
        if os.path.isfile(p) and not is_link(p):
            d = strict_json(read_bytes(p))
            v = d.get("version") if isinstance(d, dict) else None
            return v if isinstance(v, str) and HEX16.match(v) else None
    except (OSError, ValueError, UnicodeDecodeError, RecursionError):
        return None
    return None


def journal_line(rec):
    return json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def read_journal(ld, label):
    p = os.path.join(ld, JOURNAL)
    k = path_kind(p)  # FIX07-04
    if k == "link":
        return None, ["J-LINK journal is a link"]
    if k == "missing":
        return None, ["J-MISSING no journal"]
    if k.startswith("io:"):
        return None, [f"J-IO journal cannot be examined ({k[3:]})"]
    if k != "file":
        return None, ["J-TYPE journal path is not a regular file"]
    try:
        raw = read_bytes(p)
    except OSError as x:
        return None, [f"J-IO journal cannot be read ({type(x).__name__})"]
    if not raw:
        return None, ["J-EMPTY journal has no records"]
    if not raw.endswith(b"\n"):
        return None, ["J-TORN journal does not end with a complete record"]
    try:
        lines = raw.decode("ascii").split("\n")[:-1]
    except UnicodeDecodeError:
        return None, ["J-FORM journal is not ASCII"]
    recs, prev, e = [], ZERO64, []
    for n, line in enumerate(lines, 1):
        try:
            r = strict_json(line.encode("ascii"))
        except (ValueError, RecursionError) as x:
            return None, [f"J-JSON record {n} ({x})"]
        if not isinstance(r, dict) or set(r) != set(JOURNAL_KEYS):
            return None, [f"J-KEYS record {n}"]
        ok = (is_int(r["seq"]) and r["seq"] == n and r["event"] == "CURRENT_SET" and r["label"] == label
              and isinstance(r["version"], str) and HEX16.match(r["version"])
              and is_hex64(r["manifest_sha256"]) and r["manifest_sha256"][:16] == r["version"]
              and r["prev_record_sha256"] == prev
              and (r["prev_version"] is None or (isinstance(r["prev_version"], str) and HEX16.match(r["prev_version"])))
              and (n == 1 or r["prev_version"] == recs[-1]["version"]) and line == journal_line(r))
        if not ok:
            return None, [f"J-CHAIN record {n} breaks the journal contract (seq, label, hashes, chain or form)"]
        recs.append(r)
        prev = sha_bytes(line.encode("ascii"))
    return recs, e


def journal_write(ld, label, recs, version, msha, prev_version, run):
    prev = sha_bytes(journal_line(recs[-1]).encode("ascii")) if recs else ZERO64
    rec = {"seq": len(recs) + 1, "event": "CURRENT_SET", "label": label, "version": version, "manifest_sha256": msha,
           "prev_version": prev_version, "prev_record_sha256": prev}
    body = "".join(journal_line(r) + "\n" for r in recs + [rec]).encode("ascii")
    replace_file(os.path.join(ld, JOURNAL), body, run)
    return recs + [rec]


REVERIFY = ("re-verification required: run verify --policy <the approved policy> and then recover --policy <the approved "
            "policy> (nothing was rolled back)")


def set_current(ld, label, version, msha, run):
    replace_file(os.path.join(ld, "CURRENT"),
                 jbytes({"label": label, "version": version, "manifest_sha256": msha, "status": STATUS}), run, "pointer")


def version_dirs(ld):
    try:
        names = sorted(os.listdir(ld))
    except OSError:
        return []
    return [n for n in names if n not in RESERVED_LABEL_ENTRIES and (os.path.isdir(os.path.join(ld, n)) or
                                                                     is_link(os.path.join(ld, n)))]


# ---------------------------------------------------------------- measured release state (FIX07-03/04)
IO_PREFIXES = ("P-IO", "J-IO", "V-IO", "L-IO")


def io_errors(errs):
    """FIX07-04: the read failures among errors (a read failure is not damage and never triggers a repair)."""
    return [x for x in errs if isinstance(x, str) and x.startswith(IO_PREFIXES)]


def file_state(p):
    k = path_kind(p)
    if k == "file":
        try:
            return sha_bytes(read_bytes(p))
        except OSError as x:
            return f"UNREADABLE({type(x).__name__})"
    return {"missing": "MISSING", "link": "LINK", "dir": "DIRECTORY"}.get(k, k.upper())


def label_state(root, label):
    """The release state of one label, measured: CURRENT and journal bytes (SHA-256, or MISSING / UNREADABLE / LINK /
    DIRECTORY), the version CURRENT names, the number of journal records and the entries of the label folder. Result
    lines compare two such measurements; they are never derived from the code path a command took."""
    ld = label_dir(root, label)
    k = path_kind(ld)
    if k != "dir":
        return {"folder": k, "current": "NO_LABEL_FOLDER", "journal": "NO_LABEL_FOLDER", "entries": [],
                "current_version": None, "journal_records": None}
    try:
        names = sorted(os.listdir(ld))
    except OSError as x:
        names = [f"UNLISTABLE({type(x).__name__})"]
    jp = os.path.join(ld, JOURNAL)
    js = file_state(jp)
    nrec = None
    if HEX64.match(js):
        try:
            nrec = read_bytes(jp).count(b"\n")
        except OSError:
            nrec = None
    return {"folder": "dir", "current": file_state(os.path.join(ld, "CURRENT")), "journal": js,
            "current_version": raw_pointer_version(ld), "journal_records": nrec,
            "entries": [n for n in names if n not in RESERVED_LABEL_ENTRIES]}


def _cur_word(s):
    c = s.get("current")
    if s.get("current_version"):
        return s["current_version"]
    return "invalid" if c and HEX64.match(c) else str(c)


MEASURED_KINDS = ("MISSING", "LINK", "DIRECTORY", "NO_LABEL_FOLDER")


def current_unknown(s):
    """FIX08-01: True when the measured CURRENT is not a known state (it could not be read or examined)."""
    c = s.get("current")
    return not (isinstance(c, str) and (HEX64.match(c) or c in MEASURED_KINDS))


def absent_same(v):
    """FIX08-01: no label folder and a missing file are the same state of CURRENT or the journal (there is none)."""
    return "MISSING" if v == "NO_LABEL_FOLDER" else v


def state_change(before, after):
    """(current_changed, text) for a result line, from two measurements. FIX08-01: when the two measurements of CURRENT
    differ and one of them could not be read, whether CURRENT changed is not known: current_changed is None and the
    text says UNKNOWN (never CHANGED). The same unreadable state in both measurements stays "UNCHANGED (UNREADABLE...)"
    as in DPLUS-07 (the command stopped on it; its bytes were not compared). A label folder created without CURRENT or
    journal is not a change of CURRENT or journal (both absent before and after)."""
    if (current_unknown(before) or current_unknown(after)) and before.get("current") != after.get("current"):
        cur_changed = None
        cur = f"UNKNOWN (before {_cur_word(before)}; after {_cur_word(after)}: not measurable, re-verification required)"
    else:
        cur_changed = absent_same(before.get("current")) != absent_same(after.get("current"))
        cur = (f"CHANGED {_cur_word(before)} -> {_cur_word(after)}" if cur_changed else f"UNCHANGED ({_cur_word(after)})")
    if absent_same(before.get("journal")) == absent_same(after.get("journal")):
        jr = "UNCHANGED"
    else:
        def recs(s):
            return s.get("journal_records") if s.get("journal_records") is not None else s.get("journal")
        jr = f"CHANGED (records {recs(before)} -> {recs(after)})"
    added = sorted(set(after.get("entries", [])) - set(before.get("entries", [])))
    removed = sorted(set(before.get("entries", [])) - set(after.get("entries", [])))
    vf = "UNCHANGED" if not added and not removed else f"added {added} removed {removed}"
    return cur_changed, f"current {cur}; journal {jr}; label folder entries {vf}"


# ---------------------------------------------------------------- root lock (FIX-02, unchanged)
class RootLock:
    """Exclusive inter-process lock on ROOT/.gate.lock, held by an open handle (released by the OS when the process
    ends, however it ends). Windows: msvcrt.locking on byte 0 (mandatory, per handle). POSIX: fcntl.flock (advisory,
    per open file description). The owner note is information only and is never used to decide liveness."""

    def __init__(self, root, command, label=None, timeout=DEFAULT_LOCK_TIMEOUT, run=None):
        self.root, self.command, self.label = root, command, label
        self.timeout = max(0.0, float(timeout))
        self.run = run or uuid.uuid4().hex[:12]
        self.fd = None
        self.path = os.path.join(root, LOCK_FILE)

    @staticmethod
    def _try(fd):
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _release(fd):
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)

    def holder_note(self):
        try:
            return " ".join(read_bytes(os.path.join(self.root, LOCK_OWNER)).decode("utf-8", "replace").split())[:400]
        except OSError:
            return "(no owner note)"

    def __enter__(self):
        # A denied lock is an acquisition failure, before any release work.
        try:
            return self._acquire()
        except OSError as x:
            raise Fault(f"root lock acquisition failed ({type(x).__name__}: {x})") from x

    def _acquire(self):
        os.makedirs(self.root, exist_ok=True)
        if is_link(self.path):
            raise LockBusy(f"{LOCK_FILE} is a link; refused")
        deadline = time.monotonic() + self.timeout
        while True:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0), 0o644)
            try:
                self._try(fd)
            except OSError as x:
                os.close(fd)
                if x.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, getattr(errno, "EDEADLOCK", 36),
                                   errno.EDEADLK):
                    raise
                if time.monotonic() >= deadline:
                    raise LockBusy(f"{LOCK_FILE} held by another gate process after {self.timeout:g} s "
                                   f"(owner note, informational only: {self.holder_note()})")
                time.sleep(0.05)
                continue
            # the path must still name the file we locked (POSIX: someone could have unlinked/replaced it)
            try:
                a, b = os.fstat(fd), os.stat(self.path)
                same = (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino) or not (a.st_ino and b.st_ino)
            except OSError:
                same = False
            if not same:
                self._release(fd)
                os.close(fd)
                continue
            self.fd = fd
            break
        try:
            note = {"pid": os.getpid(), "run": self.run, "command": self.command, "label": self.label,
                    "acquired_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            replace_file(os.path.join(self.root, LOCK_OWNER), jbytes(note), self.run)
        except OSError:
            pass
        try:
            fault("locked")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc):
        if self.fd is None:
            return False
        try:
            if exc and exc[0] is None:
                fault("unlock")
        finally:
            try:
                os.remove(os.path.join(self.root, LOCK_OWNER))
            except OSError:
                pass
            self._release(self.fd)
            os.close(self.fd)
            self.fd = None
        return False


# ---------------------------------------------------------------- recovery (lock held; FIX-03 + FIX-06-01/06)
def journal_target_errors(root, label, recs, ctx):
    """FIX08-02: L1-L3 errors of the journal's last target (the version a recovery would restore CURRENT to)."""
    tgt = recs[-1]
    return release_errors(os.path.join(label_dir(root, label), tgt["version"]), label, root, tgt["manifest_sha256"], ctx)


def recover_label(root, label, log, problems, ctx=None, stopped=None, facts=None):
    """Recovery of one label under the policy given (None = no policy: L1+L2 only, approval NOT_CHECKED).
    Returns True when the label was handled (False = left untouched). FIX08-02: a label whose recovery stops on a
    read failure or on a path-rule problem of its own folders is added to `stopped`; recover() then leaves its
    staging in place too, so nothing of that label changes. FIX09-02/03: when `facts` is given, facts[label] records
    what this recovery did that the measured states alone cannot tell: "rewrite" (STARTED before CURRENT is replaced,
    then CONFIRMED, UNVERIFIED when the rewritten CURRENT could not be read back or checked, VALIDATION_FAILED when its
    check failed) and "quarantined" (the version folders moved to .quarantine/ by this run)."""
    fact = facts.setdefault(label, {}) if facts is not None else {}

    def stop():
        if stopped is not None:
            stopped.add(label)
        return False
    ld = label_dir(root, label)
    lp = layout_problems(root, label) if label_ok(label) else []  # FIX07-01: the same rule as verify and build
    if not label_ok(label) or lp or path_kind(ld) != "dir":
        why = "; ".join(lp) if lp else ("invalid label name" if not label_ok(label) else
                                        f"ROOT/releases/{label} is {describe_kind(path_kind(ld))}")
        problems.append(f"RECOVER {label}: not a usable label folder ({why}); left in place, nothing read or changed "
                        f"(its staging, if any, is left in place too)")
        return stop()
    if ctx is not None and label not in ctx.allow:
        problems.append(f"RECOVER {label}: label is not in the given policy's release allowlist; CURRENT, journal and "
                        f"versions left untouched (approval cannot be established under this policy)")
        return False
    nopol = "" if ctx is not None else "; approval NOT_CHECKED (no --policy)"
    # FIX07-04: read the control state before any change; a read failure leaves the whole label as it is
    try:
        names = sorted(os.listdir(ld))
    except OSError as x:
        problems.append(f"RECOVER {label}: L-IO label folder cannot be listed ({type(x).__name__}); a read failure is "
                        f"not damage: nothing changed (state preserved; restore read access and run recover again)")
        return stop()
    ptr, pe, ie, ae = evaluate_pointer(root, label, ctx)
    recs, jerr = read_journal(ld, label)
    ioe = io_errors(pe + ie + jerr)
    terr = None  # FIX08-02: the journal target is read now, before any change, when CURRENT would be restored from it
    if not ioe and (pe or ie) and not jerr and recs and ctx is not None:
        terr = journal_target_errors(root, label, recs, ctx)
        ioe = io_errors(terr)
    if ioe:
        problems.append(f"RECOVER {label}: {'; '.join(ioe[:3])}; a read failure is not damage: CURRENT, journal, "
                        f"temp files, version folders and staging left as they are (state preserved; restore read "
                        f"access and run recover again)")
        return stop()
    for n in names:
        if n.startswith("CURRENT.tmp.") or n.startswith(JOURNAL + ".tmp."):
            k = path_kind(os.path.join(ld, n))
            if k == "file":
                os.remove(os.path.join(ld, n))
                log.append(f"RECOVER removed temp file of a dead run {label}/{n}")
            else:
                problems.append(f"RECOVER {label}: entry {n} is {describe_kind(k)}, not a temp file the gate writes; "
                                f"left in place")
    current_ok = False
    if pe or ie:
        perr = pe or ie
        if perr == ["P-MISSING no CURRENT"] and jerr == ["J-MISSING no journal"] and not version_dirs(ld):
            return True  # empty label folder (a build that stopped before promotion): nothing to recover
        if jerr:
            problems.append(f"RECOVER {label}: CURRENT invalid ({'; '.join(perr)}) and no usable journal "
                            f"({'; '.join(jerr)}); target cannot be confirmed; CURRENT left as it is")
        elif ctx is None:
            problems.append(f"RECOVER {label}: CURRENT invalid ({'; '.join(perr)}); not restored: restoring CURRENT "
                            f"needs --policy, because without a policy the approval of the journal target "
                            f"{recs[-1]['version']} cannot be checked (FIX-06-01); CURRENT left as it is")
        else:
            tgt = recs[-1]
            if terr is None:
                terr = journal_target_errors(root, label, recs, ctx)
            if terr:
                problems.append(f"RECOVER {label}: CURRENT invalid ({'; '.join(perr)}); journal target {tgt['version']} "
                                f"(record {tgt['seq']}) fails the contract{' or the policy' if ctx else ''} "
                                f"({'; '.join(terr[:3])}); not repaired")
            else:
                fact["rewrite"] = "STARTED"  # FIX09-02: CURRENT is about to be replaced; not confirmed until read back
                set_current(ld, label, tgt["version"], tgt["manifest_sha256"], uuid.uuid4().hex[:12])
                ptr2, perr2 = check_pointer(root, label, ctx)
                if perr2:
                    unread = io_errors(perr2)
                    fact["rewrite"] = "UNVERIFIED" if unread else "VALIDATION_FAILED"
                    problems.append(f"RECOVER {label}: CURRENT rewrite did not validate ({'; '.join(perr2)}); "
                                    + ("the rewritten CURRENT could not be read back or checked (a read failure): "
                                       if unread else "the rewritten CURRENT failed its check: ")
                                    + "this rewrite is not confirmed")
                else:
                    fact["rewrite"] = "CONFIRMED"
                    current_ok = True
                    log.append(f"RECOVER CURRENT of {label} was invalid ({'; '.join(perr)}); restored to {tgt['version']} "
                               f"from journal record {tgt['seq']} after a full contract check and approval under the "
                               f"given policy")
    elif ae:
        problems.append(f"RECOVER {label}: CURRENT {ptr['version']} is intact but not approved under the given policy "
                        f"({'; '.join(ae[:3])}); left as it is (a build of this label under this policy replaces it)")
    else:
        current_ok = True
        if jerr:
            problems.append(f"RECOVER {label}: CURRENT valid but journal unusable ({'; '.join(jerr)}); a build of "
                            f"this label re-initialises it")
        elif not any(r["version"] == ptr["version"] and r["manifest_sha256"] == ptr["manifest_sha256"] for r in recs):
            problems.append(f"RECOVER {label}: CURRENT {ptr['version']} is not recorded in the journal")
        elif recs[-1]["version"] != ptr["version"]:
            t = recs[-1]
            te, ta = evaluate_release(os.path.join(ld, t["version"]), label, root, t["manifest_sha256"], ctx)
            state = ("cannot be read (" + "; ".join(io_errors(te)[:2]) + ")" if io_errors(te) else
                     "fails the contract") if te else ("is not approved under the given policy" if ta else
                                                     ("is intact" + nopol if ta is None else "is approved"))
            log.append(f"RECOVER NOTE {label}: journal records a later promotion to {t['version']} that did "
                       f"not reach CURRENT ({t['version']} {state}); CURRENT {ptr['version']} is valid and kept "
                       f"(a build completes it)")
    # FIX-06-06: damaged version folders. With a valid CURRENT every other damaged folder is quarantined; otherwise
    # folders named by CURRENT or the journal stay in place as evidence for the operator.
    if current_ok:
        protected = {raw_pointer_version(ld)}
    else:
        protected = {raw_pointer_version(ld)} | {r["version"] for r in (recs or [])}
    for n in version_dirs(ld):
        p = os.path.join(ld, n)
        if n in protected:
            continue
        ve = check_release_dir(p, label, None, root)
        if not ve:
            continue
        if io_errors(ve):  # FIX07-04: a folder that cannot be read is not damaged: it stays where it is
            problems.append(f"RECOVER {label}: version folder {n} cannot be read ({'; '.join(io_errors(ve)[:2])}); a "
                            f"read failure is not damage: left in place")
            continue
        q = os.path.join(root, ".quarantine", f"{label}.{n}.{uuid.uuid4().hex[:8]}")
        os.rename(p, q)
        fact["quarantined"] = fact.get("quarantined", 0) + 1
        log.append(f"RECOVER quarantined invalid non-current entry {label}/{n}")
    return True


def staging_owner(name):
    """The label a staging entry <label>.<run> belongs to."""
    return name.rsplit(".", 1)[0]


class MarkerCleanupFault(Fault):
    """A newly created marker may still be inside a retained staging folder."""


def move_failed_staging(src, dest, message):
    """Under RootLock, mark a directory before rename and undo only our own exclusive create."""
    name = os.path.basename(src)
    retained = f"staging {name} retained"
    if path_kind(dest) != "missing":
        raise Fault(f"{retained}: destination not known to be absent")
    kind = path_kind(src)
    if kind == "missing" or kind.startswith("io:"):
        raise Fault(f"{retained}: cannot confirm source ({kind})")
    marker = None
    action = "cannot move to .failed/"
    try:
        if kind == "dir" and message is not None:
            path = os.path.join(src, "FAILED.txt")
            if path_kind(path) != "missing":
                raise Fault(f"{retained}: FAILED.txt not known to be absent")
            action = "FAILED.txt cannot be written"
            with open(path, "x", encoding="utf-8") as f:
                marker = path
                f.write(message)
            action = "cannot move to .failed/"
        os.rename(src, dest)
    except OSError as x:
        reason = f"{retained}: {action} ({type(x).__name__})"
        if marker is not None:
            try:
                os.unlink(marker)
            except OSError as cleanup:
                raise MarkerCleanupFault(f"{reason}; FAILED.txt cleanup failed ({type(cleanup).__name__}); "
                                         "inspect retained staging before retry") from cleanup
        raise Fault(reason) from x


def move_abandoned_staging(root, log, label=None, keep=(), held=()):
    """Dead staging to .failed/. FIX08-02: staging of a label in `keep` (its recovery stopped) stays where it is.
    FIX10-01: so does the staging of a label in `held` (a label collision set)."""
    sd = os.path.join(root, ".staging")
    names = _listing(root, ".staging")
    if not isinstance(names, list):
        raise Fault(f"cannot enumerate ROOT/.staging before move ({names})")
    for n in names:
        if label is not None and staging_owner(n) != label:
            continue
        if staging_owner(n) in held:
            log.append(f"RECOVER kept staging {n} in place: label {staging_owner(n)} is held (label collision set; "
                       f"state preserved)")
            continue
        if staging_owner(n) in keep:
            log.append(f"RECOVER kept staging {n} in place: the recovery of {staging_owner(n)} stopped (state preserved)")
            continue
        src_p = os.path.join(sd, n)
        q = os.path.join(root, ".failed", n + ".abandoned")
        move_failed_staging(src_p, q, "abandoned staging of a dead run (found while holding the root lock); "
                                      "never promoted\n")
        log.append(f"RECOVER moved abandoned staging {n} to .failed/")


def only_io(errs):
    """FIX09-03: True when every error is a read failure (the check was not completed; nothing was found damaged)."""
    return bool(errs) and len(io_errors(errs)) == len(errs)


def label_summary(root, label, ctx, quarantined=0):
    """Re-verification line printed after recovery (FIX-06-06). FIX09-03: measured categories are kept apart. CURRENT:
    valid (OK), UNKNOWN (CURRENT itself cannot be read), NOT_CHECKED (its version folder could not be read: a read
    failure, not damage), or invalid (FAILED: damage or a contract violation was found). Non-current version folders:
    damaged (a contract violation was found in what could be read), unreadable (only read failures: the check was not
    completed; never counted as damaged), and those quarantined by this run."""
    ld = label_dir(root, label)
    ptr, pe, ie, ae = evaluate_pointer(root, label, ctx)
    damaged, partial, unreadable = [], [], []
    for n in version_dirs(ld):
        if ptr and n == ptr["version"]:
            continue
        ve = check_release_dir(os.path.join(ld, n), label, None, root)
        if not ve:
            continue
        if only_io(ve):
            unreadable.append(n)
        else:
            damaged.append(n)
            if io_errors(ve):
                partial.append(n)
    if ptr and not ie:
        cur, lv, apv = f"CURRENT {ptr['version']}", "structure+integrity OK", approval_word(ae)
    elif only_io(pe):
        cur = f"CURRENT UNKNOWN (cannot be read: {'; '.join(pe[:2])}; re-verification required)"
        lv, apv = "structure+integrity NOT_CHECKED (a read failure, not damage)", "not evaluated"
    elif ptr and only_io(ie):
        cur = f"CURRENT {ptr['version']}"
        lv = f"structure+integrity NOT_CHECKED (a read failure, not damage: {'; '.join(ie[:2])})"
        apv = "not evaluated"
    else:
        cur, lv, apv = "CURRENT invalid", "structure+integrity FAILED", "not evaluated"
    extra = f" ({len(partial)} of them also with read failures: check not completed)" if partial else ""
    return (f"RECOVER RESULT {label}: {cur}; {lv}; approval {apv}; non-current version folders: damaged (contract "
            f"violation found) left {len(damaged)}{extra}, unreadable (read failure only, check not completed, not "
            f"counted as damaged) left {len(unreadable)}, quarantined by this run {quarantined}")


def staging_entries(root):
    """FIX08-02: the entries of ROOT/.staging by owning label (measured, not followed)."""
    sd = os.path.join(root, ".staging")
    out = {}
    if path_kind(sd) != "dir":
        return out
    try:
        names = sorted(os.listdir(sd))
    except OSError:
        return out
    for n in names:
        out.setdefault(staging_owner(n), []).append(n)
    return out


NO_FOLDER_STATE = {"folder": "missing", "current": "NO_LABEL_FOLDER", "journal": "NO_LABEL_FOLDER", "entries": [],
                   "current_version": None, "journal_records": None}


def _listing(root, d):
    """FIX10-01: the exact entry names of ROOT/<d>: [] when it is absent, None when it is not a plain directory (a
    layout problem, reported by layout_problems), "io:<error>" when it cannot be listed."""
    p = os.path.join(root, d)
    k = path_kind(p)
    if k == "missing":
        return []
    if k != "dir":
        return k if k.startswith("io:") else None
    try:
        return sorted(os.listdir(p))
    except OSError as x:
        return "io:" + type(x).__name__


def collision_lists(root):
    return {d: _listing(root, d) for d in ("releases", "diagnostics", ".staging")}


def label_collisions(root, ctx=None, extra=(), lists=None, extra_anchors=True):
    """FIX10-01 (D09-O02, D10-F01; DEC-0258 option A: the whole collision set is held). Every label name of the root
    in a collision relation with another one, identified before anything is changed:
      normalisation  two different names whose norm_name (NFC + casefold) is equal;
      same object    distinct names of the same listed object, or a spelling resolving to a listed object
                     (measured with lstat and the file identity, nothing is followed).
    Names that take part: the valid label names among the entries of ROOT/releases and ROOT/diagnostics and the owners
    of ROOT/.staging entries, the labels of the given policy (release allowlist and diagnostic_only) and `extra` (the
    label a build was asked for). The original spelling of every name is kept: the normalised name is used only to
    group names, never to look up an approval or to name, rename or write anything.
    Returns (groups, unexamined): groups is the sorted list of collision sets (sorted lists of 2 or more names, each
    with at least one name found under ROOT or, when extra_anchors is true, given in `extra`; UD10-05 B: verify passes
    extra_anchors=False, as it reads and never creates the label, so a set of names that only the policy and the
    request spell is not a collision found under ROOT); unexamined maps a name whose identity could not be
    established (its path cannot be examined, the file system gives no file identity, or it resolves to an object that
    is not listed) to the reason."""
    if lists is None:
        lists = collision_lists(root)
    found = set()
    for d, listed in lists.items():
        if isinstance(listed, list):
            names = map(staging_owner, listed) if d == ".staging" else listed
            found.update(n for n in names if label_ok(n))
    wanted = set(x for x in extra if label_ok(x))
    pol = (set(ctx.allow) | set(ctx.diagnostic_only)) if ctx is not None else set()
    parent = {n: n for n in found | wanted | set(x for x in pol if label_ok(x))}

    def find(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    def union(x, y):
        parent.setdefault(x, x)
        parent.setdefault(y, y)
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[max(rx, ry)] = min(rx, ry)
    by_norm = {}
    for n in sorted(parent):
        by_norm.setdefault(norm_name(n), []).append(n)
    for ns in by_norm.values():
        for x in ns[1:]:
            union(ns[0], x)
    unexamined = {}
    objects = {}
    for d, listed in lists.items():
        if not isinstance(listed, list):
            # An unreadable namespace can hide a second spelling of *any*
            # participating name, even if lookup of the exact child works.
            for n in found | wanted:
                unexamined.setdefault(n, f"ROOT/{d} cannot be listed ({listed})")
            continue
        if not listed:
            continue
        ids = {}
        for e in listed:
            owner = staging_owner(e) if d == ".staging" else e
            try:
                st = os.lstat(os.path.join(root, d, e))
            except OSError as x:
                if label_ok(owner):
                    unexamined.setdefault(owner, f"ROOT/{d}/{e} cannot be examined ({type(x).__name__})")
                continue
            if not st.st_ino:
                if label_ok(owner):
                    unexamined.setdefault(owner, f"ROOT/{d}/{e} has no file identity")
                continue
            identity = (st.st_dev, st.st_ino)
            ids[identity] = e
            if label_ok(owner):
                union(owner, objects.setdefault(identity, owner))
        if d == ".staging":
            continue
        for n in sorted(found | wanted | set(x for x in pol if label_ok(x))):
            if n in listed:
                continue
            try:
                st = os.lstat(os.path.join(root, d, n))
            except FileNotFoundError:
                continue
            except OSError as x:
                unexamined.setdefault(n, f"ROOT/{d}/{n} cannot be examined ({type(x).__name__})")
                continue
            e = ids.get((st.st_dev, st.st_ino)) if st.st_ino else None
            if e is None:
                unexamined.setdefault(n, f"ROOT/{d}/{n} exists but is not an entry of ROOT/{d} under this spelling and "
                                         f"its file identity matches no listed entry")
            else:
                union(n, e)
    sets = {}
    for n in parent:
        sets.setdefault(find(n), []).append(n)
    anchors = found | wanted if extra_anchors else found
    groups = sorted(sorted(g) for g in sets.values() if len(g) > 1 and any(x in anchors for x in g))
    return groups, unexamined


def label_hold_errors(root, label, ctx=None):
    """FIX10-01: the reasons build holds `label` (empty: no hold): the label is in a collision set, or the identity of
    its name cannot be established. Nothing is written for a held label (no publication, no own-label recovery, no
    staging move, no report)."""
    groups, unexamined = label_collisions(root, ctx, (label,))
    e = [f"G-COLLISION label {label} is in a label collision set {g} (names equal after NFC + casefold, or resolving "
         f"to the same file system object); publication and every change of this set are held (DEC-0258 A); "
         f"resolve the names by hand" for g in groups if label in g]
    if label in unexamined:
        e.append(f"G-COLLISION the identity of label {label} cannot be established ({unexamined[label]}); held")
    return e


def verify_hold_errors(root, label, ctx=None):
    """UD10-05 B (approved 2026-12-13): the reasons verify does not report the release read under `label` (empty: no
    hold), with the UD10-01 equivalence, the UD10-02 participants and the UD10-07 uncertainty rules of recover and
    build (label_collisions). Two kinds, worded apart:
      V-COLLISION  `label` is in a collision set found under ROOT (a confirmed collision);
      V-IDENTITY   the identity of the name `label` cannot be established: its own path cannot be examined or has no
                   file identity, it resolves to an object that is not listed, or a namespace that could hide another
                   spelling of it (ROOT/releases, ROOT/diagnostics, ROOT/.staging) cannot be listed. Not a confirmed
                   collision, but never a success (fail closed).
    A name that only the policy and the request spell is not a collision (extra_anchors=False); an unexamined name
    outside the set of `label` does not hold it (UD10-07: the provable minimum). Nothing is written."""
    groups, unexamined = label_collisions(root, ctx, (label,), extra_anchors=False)
    mine = [g for g in groups if label in g]
    e = [f"V-COLLISION label {label} is in a label collision set {g} found under ROOT (names equal after NFC + "
         f"casefold, or resolving to the same file system object)" for g in mine]
    for n in sorted(set(x for g in mine for x in g) | {label}):
        if n in unexamined:
            e.append(f"V-IDENTITY the identity of label name {n} cannot be established ({unexamined[n]}); not a "
                     f"confirmed collision, but the name cannot be shown to be free of one")
    return e


def all_label_states(root):
    """label_state of every entry of ROOT/releases (not followed when releases breaks the path rule), each with the
    label's staging entries (FIX08-02); a label that has staging but no label folder is measured as well.
    FIX10-02 (D10-F02): such a staging owner is measured by its exact spelling: when it is not an entry of
    ROOT/releases it has no label folder, even when the file system would resolve the name to an entry spelled
    otherwise. FIX10-03 (D10-F03): with no ROOT/releases folder the staging owners are still measured."""
    rel = os.path.join(root, "releases")
    k = path_kind(rel)
    if k == "missing":
        names = []
    elif k != "dir":
        return {}
    else:
        try:
            names = sorted(os.listdir(rel))
        except OSError:
            return {}
    stg = staging_entries(root)
    out = {n: label_state(root, n) for n in names}
    for n in stg:
        if n not in out:
            out[n] = dict(NO_FOLDER_STATE)
    for n in out:
        out[n]["staging"] = stg.get(n, [])
    return out


def recover_change_lines(before, after, unknown=None, unconfirmed=None):
    """FIX07-03: (labels whose CURRENT changed, lines) from two measurements of every label. FIX08: each label's
    staging entries are compared too; a label whose CURRENT cannot be measured is listed as UNKNOWN (added to
    `unknown`), never as changed. FIX09-02: `unconfirmed` maps a label whose CURRENT changed but was not confirmed by
    this run's own check to the reason; its line and the head line say so (the change is measured, not confirmed)."""
    empty = {"current": "NO_LABEL_FOLDER", "journal": "NO_LABEL_FOLDER", "entries": [], "current_version": None,
             "journal_records": None, "staging": []}
    unconfirmed = unconfirmed or {}
    lines, cur, unk, nm = [], [], [], []
    for lb in sorted(set(before) | set(after)):
        b, f = before.get(lb, empty), after.get(lb, empty)
        changed, text = state_change(b, f)
        if changed:
            cur.append(lb)
            if lb in unconfirmed:
                text += f"; CURRENT change NOT CONFIRMED ({unconfirmed[lb]})"
        elif changed is None:
            unk.append(lb)
        elif current_unknown(b):
            nm.append(lb)
        sb, sa = b.get("staging", []), f.get("staging", [])
        if sb or sa:
            gone, new = sorted(set(sb) - set(sa)), sorted(set(sa) - set(sb))
            text += "; staging " + ("UNCHANGED" if not gone and not new else f"removed {gone} added {new}")
        if (b.get("current"), b.get("journal"), b.get("entries"), sb) != (f.get("current"), f.get("journal"),
                                                                          f.get("entries"), sa) or changed is None:
            lines.append(f"RECOVER CHANGES {lb}: {text}")
    if unknown is not None:
        unknown.extend(unk)
    unc = [lb for lb in cur if lb in unconfirmed]
    unk_txt = (f"; CURRENT change not confirmed for {unc}" if unc else "") + \
        (f"; CURRENT UNKNOWN (not measurable) for {unk}" if unk else "")
    nm_txt = f"; CURRENT unreadable before and after for {nm} (not compared by its bytes)" if nm else ""
    head = (f"RECOVER CHANGES: CURRENT changed for {cur if cur else 'no label'}{unk_txt}; labels with changes "
            f"{len(lines)}{nm_txt}" if lines
            else f"RECOVER CHANGES: none (CURRENT, journal, version folders and staging of every label unchanged){nm_txt}")
    return cur, lines + [head]


def staging_only_stops(root, rel_names, problems, stopped, staging_names):
    """FIX09-01 (D08-A01, UD07-05): a label that has dead staging but no ROOT/releases/<label> entry (a first build that
    died before its label folder existed) is checked with the same label path rule as every other label, before
    anything is changed. A label whose ROOT/diagnostics/<label> (or releases/<label>) is not absent or a plain
    directory is stopped: added to `stopped`, so all of its staging stays where it is. A staging owner that is not a
    valid label name is root management as before (its staging is moved; the gate never writes such names)."""
    for label in sorted(set(map(staging_owner, staging_names)) - set(rel_names)):
        if not label_ok(label):
            continue
        lp = layout_problems(root, label)
        if lp:
            problems.append(f"RECOVER {label}: not a usable label ({'; '.join(lp)}); the label has no folder under "
                            f"ROOT/releases, only dead staging: its staging is left in place, nothing read or changed")
            stopped.add(label)


def recover(root, log, ctx=None, stopped=None, facts=None, held=None, problems=None):
    """Runs only while the root lock is held. Returns the list of problems it could not repair (empty = clean).
    Leftovers of dead runs: pointer/journal temp files removed, staging moved to .failed/. FIX07-01: raises
    LayoutError, before anything is changed, when the managed root layout breaks the path rule. FIX08-02: the labels
    whose recovery stopped (read failure, path-rule problem of their own folders) are collected in `stopped` and
    keep their staging; every other label is recovered as before. FIX09-01: labels known only from their staging get
    the same label path rule first, before any change. FIX09-02: `facts` collects what each label's recovery did.
    FIX10-01: before any change, every label of a collision set (label_collisions) is collected in `held`; nothing of
    it is read for repair or changed (CURRENT, journal, temp files, version folders, staging)."""
    if not isinstance(ctx, (PolicyCtx, type(None))):
        raise TypeError("recover() takes a PolicyCtx or None")
    lp = layout_problems(root)
    if lp:
        raise LayoutError(lp)
    # Preserve earlier observations even when a later operation raises.
    problems = [] if problems is None else problems
    ensure_layout(root)
    stopped = set() if stopped is None else stopped
    facts = {} if facts is None else facts
    held = set() if held is None else held
    lists = collision_lists(root)
    for d in ("releases", ".staging"):
        if not isinstance(lists[d], list):
            problems.append(f"RECOVER HELD: cannot enumerate ROOT/{d} ({lists[d]}); no label recovery attempted")
            return problems
    if not isinstance(lists["diagnostics"], list):
        problems.append(f"RECOVER cannot enumerate ROOT/diagnostics ({lists['diagnostics']})")
    rel_names = lists["releases"]
    groups, unexamined = label_collisions(root, ctx, lists=lists)
    for g in groups:
        problems.append(f"RECOVER HELD {g}: label collision set (names equal after NFC + casefold, or resolving to the "
                        f"same file system object); nothing of these labels read for repair or changed (CURRENT, "
                        f"journal, temp files, version folders, staging); automatic recovery, publication and moves of "
                        f"the whole set are held until the names are resolved by hand (DEC-0258 A)")
        held.update(g)
    staging_only_stops(root, set(rel_names) | held, problems, stopped, lists[".staging"])
    for n in sorted(unexamined):
        problems.append(f"RECOVER HELD ['{n}']: the identity of this label name cannot be established "
                        f"({unexamined[n]}); nothing of it read for repair or changed (DEC-0258 A)")
        held.add(n)
    try:
        root_names = sorted(os.listdir(root))
    except OSError as x:
        problems.append(f"RECOVER cannot enumerate ROOT ({type(x).__name__}); lock-owner temp file cleanup skipped")
        root_names = []
    for n in root_names:
        if n.startswith(LOCK_OWNER + ".tmp.") and path_kind(os.path.join(root, n)) == "file":
            os.remove(os.path.join(root, n))
    handled = []
    for label in rel_names:
        if label in held:
            continue
        if recover_label(root, label, log, problems, ctx, stopped, facts):
            handled.append(label)
    move_abandoned_staging(root, log, keep=stopped, held=held)
    for label in handled:
        log.append(label_summary(root, label, ctx, facts.get(label, {}).get("quarantined", 0)))
    return problems


# ---------------------------------------------------------------- commands
def policy_given(a):
    """FIX07-02: --policy omitted (None) means no policy. Any given value, the empty string included, is a policy that
    must load; it is never treated as omitted."""
    return getattr(a, "policy", None) is not None


def policy_word(ctx):
    """The policy bytes a command used, by SHA-256 (D06-L01: compare it with the approval record kept outside)."""
    return f"policy sha256 {ctx.sha}" if ctx is not None else "policy none (approval NOT_CHECKED)"


def cmd_contract(a):
    sys.stdout.write(json.dumps(RELEASE_CONTRACT, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return 0


def cmd_verify(a):
    if not label_ok(a.label):
        print(f"VERIFY: label {a.label!r} is not a valid label")
        return 7
    if not os.path.isdir(a.root):
        print(f"VERIFY {a.label}: no release root")
        return 7
    ctx = None
    if policy_given(a):
        try:
            ctx = load_policy(a.policy)
        except PolicyError as x:
            print(f"VERIFY {a.label}: FAILED V-POLICY the given policy cannot be used ({'; '.join(x.args[0][:6])}); "
                  f"nothing read or changed")
            return 7
    lp = layout_problems(a.root, a.label)
    if lp:
        print(f"VERIFY {a.label}: FAILED L-LAYOUT the managed root layout is not supported ({'; '.join(lp[:6])}); "
              f"nothing read or changed")
        return 7
    try:
        with RootLock(a.root, "verify", a.label, getattr(a, "lock_timeout", DEFAULT_LOCK_TIMEOUT)):
            lp = layout_problems(a.root, a.label)
            if lp:
                print(f"VERIFY {a.label}: FAILED L-LAYOUT the managed root layout is not supported "
                      f"({'; '.join(lp[:6])}); nothing read or changed")
                return 7
            held = verify_hold_errors(a.root, a.label, ctx)
            if held:
                return _verify_held(a, ctx, held, "")
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    code = _verify_locked(a, ctx)
            except BaseException:
                sys.stdout.write(buf.getvalue())
                raise
            # A process that ignores the root lock can add a spelling while the release is read: measured again.
            held = verify_hold_errors(a.root, a.label, ctx)
            if held:
                return _verify_held(a, ctx, held, " (appeared while the release was read; its result is discarded)")
            sys.stdout.write(buf.getvalue())
            return code
    except Fault as x:
        print(f"VERIFY {a.label}: FAILED ({x})")
        return 6
    except LockBusy as x:
        print(f"VERIFY {a.label}: LOCK_TIMEOUT {x}; nothing read or changed")
        return 8


def _verify_held(a, ctx, held, when):
    """UD10-05 B: a held label name. No CURRENT, approval or OK is reported for it; exit 7."""
    kinds = sorted(set(x.split(" ", 1)[0] for x in held))
    print(f"VERIFY {a.label}: FAILED {' + '.join(kinds)}{when}; the label name is held (DEC-0258 A, UD10-05 B): the "
          f"release under this name is not reported or approved; nothing changed")
    for x in held:
        print(f"  {x}")
    print(f"  levels: not evaluated (label name held); approval not evaluated; {policy_word(ctx)}")
    print("  resolve the names by hand (UD10-06), then verify again")
    return 7


def _verify_locked(a, ctx):
    ld = label_dir(a.root, a.label)
    ptr, pe, ie, ae = evaluate_pointer(a.root, a.label, ctx)
    e = pe or ie or (ae or [])
    notes = []
    if ptr is not None and not ie:
        recs, jerr = read_journal(ld, a.label)
        if jerr:
            e = e + ["V-JOURNAL " + "; ".join(jerr)]
        elif not any(r["version"] == ptr["version"] and r["manifest_sha256"] == ptr["manifest_sha256"] for r in recs):
            e = e + ["V-JOURNAL CURRENT is not recorded in the journal"]
        elif recs[-1]["version"] != ptr["version"]:
            notes.append(f"  NOTE journal records a later promotion to {recs[-1]['version']} that did not reach CURRENT")
    out, bad = [], []
    if os.path.isdir(ld):
        try:
            names = sorted(os.listdir(ld))
        except OSError as x:  # FIX07-04: a read failure is reported as one
            names = []
            e = e + [f"L-IO label folder cannot be listed ({type(x).__name__})"]
        for n in names:
            p = os.path.join(ld, n)
            if n in RESERVED_LABEL_ENTRIES:
                continue
            if os.path.isdir(p) or is_link(p):
                is_cur = bool(ptr) and n == ptr["version"]
                if is_cur:
                    vie, vae = ie, ae
                else:
                    vie, vae = evaluate_release(p, a.label, a.root, None, ctx)
                if vie:
                    out.append(f"  version {n}: INVALID {'; '.join(vie[:12])}{' (CURRENT)' if is_cur else ''}")
                    if not is_cur:
                        bad.append(n)
                else:
                    out.append(f"  version {n}: valid; approval {approval_word(vae)}"
                               f"{(' (' + '; '.join(vae[:3]) + ')') if vae else ''}{' (CURRENT)' if is_cur else ''}")
                    if vae and not is_cur:
                        notes.append(f"  NOTE version {n} is intact but not approved under the given policy; it is kept "
                                     f"and can never be promoted under this policy")
            elif n.startswith(("CURRENT.tmp.", JOURNAL + ".tmp.")):
                notes.append(f"  NOTE leftover temp file of a dead run {n} (recover removes it)")
            else:
                notes.append(f"  NOTE unexpected entry {n} in the label folder")
    shown = ptr["version"] if ptr is not None and not pe and not ie and not ae else "invalid"
    ok_word = "OK" if ctx is not None else "OK (structure and integrity only; approval NOT_CHECKED without --policy)"
    print(f"VERIFY {a.label}: CURRENT {shown} {ok_word if not e else 'FAILED ' + '; '.join(e[:40])}")
    lv = "structure+integrity " + ("OK" if ptr is not None and not ie else "FAILED")
    print(f"  levels: {lv}; approval {approval_word(ae) if ptr is not None and not ie else 'not evaluated'}; "
          f"{policy_word(ctx)}")
    if bad:
        print(f"  RESULT FAILED: non-current version folder(s) fail structure/integrity {bad} (verify is read-only; "
              f"recover{' --policy' if ctx else ''} quarantines them when CURRENT is valid)")
    print("\n".join(out + notes))
    return 0 if not e and not bad else 7


def cmd_recover(a):
    ctx = None
    if policy_given(a):
        try:
            ctx = load_policy(a.policy)
        except PolicyError as x:
            print(f"RECOVER: FAILED V-POLICY the given policy cannot be used ({'; '.join(x.args[0][:6])}); nothing changed")
            return 7
    if os.path.lexists(a.root) and (not os.path.isdir(a.root) or is_link(a.root)):
        print("RECOVER: the root path exists and is not a plain directory; nothing changed")
        return 7
    lp = layout_problems(a.root)
    if lp:
        print(f"RECOVER: FAILED L-LAYOUT the managed root layout is not supported ({'; '.join(lp[:6])}); nothing read, "
              f"written or cleaned; {policy_word(ctx)}")
        return 7
    log, problems, st, stopped, facts, held = [], [], {}, set(), {}, set()
    try:
        with RootLock(a.root, "recover", None, getattr(a, "lock_timeout", DEFAULT_LOCK_TIMEOUT)):
            st["before"] = all_label_states(a.root)
            try:
                recover(a.root, log, ctx, stopped, facts, held, problems)
            finally:
                st["after"] = all_label_states(a.root)
    except LayoutError as x:  # raised by recover() under the lock before anything was changed
        print(f"RECOVER: FAILED L-LAYOUT the managed root layout is not supported ({'; '.join(x.args[0][:6])}); "
              f"nothing read, written or cleaned; {policy_word(ctx)}")
        return 7
    except LockBusy as x:
        print(f"RECOVER: LOCK_TIMEOUT {x}; nothing changed")
        return 8
    except (Fault, OSError) as x:
        if not isinstance(x, Fault):
            traceback.print_exc()  # shown in full; the changes made before it are listed below
        return recover_report(st, log, problems, stopped, facts, ctx, x, held)
    except BaseException:
        if "after" in st:
            print("\n".join(log + problems + recover_change_lines(st["before"], st["after"])[1]))
        raise
    return recover_report(st, log, problems, stopped, facts, ctx, None, held)


def recover_judgement(before, after, facts, problems, exc=None, after_measured=True):
    """FIX09-02 (D08-A02, UD08-01): the exit code and outcome of one recover run, on every return path, from the two
    measurements of every label and what each label's recovery did (`facts`). Never from the code path alone.
      confirmed    CURRENT changed (measured) and this run read the rewritten CURRENT back and it passed its check
      unconfirmed  CURRENT cannot be measured after a change (UNKNOWN), or it changed and its check was not completed,
                   failed, or did not run (a change the run did not confirm is never reported as confirmed)
    Exit: 10 when any label is unconfirmed (re-verification required; nothing is rolled back); otherwise, after an
    error (Fault, OSError, lock release), 9 when a confirmed change was made and 6 when none was; on a normal end 0
    when no problem is left and 7 otherwise (a read failure or path problem left as it was stays 7).
    Returns (code, outcome, confirmed, unconfirmed: {label: reason}, unknown, change lines)."""
    unk = []
    changed, _ = recover_change_lines(before, after, unk)
    reasons = {"STARTED": "the rewritten CURRENT was not checked: the run stopped first",
               "UNVERIFIED": "the rewritten CURRENT could not be read back or checked (a read failure)",
               "VALIDATION_FAILED": "the rewritten CURRENT failed its check"}
    unconf = {lb: reasons.get(facts.get(lb, {}).get("rewrite"), "this run did not rewrite or check it")
              for lb in changed if facts.get(lb, {}).get("rewrite") != "CONFIRMED"}
    confirmed = [lb for lb in changed if lb not in unconf]
    cur, lines = recover_change_lines(before, after, None, unconf)
    unconfirmed = dict(unconf, **{lb: "CURRENT cannot be measured after this run (UNKNOWN)" for lb in unk})
    if not after_measured:  # the measurement after the run itself failed: no label's state is confirmed
        unconfirmed = {lb: "the state after this run could not be measured" for lb in before}
        confirmed, lines = [], ["RECOVER CHANGES: not measured (the measurement after this run failed)"]
    if unconfirmed:
        code, outcome = 10, "STATE_NOT_CONFIRMED"
    elif exc is not None:
        code, outcome = (9, "FAILED_AFTER_CONFIRMED_CHANGE") if confirmed else (6, "FAILED_CURRENT_UNCHANGED")
    else:
        code, outcome = (7, "PROBLEMS_LEFT") if problems else (0, "OK")
    return code, outcome, confirmed, unconfirmed, unk, lines


def recover_report(st, log, problems, stopped, facts, ctx, exc=None, held=()):
    """FIX09-02: prints the report of a recover run and returns its exit code. The same lines and the same judgement
    (recover_judgement) on the normal end and after an error: the log and problems, one RECOVER STOPPED line per
    stopped label, the RECOVER CHANGES lines, one RECOVER NOT CONFIRMED line per label whose state is not confirmed,
    and the RECOVER OUTCOME line (with the re-verification text when the exit is 10)."""
    before = st.get("before", {})
    after = st.get("after", before)
    measured = "after" in st or "before" not in st
    code, outcome, confirmed, unconfirmed, unk, lines = recover_judgement(before, after, facts, problems, exc, measured)
    if isinstance(exc, MarkerCleanupFault) and lines[-1].startswith("RECOVER CHANGES: none"):
        lines[-1] = "RECOVER CHANGES: no entry names or pointers changed; staging marker cleanup failed"
    if log or problems:
        print("\n".join(log + problems))
    elif exc is None:
        print("RECOVER nothing to do")
    for lb in sorted(stopped):  # FIX08-02: one line per stopped label, with its measured state
        b, f = before.get(lb, {}), after.get(lb, {})
        keys = ("current", "journal", "entries", "staging")
        same = all(b.get(k) == f.get(k) for k in keys)
        nmc = "; CURRENT unreadable before and after, not compared by its bytes" if current_unknown(b) else ""
        print(f"RECOVER STOPPED {lb}: recovery of this label stopped (read failure or path-rule problem, see above); "
              f"measured: {'nothing changed for this label (CURRENT, journal, label folder entries, staging' + nmc + ')' if same else 'CHANGED, see RECOVER CHANGES ' + lb}")
    for lb in sorted(held):  # FIX10-01: one line per held label, with its measured state (by its exact spelling)
        b, f = before.get(lb, {}), after.get(lb, {})
        same = all(b.get(k) == f.get(k) for k in ("current", "journal", "entries", "staging"))
        print(f"RECOVER HELD {lb}: held with its label collision set (see above); measured by this exact name: "
              f"{'nothing changed (CURRENT, journal, label folder entries, staging)' if same else 'CHANGED, see RECOVER CHANGES ' + lb}")
    print("\n".join(lines[:-1] + [lines[-1] + f"; {policy_word(ctx)}"]))
    for lb in sorted(unconfirmed):
        b, f = before.get(lb, {}), after.get(lb, {})
        print(f"RECOVER NOT CONFIRMED {lb}: {unconfirmed[lb]}; measured CURRENT before {_cur_word(b)}, after "
              f"{_cur_word(f)}; nothing was rolled back")
    if exc is not None:
        print(f"RECOVER: FAILED ({type(exc).__name__}: {exc}); exit {code}; {policy_word(ctx)}")
    print(f"RECOVER OUTCOME: {outcome}; exit {code}; CURRENT changed and confirmed for {confirmed or 'no label'}; "
          f"state not confirmed for {sorted(unconfirmed) or 'no label'}; stopped {sorted(stopped) or 'no label'}; "
          f"problems left {len(problems)}" + (f"; held {sorted(held)}" if held else "")
          + (f"; {REVERIFY}" if code == 10 else ""))
    return code


# ---------------------------------------------------------------- build (FIX-06-02, FIX07-01/03/04)
class Request:
    """Result of the request checks of one build (stage A without the lock, stage B under it)."""

    def __init__(self):
        self.code, self.errors = 0, []
        self.ctx = self.spec = None
        self.files = self.compiler_raw = self.baseline_raw = None
        self.fingerprint = None


def check_request(a, keep=False):
    """Pure reads: policy, label, input/compiler/baseline bytes and hashes, paths, root layout. Writes nothing."""
    q = Request()

    def rej(code, errs):
        q.code, q.errors = code, errs
        return q

    if path_kind(a.root) not in ("missing", "dir"):
        return rej(2, [f"G-ARGS the root path exists and is not a plain directory"])
    try:
        q.ctx = load_policy(a.policy)
    except PolicyError as x:
        return rej(4, ["G-POLICY " + m for m in x.args[0]])
    allow = q.ctx.allow
    if a.diagnostic:
        if a.label not in allow and a.label not in q.ctx.diagnostic_only:
            return rej(3, [f"G-ID {a.label} is not a known configuration id"])
    else:
        if a.label in q.ctx.diagnostic_only:
            return rej(3, [f"G-ID {a.label} is diagnostic only; release promotion refused"])
        if a.label not in allow:
            return rej(3, [f"G-ID {a.label} is not an approved release candidate id"])
        q.spec = allow[a.label]
    if not os.path.isdir(a.inputs) or is_link(a.inputs):
        return rej(4, ["G-INPUT the input folder is missing or not a plain directory"])
    files = {}
    try:
        for p in list_files(a.inputs):
            files[p] = read_bytes(os.path.join(a.inputs, p))
    except OSError as x:
        return rej(4, [f"G-INPUT an input file cannot be read ({type(x).__name__})"])
    try:
        compiler_raw = read_bytes(a.compiler)
    except OSError as x:
        return rej(4, [f"G-INPUT compiler missing or unreadable ({type(x).__name__})"])
    baseline_raw = b""
    e = []
    if q.spec is not None:
        spec = q.spec
        got = {p: sha_bytes(b) for p, b in files.items()}
        if set(got) != set(spec["input_files"]):
            e.append(f"G-INPUT file set: extra {sorted(set(got) - set(spec['input_files']))}, missing "
                     f"{sorted(set(spec['input_files']) - set(got))}")
        e += [f"G-INPUT sha256 {p}" for p in sorted(set(got) & set(spec["input_files"])) if got[p] != spec["input_files"][p]]
        if sha_bytes(compiler_raw) != spec["compiler_sha256"]:
            e.append("G-INPUT compiler sha256 differs from the policy")
        bpath = os.path.join(a.baselines, spec["baseline"]["path"])
        try:
            baseline_raw = read_bytes(bpath) if os.path.isfile(bpath) and not is_link(bpath) else None
        except OSError:
            baseline_raw = None
        if baseline_raw is None or sha_bytes(baseline_raw) != spec["baseline"]["sha256"]:
            e.append("G-INPUT baseline missing or sha256 differs from the policy")
    if e:
        return rej(4, e)
    lp = layout_problems(a.root, a.label)  # FIX07-01: the same path rule as verify and recover
    if lp:
        return rej(2, ["G-LAYOUT " + x for x in lp])
    hold = label_hold_errors(a.root, a.label, q.ctx)  # FIX10-01: a label collision set is held
    if hold:
        return rej(2, hold)
    q.fingerprint = (q.ctx.sha, tuple(sorted((p, sha_bytes(b)) for p, b in files.items())), sha_bytes(compiler_raw),
                     sha_bytes(baseline_raw))
    if keep:
        q.files, q.compiler_raw, q.baseline_raw = files, compiler_raw, baseline_raw
    return q


def print_build_result(a, r):
    """FIX07-03: the one result line of a build, from measured state (see RELEASE_STATE_CONTRACT.md)."""
    extra = f"; {r['extra']}" if r.get("extra") else ""
    print(f"BUILD RESULT {a.label}: {r['outcome']}; exit {r['code']}; {r['change']}; own-label recovery "
          f"{r.get('recovery', 'NONE')}; {r.get('policy', 'policy not loaded')}{extra}")


def cmd_build(a):
    if not label_ok(a.label):
        print(f"GATE: label {a.label!r} is not a valid label (letters, digits, . _ -); nothing written")
        print_build_result(a, {"outcome": "REJECTED (stage A)", "code": 3,
                               "change": "release state not touched: nothing written"})
        return 3
    run = uuid.uuid4().hex[:12]
    timeout = getattr(a, "lock_timeout", DEFAULT_LOCK_TIMEOUT)
    req = check_request(a)  # stage A: no lock, nothing written
    if req.code:
        return reject_request(a, run, timeout, req.code, req.errors, req.ctx)
    res = {}
    try:
        with RootLock(a.root, "build", a.label, timeout, run):
            code = _build_locked(a, run, req, res)
    except Fault as x:
        if res:  # the locked part finished; the fault came when the lock was released
            # FIX08-01: an unconfirmed state (exit 10, or CURRENT not measurable) stays 10
            code = 10 if res["code"] == 10 or res["cur_changed"] is None else 9 if res["cur_changed"] else 6
            print(f"GATE {a.label}: FAILED at a lock edge after the build finished ({x})")
            if res["code"] == 0:
                res["outcome"] += "_WITH_ERROR"
            res["code"] = code
            res["extra"] = (res.get("extra", "") + "; " if res.get("extra") else "") + f"error after: lock release ({x})"
            print_build_result(a, res)
            return code
        print(f"GATE {a.label}: FAILED at a lock edge ({x}); nothing done under the lock")
        print_build_result(a, {"outcome": "NOT_PUBLISHED", "code": 6, "change": "release state not touched",
                               "policy": policy_word(req.ctx)})
        return 6
    except LockBusy as x:
        print(f"GATE {a.label}: LOCK_TIMEOUT {x}; nothing changed")
        print_build_result(a, {"outcome": "NOT_PUBLISHED", "code": 8, "change": "release state not touched (root lock "
                               "not acquired)", "policy": policy_word(req.ctx)})
        return 8
    except LayoutError as x:  # a layout folder became unusable while the lock was held (outside stage C)
        print_reject(a, 2, ["G-LAYOUT " + m for m in x.args[0]], "the managed root layout changed under the lock; "
                     "release state not touched")
        print_build_result(a, {"outcome": "REJECTED (stage B)", "code": 2, "change": "release state not touched",
                               "policy": policy_word(req.ctx)})
        return 2
    print_build_result(a, res)
    return code


def write_report(a, run, log, code, errors, cells=None, src=None):
    """Rejection report under ROOT/diagnostics/<label>/<run>/ (lock held). Not release state. FIX07-01: written only
    when the managed layout passes the path rule; folders are created one level at a time, never through a link.
    Returns the report folder relative to ROOT, or None when nothing was written. FIX09-02: a report that cannot be
    written (OSError: a folder that does not accept new entries, a full disk) does not change the rejection: the
    rejection keeps its exit code and the result says "report not written (<error>)" or, when only part was written,
    "report diagnostics/<label>/<run> incomplete (<error>)". 3.2 ended such a build with a traceback (exit 1)."""
    if layout_problems(a.root, a.label) or label_hold_errors(a.root, a.label):  # FIX10-01: never into a held set
        return None
    try:
        diag = ensure_dir(a.root, "diagnostics", a.label, run)
    except LayoutError:
        return None
    except OSError as x:
        return f"not written (the report folder cannot be created: {type(x).__name__})"
    try:
        with open(os.path.join(diag, "errors.log"), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(log + [f"REJECTED exit {code} errors {len(errors)}"] + errors) + "\n")
        if cells is not None and src is not None and not validate_cells(src, cells):
            blob, _ = render_matrix_only(src, cells)
            write_bytes(os.path.join(diag, "matrix_DIAGNOSTIC_NOT_CANDIDATE.csv"), blob)
    except OSError as x:
        return f"diagnostics/{a.label}/{run} incomplete (the report cannot be written: {type(x).__name__})"
    return f"diagnostics/{a.label}/{run}"


def print_reject(a, code, errors, note="releases/ untouched"):
    print(f"GATE {a.label}: REJECTED exit {code} ({len(errors)} errors); {note}")
    for x in errors[:20]:
        print("  " + x)
    return code


def reject_request(a, run, timeout, code, errors, ctx=None):
    """Stage A rejection: the request is refused before anything under ROOT is touched. The report is written only
    while holding the lock and only when the managed layout passes the path rule (FIX07-01); if the lock is busy or
    the layout is not supported the refusal is printed and nothing is written."""
    log = [f"label {a.label} mode {'diagnostic' if a.diagnostic else 'release'}", "stage A (request checks, no lock)"]
    pol = policy_word(ctx) if ctx is not None else "policy not loaded"
    r = {"outcome": "REJECTED (stage A)", "code": code, "policy": pol,
         "change": "release state not touched: nothing written"}
    if (code == 2 and errors and errors[0].startswith(("G-ARGS", "G-LAYOUT", "G-COLLISION"))) or \
            (code == 4 and errors and errors[0].startswith("G-POLICY")):
        # FIX08-03: an unusable policy (like an argument or layout error) writes nothing under ROOT: no lock file, no
        # folder, no report (DPLUS-07 policy-argument contract; DIAGNOSTIC_REPORT_CONTRACT.md)
        print_reject(a, code, errors, "nothing written; nothing read or cleaned under ROOT")
        r["extra"] = "report not written (nothing is written under ROOT for this refusal)"
        print_build_result(a, r)
        return code
    lp_root = layout_problems(a.root)
    if lp_root:
        print_reject(a, code, errors + ["report not written: " + x for x in lp_root],
                     "nothing written under ROOT (the managed root layout is not supported)")
        print_build_result(a, r)
        return code
    hold = label_hold_errors(a.root, a.label, ctx)  # FIX10-01
    if hold:
        # The requested spelling participates even when it is not a policy key.
        code = r["code"] = 2
        print_reject(a, code, errors + ["report not written: " + x for x in hold],
                     "nothing written under ROOT (label collision set held)")
        print_build_result(a, r)
        return code
    lp = layout_problems(a.root, a.label)
    if lp:
        print_reject(a, code, errors + ["report not written: " + x for x in lp],
                     "nothing written under ROOT (the managed root layout is not supported)")
        print_build_result(a, r)
        return code
    st = {}
    try:
        with RootLock(a.root, "build", a.label, timeout, run):
            # Another writer can introduce an alias while this refusal waits for the lock.
            hold = label_hold_errors(a.root, a.label, ctx)
            if hold:
                code = r["code"] = 2
                errors = hold + errors
                r["extra"] = "report not written (label collision set held)"
            else:
                st["before"] = label_state(a.root, a.label)
                st["report"] = write_report(a, run, log, code, errors)
                st["after"] = label_state(a.root, a.label)
    except LockBusy:
        print_reject(a, code, errors, "releases/ untouched; report not written (root lock busy)")
        print_build_result(a, r)
        return code
    except Fault as x:
        print_reject(a, code, errors + [f"lock edge fault ({x}); report "
                                        f"{st.get('report') or 'not written'}"])
        if "after" in st:
            r["change"] = state_change(st["before"], st["after"])[1]
        print_build_result(a, r)
        return code
    print_reject(a, code, errors)
    if not hold:
        r["change"] = state_change(st["before"], st["after"])[1]
        r["extra"] = f"report {st['report'] or 'not written'}"
    print_build_result(a, r)
    return code


def ensure_layout(root):
    """Root layout folders (.staging, .failed, .quarantine, releases), created empty when missing while the lock is
    held, one level at a time and never through a link (FIX07-01). Like the lock file, they are root management, not
    release state."""
    for d in CREATED_LAYOUT_DIRS:
        ensure_dir(root, d)


def _build_locked(a, run, req0, res):
    log = [f"label {a.label} mode {'diagnostic' if a.diagnostic else 'release'}"]
    pol = [policy_word(req0.ctx)]
    lp = layout_problems(a.root, a.label)
    if lp:  # FIX07-01: the layout changed while this build waited for the lock
        print_reject(a, 2, ["G-LAYOUT " + x for x in lp], "nothing written; nothing read or cleaned under ROOT")
        res.update(outcome="REJECTED (stage B)", code=2, cur_changed=False, policy=pol[0],
                   change="release state not touched: nothing written")
        return 2
    hold = label_hold_errors(a.root, a.label, req0.ctx)  # FIX10-01: a collision set appeared while this build waited
    if hold:
        print_reject(a, 2, hold, "nothing written; nothing read or cleaned under ROOT")
        res.update(outcome="REJECTED (stage B)", code=2, cur_changed=False, policy=pol[0],
                   change="release state not touched: nothing written")
        return 2
    ensure_layout(a.root)
    before = label_state(a.root, a.label)
    rlog, rprob = [], []
    mid = [None]  # label state measured right after the own-label recovery (None: recovery not reached)

    def finish(code, outcome, version=None, extra=""):
        after = label_state(a.root, a.label)
        cur_changed, text = state_change(before, after)
        recovery = (f"APPLIED ({len(rlog)} actions, {len(rprob)} problems reported)" if rlog
                    else f"NO_ACTION ({len(rprob)} problems reported)" if rprob else "NONE")
        res.update(code=code, outcome=outcome, cur_changed=cur_changed, change=text, policy=pol[0], extra=extra,
                   recovery=recovery)
        return code

    def split(after):
        """(CURRENT changed by the own-label recovery, CURRENT or journal changed by this build's own publication
        steps), both measured: before -> mid is the recovery, mid -> after the publication."""
        m = mid[0] or before
        cur, jr = (lambda s: absent_same(s.get("current"))), (lambda s: absent_same(s.get("journal")))
        return (cur(before) != cur(m), (cur(m), jr(m)) != (cur(after), jr(after)), cur(m) != cur(after))

    def reject(code, errors, cells=None, src=None):
        where = write_report(a, run, log, code, errors, cells, src)
        print_reject(a, code, errors)
        return finish(code, "REJECTED (stage B)", extra=f"report {where or 'not written'}")

    def final_check(after):
        """FIX08-01: the CURRENT measured after a stage C failure, checked again under this build's policy (L1-L3).
        (word, errors): APPROVED <version>, NOT_APPROVED, NOT_CHECKED (a read failure stopped the check), NO_CURRENT,
        or UNKNOWN (CURRENT itself cannot be read or examined)."""
        if current_unknown(after):
            return "UNKNOWN", []
        if after.get("current") in ("MISSING", "NO_LABEL_FOLDER"):
            return "NO_CURRENT", []
        ptr, perr = check_pointer(a.root, a.label, ctx)
        if not perr:
            return f"APPROVED {ptr['version']}", []
        return ("NOT_CHECKED", io_errors(perr)) if io_errors(perr) else ("NOT_APPROVED", perr)

    def failed(x, version, unchanged=None):
        """Exit and outcome of a stage C failure, from the measured state and the final CURRENT check (FIX08-01).
        9: CURRENT changed by this build or its recovery and is confirmed by the final check (APPROVED); 10: the state
        is not confirmed (CURRENT unreadable, or the changed CURRENT unchecked or failing its check; FIX09-02: this
        holds for a CURRENT changed by the own-label recovery or to another version as well); otherwise CURRENT was
        not changed: `unchanged` (code, outcome) when given (a version conflict), else 6. Nothing is rolled back."""
        after = label_state(a.root, a.label)
        word, ferr = final_check(after)
        by_recovery, _, cur_by_build = split(after)

        def judged(ok_outcome, stem):
            # FIX09-02: a measured CURRENT change is reported as confirmed (exit 9) only after the final check passed
            return ((9, ok_outcome) if word.startswith("APPROVED ") else (10, stem + "_UNVERIFIED")
                    if word == "NOT_CHECKED" else (10, stem + "_VALIDATION_FAILED"))
        if current_unknown(after):  # CURRENT cannot be read: whether this build published is not known
            code, outcome = 10, "PUBLICATION_UNKNOWN"
        elif cur_by_build:  # this build wrote CURRENT, then failed: a committed CURRENT is reported, never rolled back
            if version and after.get("current_version") == version:
                code, outcome = judged("PUBLISHED_WITH_ERROR", "PUBLISHED")
            else:
                code, outcome = judged("CURRENT_CHANGED_WITH_ERROR", "CURRENT_CHANGED")
        elif by_recovery:  # the own-label recovery changed CURRENT, then the build failed
            code, outcome = judged("NOT_PUBLISHED_AFTER_RECOVERY", "NOT_PUBLISHED_RECOVERY")
        elif unchanged is not None:
            code, outcome = unchanged
        elif version and after.get("current_version") == version:
            code, outcome = 6, "ALREADY_CURRENT_WITH_ERROR"
        else:
            code, outcome = 6, "NOT_PUBLISHED"
        extra = f"error: {type(x).__name__}: {x}; final CURRENT check {word}" + (f" ({'; '.join(ferr[:2])})" if ferr else "")
        if code == 10 or word in ("NOT_CHECKED", "UNKNOWN") or (code == 9 and not word.startswith("APPROVED ")):
            print(f"GATE {a.label}: {outcome}: the release state after this build is not confirmed as an approved "
                  f"release (final CURRENT check {word}); {REVERIFY}")
            extra += "; " + REVERIFY
        return finish(code, outcome, version, extra)

    # ---- stage B: the same request checks under the lock, on bytes read once and kept
    req = check_request(a, keep=True)
    if req.ctx is not None:
        pol[0] = policy_word(req.ctx)
    if req.code:
        return reject(req.code, ["G-INPUT the request passed stage A but fails the same checks under the lock: the policy, "
                                 "inputs, compiler or baseline changed while this build waited; nothing changed"] + req.errors)
    if req.fingerprint != req0.fingerprint:
        return reject(4, ["G-INPUT the policy, inputs, compiler or baseline changed while this build waited for the "
                          "root lock; nothing changed"])
    ctx, spec, files = req.ctx, req.spec, req.files
    try:
        def js(rel):
            if rel not in files:
                raise ValueError(f"{rel} is missing")
            return input_json_bytes(files[rel])
        src = js("r6/dlaw_dplus_source.json")
        src["vector_fallback_exceptions"] = js("r6/vector_fallback_exceptions.json")["exceptions"]
        rc = js("r6/ranking_constraints.json")
        design = {n: js(n) for n in DESIGN_FILES if n in files}
    except (ValueError, KeyError, TypeError) as x:
        return reject(2, [f"G-JSON input file refused ({x})"])
    dc = load_module_bytes(req.compiler_raw, a.compiler)
    ge = gate_input_checks(src, rc, spec, design)
    se = dc.structure(src, rc)
    if se or ge:
        return reject(2, se + ge)
    try:
        fault("compile")
        cells, ce, _ = dc.compile_matrix(src)
    except Fault as x:
        return reject(1, [f"G-COMPILE {x}"])
    sem, info = dc.semantic(src, rc, cells)
    con, clines = dc.consumer(src, cells)
    exp_tiers = {k: spec["expected"][k] for k in ("cells", "core", "explicit", "tag", "vector", "none")} if spec else {}
    cnt_e = dc.composition(cells, {"expected_counts": exp_tiers}) if spec else []
    errors = ce + sem + con + cnt_e + validate_cells(src, cells)
    diff_rows = []
    if spec:
        base = read_baseline_bytes(req.baseline_raw)
        diff_rows, de = diff_vs_baseline(src, cells, base, spec["approved_changes_vs_baseline"])
        errors += de
    files_out, cnt = render(src, rc, cells, dc, diff_rows, info, None)
    if spec:
        for k, v in spec["expected"].items():
            if cnt.get(k) != v:
                errors.append(f"G-COUNT {k}: {cnt.get(k)} expected {v}")
    vlog = log + ["STRUCTURE 0 errors", f"COMPILE/SEMANTIC/CONSUMER/COUNT/OUTPUT errors {len(errors)}"] + \
        ["  " + x for x in errors] + [f"COUNTS {json.dumps(cnt, sort_keys=True)}"] + \
        ["RC " + x[3:] for x in info if x.startswith("RC ")] + [x for x in info if x.startswith("INFO-COVER")] + \
        ["CONSUMER"] + ["  " + x for x in clines]
    if spec:
        files_out["counts.json"] = jbytes(cnt)
        files_out["validation.log"] = ("\n".join(vlog) + "\n").encode("utf-8")
        bound = spec["approved_outputs"]["files"]
        for n in DATA_OUTPUTS:
            if sha_bytes(files_out[n]) != bound[n]["sha256"] or len(files_out[n]) != bound[n]["bytes"]:
                errors.append(f"G-APPROVED-OUTPUT {n}: the compiled output differs from the approved output bound in "
                              f"the policy")
    if errors:
        return reject(1, errors, cells, src)
    if a.diagnostic:
        # FIX10-04 (D09-O01): a report that cannot be written is a write failure of this diagnostic build (exit 6;
        # a diagnostic build never changes CURRENT), reported with how far it got; 3.3 ended in a traceback (exit 1)
        diag = None
        try:
            diag = ensure_dir(a.root, "diagnostics", a.label, run)
            for n, b in files_out.items():
                write_bytes(os.path.join(diag, n), b)
            write_bytes(os.path.join(diag, "DIAGNOSTIC_ONLY.json"), jbytes({"label": a.label, "status": "DIAGNOSTIC_ONLY_NOT_RELEASABLE",
                                                                            "counts": cnt}))
        except OSError as x:
            where = (f"diagnostics/{a.label}/{run} incomplete" if diag is not None
                     else "not written (the report folder cannot be created)")
            print(f"GATE {a.label}: DIAGNOSTIC_NOT_WRITTEN: the diagnostic report cannot be written "
                  f"({type(x).__name__}); report {where}; never promoted; CURRENT not touched")
            return finish(6, "DIAGNOSTIC_NOT_WRITTEN", extra=f"report {where} ({type(x).__name__})")
        print(f"GATE {a.label}: DIAGNOSTIC written to diagnostics/{a.label}/{run} (never promoted)")
        return finish(0, "DIAGNOSTIC_WRITTEN", extra=f"report diagnostics/{a.label}/{run}")
    files_out["INPUT_MANIFEST.json"] = expected_receipt(a.label, spec, ctx.sha)
    if sorted(files_out) != sorted(OUTPUTS):
        return reject(1, [f"G-OUTPUTS produced {sorted(files_out)} != required {sorted(OUTPUTS)}"])
    # ---- stage C (FIX07-03/04): the label's control state must be readable; staging and its L1-L3 check come before
    # any repair; then the recovery of this label under the same policy; then the version-conflict check, promotion,
    # journal, CURRENT. The result is computed from the state measured before, after the recovery, and after.
    ld = label_dir(a.root, a.label)
    ioe = []
    if path_kind(ld) == "dir":
        try:
            os.listdir(ld)
        except OSError as x:
            ioe.append(f"L-IO label folder cannot be listed ({type(x).__name__})")
        if not ioe:
            _, pe0, ie0, _ = evaluate_pointer(a.root, a.label, ctx)
            recs0, je0 = read_journal(ld, a.label)
            ioe = io_errors(pe0 + ie0 + je0)
            if not ioe and (pe0 or ie0) and not je0 and recs0:  # FIX08-02: the target the recovery would restore
                ioe = io_errors(journal_target_errors(a.root, a.label, recs0, ctx))
    if ioe:
        print(f"GATE {a.label}: NOT_PUBLISHED the release state of {a.label} cannot be read ({'; '.join(ioe[:3])}); a "
              f"read failure is not damage: nothing changed (state preserved; restore read access and build again)")
        return finish(6, "NOT_PUBLISHED", extra="error: read failure of the label's release state")
    stg = os.path.join(a.root, ".staging", f"{a.label}.{run}")
    version = msha = None
    own_staging = False
    try:
        move_abandoned_staging(a.root, rlog, a.label)  # root management of dead runs of this label, not release state
        os.mkdir(stg)
        own_staging = True
        for n in OUTPUTS:
            write_bytes(os.path.join(stg, n), files_out[n], inject=True)
            if n == OUTPUTS[0]:
                fault("staging")  # test hook: staging folder partly written (1 of 8 outputs)
        manifest = {"label": a.label, "status": STATUS, "config_approval": spec["approval_ref"],
                    "note": MANIFEST_NOTE, "version_rule": VERSION_RULE,
                    "release_contract": RELEASE_CONTRACT["id"],
                    "policy_sha256": ctx.sha, "counts": cnt,
                    "files": [{"path": n, "sha256": sha_bytes(files_out[n]), "bytes": len(files_out[n])} for n in OUTPUTS]}
        mraw = jbytes(manifest)
        if os.environ.get("D_GATE_TEST_MODE") == "1" and os.environ.get("D_GATE_TEST_FAULT") == "manifest":
            write_bytes(os.path.join(stg, "MANIFEST.json"), mraw[: len(mraw) // 3])
            fault("manifest")
        write_bytes(os.path.join(stg, "MANIFEST.json"), mraw)
        if os.environ.get("D_GATE_TEST_MODE") == "1" and os.environ.get("D_GATE_TEST_FAULT") == "validate":
            p = os.path.join(stg, "dlaw_dplus_matrix_long.csv")
            b = bytearray(read_bytes(p))
            b[-3] = ord("9") if b[-3] != ord("9") else ord("8")
            with open(p, "wb") as f:
                f.write(bytes(b))
        msha = sha_bytes(mraw)
        write_bytes(os.path.join(stg, "COMPLETE"), (msha + "\n").encode("ascii"))
        fsync_dir(stg)
        ve = release_errors(stg, a.label, a.root, msha, ctx, check_name=False)
        if not ve:
            _, reread, dup = parse_long(read_bytes(os.path.join(stg, "dlaw_dplus_matrix_long.csv")))
            if dup or {k: (round(v[0], 2), v[1], v[2]) for k, v in reread.items()} != cells:
                ve.append("V-ROUNDTRIP long CSV does not re-read to the compiled cells")
        if ve:
            raise Fault("staging validation failed: " + "; ".join(ve))
        version = msha[:16]
        target = os.path.join(ld, version)
        # recovery of this label under the same policy (validated staging exists; nothing promoted yet). As before
        # (DPLUS-04..06, test F-conflict), a damaged non-current folder holding the new version's name is quarantined
        # here and the build then promotes; a folder that still conflicts afterwards is refused below (5, or 9 when
        # the recovery changed CURRENT).
        if path_kind(ld) == "dir":
            recover_label(a.root, a.label, rlog, rprob, ctx)
        mid[0] = label_state(a.root, a.label)
        for x in rlog + rprob:
            print(x)
        ensure_dir(a.root, "releases", a.label)
        fault("pre_promote")
        if path_kind(target) != "missing":
            te = release_errors(target, a.label, a.root, msha, ctx)
            if te:
                move_failed_staging(stg, os.path.join(a.root, ".failed", f"{a.label}.{run}.conflict"), None)
                if only_io(te):  # FIX09-02/03: a folder that cannot be read is not shown to differ from this build
                    print(f"GATE {a.label}: NOT_PUBLISHED existing version {version} cannot be read "
                          f"({'; '.join(te[:3])}); a read failure is not damage: kept, nothing promoted")
                    why, unchanged = "read failure of the existing version folder", (6, "NOT_PUBLISHED")
                else:
                    print(f"GATE {a.label}: CONFLICT existing version {version} is not this valid build "
                          f"({'; '.join(te[:3])}); kept, nothing promoted")
                    why, unchanged = "version conflict", (5, "NOT_PUBLISHED")
                # FIX09-02: measured and judged like any other stage C failure (3.2 reported exit 9 for a CURRENT
                # restored by the recovery without the final check, and compared CURRENT bytes only)
                return failed(Fault(why), version, unchanged)
            shutil.rmtree(stg)
            state = "ALREADY_PRESENT"
        else:
            os.rename(stg, target)
            fsync_dir(ld)
            state = "PROMOTED"
        own_staging = False
        fault("mid_promote")
        te = release_errors(target, a.label, a.root, msha, ctx)
        if te:
            raise Fault("promoted folder failed the contract or the policy: " + "; ".join(te[:3]))
        ptr, perr = check_pointer(a.root, a.label)
        recs, jerr = read_journal(ld, a.label)
        if io_errors(perr + jerr):  # FIX07-04: never replace what cannot be read
            raise Fault("CURRENT or the journal cannot be read: " + "; ".join(io_errors(perr + jerr)))
        if jerr and jerr != ["J-MISSING no journal"]:
            q = os.path.join(a.root, ".quarantine", f"{a.label}.{JOURNAL}.{run}")
            os.rename(os.path.join(ld, JOURNAL), q)
            print(f"RECOVER journal of {a.label} unusable ({'; '.join(jerr)}); moved to .quarantine/, a new journal starts")
            recs = None
        if not recs:
            recs = []
            prev_version = ptr["version"] if ptr and ptr["version"] != version else None
        else:
            prev_version = recs[-1]["version"]
        if not recs or (recs[-1]["version"], recs[-1]["manifest_sha256"]) != (version, msha):
            recs = journal_write(ld, a.label, recs, version, msha, prev_version, run)
            state += "+JOURNAL"
        fault("journal")
        if perr or ptr["version"] != version:
            set_current(ld, a.label, version, msha, run)
            state += "+CURRENT_UPDATED"
            ptr2, perr2 = check_pointer(a.root, a.label, ctx)
            if perr2:
                raise Fault("CURRENT written but did not validate: " + "; ".join(perr2))
        fault("post_pointer")
    except Exception as x:  # noqa: BLE001 - every failure is reported with the measured state
        if not isinstance(x, Fault):
            traceback.print_exc()  # FIX-06-05: an unexpected error is shown in full, never reduced to a contract message
        if own_staging:
            q = os.path.join(a.root, ".failed", f"{a.label}.{run}")
            try:
                move_failed_staging(stg, q, f"{type(x).__name__}: {x}\nnever promoted\n")
            except Fault as cleanup:
                x = Fault(f"{x}; {cleanup}")
        print(f"GATE {a.label}: FAILED during write/promotion ({type(x).__name__}: {x}); see BUILD RESULT for the "
              f"measured CURRENT, journal and version folders")
        return failed(x, version)
    print(f"GATE {a.label}: {state} version {version} (manifest {msha}); approval APPROVED under the given policy")
    for x in log[1:]:
        print("  " + x)
    after = label_state(a.root, a.label)
    if after.get("current_version") != version:  # cannot happen after the checks above; reported, never hidden
        return failed(Fault("CURRENT does not name the new version after promotion"), version)
    by_recovery, published, _ = split(after)
    # PUBLISHED: this build's own steps changed CURRENT or the journal. RECOVERED_EXISTING: only the own-label
    # recovery changed CURRENT (it now names the requested, already journalled version). ALREADY_CURRENT: neither.
    outcome = "PUBLISHED" if published else "RECOVERED_EXISTING" if by_recovery else "ALREADY_CURRENT"
    return finish(0, outcome, version)


def render_matrix_only(src, cells):
    b = io.StringIO()
    w = csv.writer(b, lineterminator="\n")
    w.writerow(LONG_HEAD)
    for i in sorted(src["ideologies"], key=lambda x: x["ordinal"]):
        for l in src["laws"]:
            s, t, v = cells[(i["id"], l["id"])]
            w.writerow([i["id"], l["id"], f"{s:.2f}", t, int(v)])
    return b.getvalue().encode("utf-8"), None


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build")
    for k in ("policy", "inputs", "compiler", "baselines", "root", "label"):
        b.add_argument("--" + k, required=True)
    b.add_argument("--diagnostic", action="store_true")
    v = sp.add_parser("verify")
    v.add_argument("--root", required=True)
    v.add_argument("--label", required=True)
    v.add_argument("--policy")
    r = sp.add_parser("recover")
    r.add_argument("--root", required=True)
    r.add_argument("--policy")
    for p in (b, v, r):
        p.add_argument("--lock-timeout", type=float, default=DEFAULT_LOCK_TIMEOUT,
                       help=f"seconds to wait for ROOT/{LOCK_FILE} (default {DEFAULT_LOCK_TIMEOUT:g}); then exit 8")
    sp.add_parser("contract")
    a = ap.parse_args()
    return {"build": cmd_build, "verify": cmd_verify, "recover": cmd_recover, "contract": cmd_contract}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
