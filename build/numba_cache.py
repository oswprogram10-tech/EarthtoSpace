"""Numba JIT cache directory configuration and kernel warmup utilities for packaged Windows builds."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def resolve_app_root() -> Path:
    """Resolve base directory for source runs and frozen Nuitka/PyInstaller executables."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


class MissingResourceError(FileNotFoundError):
    """A bundled data file required at startup was not found in any application root."""


def resource_search_roots() -> list[Path]:
    """Application roots searched for bundled data, independent of the working directory.

    Order: resolve_app_root() (source tree, PyInstaller _MEIPASS / _internal, Nuitka exe dir),
    then the frozen executable's own directory (installer layout that places data next to the exe).
    """
    roots = [resolve_app_root()]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir not in roots:
            roots.append(exe_dir)
    return roots


def resolve_resource(rel_path: str | Path) -> Path:
    """Return the absolute path of a bundled resource, or raise MissingResourceError listing every path tried.

    Absolute paths are returned unchanged if they exist. Relative paths are never resolved against the
    current working directory, so launching from a shortcut, another folder or a console behaves the same.
    """
    rel = Path(rel_path)
    if rel.is_absolute():
        if rel.exists():
            return rel
        raise MissingResourceError(f"Required resource not found: {rel}")
    tried = [root / rel for root in resource_search_roots()]
    for cand in tried:
        if cand.exists():
            return cand
    listing = "\n".join(f"  - {p}" for p in tried)
    raise MissingResourceError(f"Required resource '{rel.as_posix()}' not found. Searched:\n{listing}")


ENV_NUMBA_CACHE = "NUMBA_CACHE_DIR"
STABLE_MARKER = "STAGE_MANIFEST.json"  # sits next to the EXE of a stable-candidate package (and not in the legacy M2 package)
CACHE_APP_DIR = "EarthtoSpace"


class CacheDirError(RuntimeError):
    """An explicitly requested Numba cache folder cannot be used. Nothing is silently replaced by another location."""


def is_stable_package() -> bool:
    """True for a packaged stable-candidate build: its EXE folder holds STAGE_MANIFEST.json, or - acceptance R4 - any copy or
    spelling of it anywhere in the package (for example only under _internal, or in another case).

    This decides only where the Numba cache goes, never which manifest counts (that is build/installer_selftest.
    stage_manifest_choice, which refuses such a folder). A damaged stable layout therefore still gets the per-user cache folder
    and the packaged-program locator, so Numba never falls back to its own folder choice, which can be the working folder.
    The legacy M2 package has no STAGE_MANIFEST at all and keeps its old behaviour."""
    if not getattr(sys, "frozen", False):
        return False
    install = Path(sys.executable).resolve().parent
    if (install / STABLE_MARKER).is_file():
        return True
    try:
        return any(_manifest_like(q.name) for q in install.rglob("*"))
    except OSError:
        return False


def _manifest_like(name: str) -> bool:
    """build/installer_selftest._manifest_alias (kept equal by a test): the name, lower-cased with letters and digits only,
    contains "stagemanifest"."""
    return "stagemanifest" in "".join(ch for ch in name.lower() if ch.isalnum())


def runtime_cache_root(environ=None, home: Path | None = None) -> Path:
    """Game-specific, per-user, NON-roaming cache folder outside the install folder (a cache is rebuilt on demand).

    Windows ``%LOCALAPPDATA%\\EarthtoSpace\\cache``; elsewhere ``$XDG_CACHE_HOME`` or ``~/.cache`` + ``EarthtoSpace/cache``.
    Deliberately separate from the player's data folder (saves, settings, themes, mods): removing or filling it never
    touches those, and an uninstall never has to look at it."""
    env = os.environ if environ is None else environ
    h = home if home is not None else Path.home()
    if os.name == "nt" or env.get("LOCALAPPDATA"):
        base = env.get("LOCALAPPDATA") or str(h / "AppData" / "Local")
    else:
        base = env.get("XDG_CACHE_HOME") or str(h / ".cache")
    return Path(base) / CACHE_APP_DIR / "cache"


