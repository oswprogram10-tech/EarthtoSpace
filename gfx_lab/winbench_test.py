import hashlib
import pytest
from .winbench import verify, hardware


def test_package_digest(tmp_path):
    (tmp_path / "gfx_assets").mkdir()
    cat = tmp_path / "gfx_assets/catalog.json"
    cat.write_bytes(b"{}")
    for key in ("assets_part01", "viewer"):
        (tmp_path / f"{key}_SHA256SUMS.txt").write_text(
            hashlib.sha256(b"{}").hexdigest() + "  gfx_assets/catalog.json\n"
        )
    assert verify(tmp_path) == 2
    cat.write_bytes(b"bad")
    with pytest.raises(ValueError):
        verify(tmp_path)


def test_hardware_label():
    assert hardware("Windows", "NVIDIA GeForce RTX")
    assert hardware("Windows", "Intel(R) UHD Graphics")
    for name in (
        "Microsoft Basic Render Driver",
        "llvmpipe",
        "Intel software",
        "SwiftShader",
        "GDI Generic",
        "unknown",
    ):
        assert not hardware("Windows", name)
    assert not hardware("Linux", "AMD Radeon")
