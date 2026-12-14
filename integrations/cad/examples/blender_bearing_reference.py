#!/usr/bin/env python3
"""Convert the verified EA028 CAD export to a centered, Z-up Blender reference.

Run with cadquery-ocp==8.0.1.1.0 in a separate Python environment. Keep the
printed provenance receipt with the project. STL carries no unit information.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import struct
from pathlib import Path
from typing import Any

from solidcraft_bearing_housing import IntegrationError, load_reference

STEP_SHA256 = "aeabc6c29cf32455b634f805e92e9f9ffb41d143d911a635c68d0034b7d288cf"


def tessellate(source: Path) -> bytes:
    from OCP.Bnd import Bnd_Box
    from OCP.BRep import BRep_Tool
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.BRepCheck import BRepCheck_Analyzer
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf
    from OCP.IFSelect import IFSelect_RetDone
    from OCP.STEPControl import STEPControl_Reader
    from OCP.StlAPI import StlAPI_Writer
    from OCP.TopAbs import TopAbs_SHELL, TopAbs_SOLID
    from OCP.TopExp import TopExp_Explorer

    reader = STEPControl_Reader()
    if reader.ReadFile(str(source)) != IFSelect_RetDone or not reader.TransferRoots():
        raise IntegrationError("Could not import the catalog STEP")
    shape = reader.OneShape()
    if shape.IsNull() or not BRepCheck_Analyzer(shape).IsValid():
        raise IntegrationError("Invalid STEP geometry")
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    count = 0
    while solids.More():
        shells = TopExp_Explorer(solids.Current(), TopAbs_SHELL)
        if not shells.More():
            raise IntegrationError("Missing bearing shell")
        while shells.More():
            if not BRep_Tool.IsClosed_s(shells.Current()):
                raise IntegrationError("Open bearing shell")
            shells.Next()
        solids.Next()
        count += 1
    if count != 2:
        raise IntegrationError("Expected two closed bearing solids")

    # This particular STEP has a centered X-axis bore. Rotate in solid space.
    rotation = gp_Trsf()
    rotation.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 1, 0)), -math.pi / 2)
    aligned = BRepBuilderAPI_Transform(shape, rotation, True).Shape()
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(aligned, box, False, False)
    bounds = (*box.CornerMin().Coord(), *box.CornerMax().Coord())
    target = (-11, -11, -3.5, 11, 11, 3.5)
    if not all(math.isclose(a, b, abs_tol=0.005) for a, b in zip(bounds, target, strict=True)):
        raise IntegrationError("Expected a centered 22 × 22 × 7 mm bearing after rotation")
    if not BRepMesh_IncrementalMesh(aligned, 0.008, False, 0.07, False).IsDone():
        raise IntegrationError("STEP tessellation failed")
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    buffer = io.BytesIO()
    if not writer.Write(aligned, buffer):
        raise IntegrationError("Binary STL export failed")
    return buffer.getvalue()


def verify_stl(data: bytes) -> int:
    """Measure the exported vertices in millimeters, including bore and outer radii."""
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if not count or len(data) != 84 + 50 * count:
        raise IntegrationError("Invalid binary reference STL")
    lo, hi = [math.inf] * 4, [-math.inf] * 4
    for triangle in struct.iter_unpack("<12fH", memoryview(data)[84:]):
        for offset in (3, 6, 9):
            x, y, z = triangle[offset : offset + 3]
            for i, value in enumerate((x, y, z, math.hypot(x, y))):
                if not math.isfinite(value):
                    raise IntegrationError("Non-finite STL coordinate")
                lo[i] = min(lo[i], value)
                hi[i] = max(hi[i], value)
    target = (-11, -11, -3.5, 4, 11, 11, 3.5, 11)
    if not all(math.isclose(a, b, abs_tol=0.01) for a, b in zip(lo + hi, target, strict=True)):
        raise IntegrationError("STL must be a centered 8 × 22 × 7 mm bearing with Z-axis bore")
    return count


def convert(reference: Path, output: Path) -> dict[str, Any]:
    if output.suffix.lower() != ".stl" or output.exists() or output.is_symlink():
        raise IntegrationError("Choose a new .stl file")
    product, asset, source = load_reference(reference)
    if asset["sha256"] != STEP_SHA256:
        raise IntegrationError("EA028 STEP has changed. Recheck the variant and solid geometry.")
    variant = next(
        v for v in product["variants"] if v["region"] == "eu" and v.get("part_number") == "EA028"
    )
    data = tessellate(source)
    count = verify_stl(data)
    with output.open("xb") as stream:
        stream.write(data)
    return {
        "product_id": product["id"],
        "variant_id": variant["variant_id"],
        "region": "eu",
        "part_number": "EA028",
        "physical_quantity": 1,
        "pack_quantity": 1,
        "pieces_per_pack": 2,
        "source_asset": asset,
        "note": "Shared STEP labeled EA029 internally. Verified for fit envelope only.",
        "output": str(output),
        "sha256": hashlib.sha256(data).hexdigest(),
        "units": "mm",
        "axis": "Z",
        "triangles": count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True, help="Verified CAD export folder")
    parser.add_argument("--output", type=Path, required=True, help="New binary STL path")
    args = parser.parse_args()
    try:
        print(json.dumps(convert(args.reference, args.output), indent=2))
    except ModuleNotFoundError as error:
        parser.error(f"{error}. Install cadquery-ocp==8.0.1.1.0 in a separate environment.")
    except (IntegrationError, OSError, KeyError, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