def folder_is_writable(path: Path) -> bool:
    """Create the folder if needed and prove a file can be written and removed there. Never raises."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_probe_{os.getpid()}"
        probe.write_bytes(b"x")
        probe.unlink()
        return True
    except OSError:
        return False


def _inside(child: Path, parent: Path) -> bool:
    try:
        return child.resolve().is_relative_to(parent.resolve())
    except OSError:
        return False


def choose_cache_dir(environ=None, frozen: bool | None = None, stable: bool | None = None) -> tuple[Path, str]:
    """Pick the Numba cache folder and say why: ``(path, kind)``.

    Order, first usable wins:
      1. ``NUMBA_CACHE_DIR`` already in the environment (explicit; a developer or checker override, e.g. a folder on D:).
         If it cannot be written the answer is ``CacheDirError``: an explicit choice is never silently replaced.
      2. a stable-candidate package: the per-user cache folder (``runtime_cache_root``/numba) outside the install folder,
         then, only if that is not writable, ``<user data>/cache/numba`` (the player's own data root), then a private
         folder in the system temp directory.
      3. the legacy packaged M2 build: ``%LOCALAPPDATA%\\SolarisGrandStrategyM1\\numba_cache`` as before.
      4. a source checkout: ``<repo>/.numba_cache`` as before."""
    env = os.environ if environ is None else environ
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    explicit = env.get(ENV_NUMBA_CACHE)
    if explicit:
        target = Path(explicit)
        if not folder_is_writable(target):
            raise CacheDirError(f"{ENV_NUMBA_CACHE} points to a folder that cannot be written; not replacing it with another location.")
        return target, "explicit-env"
    if is_frozen:
        if (is_stable_package() if stable is None else stable):
            from game import user_paths

            install = Path(sys.executable).resolve().parent
            candidates = [(runtime_cache_root(env) / "numba", "user-cache"),
                          (user_paths.user_data_root(env) / "cache" / "numba", "user-data-cache")]
            for cand, kind in candidates:
                if not _inside(cand, install) and folder_is_writable(cand):
                    return cand, kind
            import tempfile

            tmp = Path(tempfile.gettempdir()) / f"{CACHE_APP_DIR}-numba-cache"
            if not _inside(tmp, install) and folder_is_writable(tmp):
                return tmp, "temp-cache"
            raise CacheDirError("no writable Numba cache folder outside the install folder was found.")
        local_app = env.get("LOCALAPPDATA") or str(Path.home())
        legacy = Path(local_app) / "SolarisGrandStrategyM1" / "numba_cache"
        legacy.mkdir(parents=True, exist_ok=True)
        return legacy, "legacy-packaged"
    src = resolve_app_root() / ".numba_cache"
    src.mkdir(parents=True, exist_ok=True)
    return src, "source"


_LOCATOR_CLASS = None


def packaged_locator_class():
    """Numba cache locator for a frozen program (built on first use: it needs Numba's own base class, and importing Numba here at
    module level would defeat the early thread-budget and cache-folder settings).

    Why it exists. In Numba 0.68 the locator that honours NUMBA_CACHE_DIR (``UserProvidedCacheLocator``) refuses any function whose
    Python source file is missing, and a frozen program has none, so it steps aside; the next locator (``UserWideCacheLocator``)
    accepts a frozen program but chooses its own folder with ``appdirs``, which on an isolated or empty Windows profile ends up as
    a relative ``numba/Cache`` under the CURRENT WORKING DIRECTORY. That is how a packaged EXE wrote .nbc/.nbi files into whatever
    folder it was started from, while the chosen cache folder stayed empty.

    This locator always answers with the absolute folder chosen by ``choose_cache_dir`` (one sub-folder per Python module name,
    never a path of this machine), and its freshness stamp is the SHA-256 of the program file itself, so a new build never
    reuses an older build's compiled kernels and the same build always does."""
    global _LOCATOR_CLASS
    if _LOCATOR_CLASS is not None:
        return _LOCATOR_CLASS
    import functools
    import hashlib
    import re

    from numba.core.caching import _CacheLocator  # internal API: guarded by install_packaged_locator

    @functools.lru_cache(maxsize=None)
    def _file_digest(path: str, mtime_ns: int, size: int) -> bytes:  # the key makes a changed file hash again
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).digest()

    class PackagedCacheLocator(_CacheLocator):
        cache_root: str | None = None

        def __init__(self, py_func, py_file):
            self._py_file = py_file
            self._lineno = py_func.__code__.co_firstlineno
            module = re.sub(r"[^A-Za-z0-9_.-]", "_", str(getattr(py_func, "__module__", None) or "module"))
            self._cache_path = os.path.join(str(self.cache_root), module)

        def get_cache_path(self):
            return self._cache_path

        def get_source_stamp(self):
            path = sys.executable if getattr(sys, "frozen", False) else self._py_file
            st = os.stat(path)
            return _file_digest(path, st.st_mtime_ns, st.st_size)

        def get_disambiguator(self):
            return str(self._lineno)

        @classmethod
        def from_function(cls, py_func, py_file):
            if not cls.cache_root or not os.path.isabs(cls.cache_root):
                return None  # never a relative folder
            self = cls(py_func, py_file)
            try:
                self.ensure_cache_path()
            except OSError:
                return None  # Numba then raises instead of writing somewhere else
            return self

    _LOCATOR_CLASS = PackagedCacheLocator
    return _LOCATOR_CLASS


