"""Exercise the printable shape and fit constraints without requiring Blender."""

import hashlib
import importlib.util
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1] / "integrations/cad/examples/blender_bearing_housing.py"
)
SPEC = importlib.util.spec_from_file_location("blender_bearing_housing", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
housing = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(housing)


def test_reference_must_match_conversion_receipt(tmp_path: Path) -> None:
    reference = tmp_path / "bearing.stl"
    reference.write_bytes(b"mesh")
    receipt = tmp_path / "receipt.json"
    expected = hashlib.sha256(reference.read_bytes()).hexdigest()
    record = {
        "product_id": "ea028-high-performance-bearings",
        "source_asset": {"id": "model-3f4ff15eee8cf265bc90"},
        "sha256": expected,
        "units": "mm",
        "axis": "Z",
    }
    receipt.write_text(json.dumps(record))
    assert housing.reference_digest(reference, receipt) == expected
    reference.write_bytes(b"other mesh")
    with pytest.raises(ValueError, match="receipt"):
        housing.reference_digest(reference, receipt)


def test_reject_incomplete_operator_output(tmp_path: Path) -> None:
    output = tmp_path / "housing.blend"
    for data, status in [(None, "FINISHED"), (b"", "FINISHED"), (b"partial", "CANCELLED")]:
        if data is not None:
            output.write_bytes(data)
        with pytest.raises(ValueError, match="failed to write"):
            housing.check_output({status}, output)


def test_connected_closed_quad_surface_with_consistent_winding() -> None:
    points, faces, bands = housing.geometry()
    assert len(set(points)) == len(points)
    assert len(faces) == len(bands)
    # Each edge occurs exactly twice, in opposite directions, including at the seam.
    edges = Counter(
        (a, b) for face in faces for a, b in zip(face, (*face[1:], face[0]), strict=True)
    )
    neighbours: dict[int, set[int]] = defaultdict(set)
    for (a, b), count in edges.items():
        assert count == edges[b, a] == 1
        neighbours[a].add(b)
    seen = {0}
    stack = [0]
    while stack:
        for i in neighbours[stack.pop()] - seen:
            stack.append(i)
            seen.add(i)
    assert seen == set(range(len(points)))
    # The only handle is the through aperture (Euler characteristic zero).
    assert len(points) - len(edges) // 2 + len(faces) == 0


def test_grip_preserves_seat_and_flat_base() -> None:
    points, _, _ = housing.geometry()
    housing.check_seat(points)
    assert housing.bounds(points)[2] == pytest.approx((0, 8.4))
    for i in range(housing.SEGMENTS):
        profile = [(r, z) for r, z, _ in housing.section(math.tau * i / housing.SEGMENTS)]
        assert profile[:4] == [(9, 0), (9, 1.2), (11.1, 1.2), (11.1, 8.05)]
        assert profile[-1][1] == 0
        assert all(r > 11.1 for r, _ in profile[4:])
    # Check clearance at the midpoint of a polygon edge, not just at the vertices.
    assert 2 * housing.SEAT * math.cos(math.pi / housing.SEGMENTS) > 22.19
    with pytest.raises(ValueError, match="complete ring"):
        housing.check_seat(points[1:])


def test_reference_must_be_metric_centred_and_z_up() -> None:
    reference = [
        (x, y, z)
        for r in (4, 11)
        for x, y in ((r, 0), (-r, 0), (0, r), (0, -r))
        for z in (-3.5, 3.5)
    ]
    housing.check_reference(reference)
    for altered in (
        [(x / 1000, y / 1000, z / 1000) for x, y, z in reference],
        [(x, y, z + 1) for x, y, z in reference],
        [(x, z, y) for x, y, z in reference],
        [(x, y, z) for x, y, z in reference if math.hypot(x, y) != 4],
    ):
        with pytest.raises(ValueError, match="EA028"):
            housing.check_reference(altered)


def test_preserve_existing_output_and_dangling_links(tmp_path: Path) -> None:
    link = tmp_path / "dangling"
    link.symlink_to(tmp_path / "absent")
    for output in (tmp_path, link):
        with pytest.raises(ValueError, match="new directory"):
            housing.build(tmp_path / "unused.stl", tmp_path / "unused.json", output)
    assert link.is_symlink()
