from __future__ import annotations

import hashlib
import importlib
import struct
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    scripts = Path(__file__).resolve().parents[1] / "integrations/cad/examples"
    monkeypatch.syspath_prepend(str(scripts))
    return importlib.import_module("blender_bearing_reference")


def sample(bore: float = 4, scale: float = 1, shift: float = 0) -> bytes:
    """Two facets spanning the measured extrema. No external CAD runtime required."""
    data = struct.pack("<80xI", 2)
    for sign in (-1, 1):
        x = sign * scale
        data += struct.pack(
            "<12x9fH", 11 * x, 0, shift, 0, 11 * x, shift, bore * x, 0, shift + 3.5 * x, 0
        )
    return data


@pytest.mark.parametrize(
    "data",
    [
        b"",
        sample()[:-1],
        sample(scale=0.001),
        sample(shift=1),
        sample(bore=5),
        sample(float("nan")),
    ],
)
def test_reject_bad_reference_mesh(adapter: ModuleType, data: bytes) -> None:
    with pytest.raises(adapter.IntegrationError):
        adapter.verify_stl(data)


def test_conversion_keeps_provenance_and_protects_files(
    adapter: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    product = {
        "id": "ea028-high-performance-bearings",
        "variants": [{"part_number": "EA028", "variant_id": "48795653767516", "region": "eu"}],
    }
    asset = {"sha256": "0" * 64, "rights_status": "unknown"}
    monkeypatch.setattr(adapter, "load_reference", lambda root: (product, asset, root / "step"))
    mesh = sample()
    monkeypatch.setattr(adapter, "tessellate", lambda step: mesh)
    target = tmp_path / "reference.stl"
    with pytest.raises(adapter.IntegrationError, match="STEP has changed"):
        adapter.convert(tmp_path, target)
    assert not target.exists()
    asset["sha256"] = adapter.STEP_SHA256
    receipt = adapter.convert(tmp_path, target)
    assert receipt["variant_id"] == "48795653767516"
    assert receipt["source_asset"]["rights_status"] == "unknown"
    assert receipt["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert receipt["triangles"] == 2
    assert receipt["units"] == "mm"
    with pytest.raises(adapter.IntegrationError, match="new .stl"):
        adapter.convert(tmp_path, target)