def install_packaged_locator(cache_dir: str | Path) -> None:
    """Make the packaged-program locator the ONLY one Numba may use, rooted at the absolute folder ``cache_dir``.

    Removing the other locators means there is no fallback: if this one cannot write, Numba stops with an error rather than
    writing a cache next to the program or into the working directory. Must run before the kernels are decorated. Raises
    ``CacheDirError`` if this Numba version does not offer the internal interface (the program then refuses to start)."""
    target = Path(cache_dir)
    if not target.is_absolute():
        raise CacheDirError("the Numba cache folder must be an absolute path.")
    try:
        from numba.core import caching

        cls = packaged_locator_class()
        cls.cache_root = str(target)
        impl = getattr(caching, "CacheImpl", None) or caching._CacheImpl  # the class lost its underscore in newer Numba
        impl._locator_classes[:] = [cls]
    except (ImportError, AttributeError, TypeError) as exc:
        raise CacheDirError(f"this Numba version does not offer the cache interface the packaged program needs ({type(exc).__name__}).") from exc


def configure_numba_cache(cache_dir: str | Path | None = None, packaged: bool | None = None) -> Path:
    """Set NUMBA_CACHE_DIR to a writable location BEFORE the Numba-compiled kernels are imported.

    Numba reads the variable once, when it is first imported; after that only ``numba.config.CACHE_DIR`` counts. This function
    therefore sets both, so calling it late still redirects kernels that are decorated afterwards. An explicit ``cache_dir`` wins,
    then ``NUMBA_CACHE_DIR`` from the environment, then the rules of ``choose_cache_dir``. A stable-candidate package (``packaged``
    defaults to ``is_stable_package()``) also gets the packaged-program locator, because the standard one cannot work without
    Python source files (see ``packaged_locator_class``)."""
    if cache_dir is not None:
        target = Path(cache_dir)
        target.mkdir(parents=True, exist_ok=True)
    else:
        target, _kind = choose_cache_dir()
    os.environ[ENV_NUMBA_CACHE] = str(target)
    if (is_stable_package() if packaged is None else packaged):
        install_packaged_locator(target.resolve() if not target.is_absolute() else target)
    numba_mod = sys.modules.get("numba")  # only when Numba is already loaded; importing it here would defeat the purpose
    cfg = getattr(numba_mod, "config", None)
    if cfg is not None and hasattr(cfg, "CACHE_DIR"):
        cfg.CACHE_DIR = str(target)
    return target


def warmup_numba_kernels(scenario_path: str | Path | None = None) -> Path:
    """Configure Numba cache and compile all M1 kernels by executing 5 warmup ticks."""
    cache_path = configure_numba_cache()
    from game.core.engine import SimulationCore

    scen = Path(scenario_path) if scenario_path is not None else resolve_app_root() / "data" / "m1_scenario.json"
    core = SimulationCore.load_scenario(scen, seed=42)
    for _ in range(5):
        core.step_week()
    return cache_path


FORECAST_PAIR_ENV = "ETS_M45_FORECAST_PAIR"


def apply_forecast_pair_thread_budget(environ=None, cpu_count: int | None = None) -> int | None:
    """ETS-M45-R9-FORECAST-PAIR (default OFF): when the relief forecast pair is requested (``ETS_M45_FORECAST_PAIR=1``)
    and ``NUMBA_NUM_THREADS`` is not set, size this process's Numba thread pool so that the pair's second process
    keeps a core of its own: cores - 1 (worker) - 1 (window and system), at least 1. Must run before Numba loads,
    which is why it lives here and not in ``game.economy.forecast_pair`` (importing ``game.economy`` loads Numba);
    the formula is ``forecast_pair.main_thread_budget`` and a test keeps the two equal. Returns the value set, or
    None when nothing was changed (pair not requested, or the thread count chosen by the user). OFF: no effect."""
    env = os.environ if environ is None else environ
    if env.get(FORECAST_PAIR_ENV, "") != "1" or env.get("NUMBA_NUM_THREADS"):
        return None
    worker = max(1, int(env.get("ETS_M45_FORECAST_PAIR_THREADS", "1") or 1))
    n = int(cpu_count if cpu_count is not None else (os.cpu_count() or 1))
    budget = max(1, n - worker - 1)
    env["NUMBA_NUM_THREADS"] = str(budget)
    return budget
