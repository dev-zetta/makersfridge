"""Generate original, nominal LRS mounting references from dimensioned facts.

Requires cadquery-ocp. No manufacturer CAD files are read or converted.
See docs/mean-well.md for datums and limitations. All dimensions in mm.
"""

from __future__ import annotations

import argparse
import re
from dataclasses import dataclass
from math import isclose, pi
from pathlib import Path
from tempfile import TemporaryDirectory

from OCP.Bnd import Bnd_Box
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Reader, STEPControl_Writer
from OCP.TopAbs import TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer

Point = tuple[float, float]


@dataclass(frozen=True)
class Case:
    length: int
    width: int
    diameter: int
    base_xy: tuple[Point, ...]
    side_xz: tuple[Point, ...]
    both_sides: bool = False
    height: int = 30


# MEAN WELL series datasheets, p. 4. Top view, terminal end at X=0.
SMALL = Case(99, 82, 3, ((20.5, 40.5), (75.5, 40.5)), ((10, 15), (84, 15)))
LARGE = Case(215, 115, 4, ((32.5, 32.5), (32.5, 82.5), (182.5, 32.5), (182.5, 82.5)),
             ((32.5, 12.5), (182.5, 12.5)), both_sides=True)
CASES = {
    "LRS-35": SMALL,
    "LRS-50": SMALL,
    "LRS-75": Case(99, 97, 3, ((20.5, 45.5), (75.5, 45.5)), SMALL.side_xz),
    "LRS-100": Case(129, 97, 3, ((78, 34), (78, 67)), ((32, 15), (109, 6), (109, 24))),
    "LRS-150": Case(159, 97, 3, ((24, 32), (102, 32)), ((22, 15), (139, 6), (139, 24))),
    "LRS-200": LARGE,
    "LRS-350": LARGE,
}


def build(case: Case):
    body = BRepPrimAPI_MakeBox(case.length, case.width, case.height).Shape()
    # Nominal diameters and shallow circular indicators locate threaded axes.
    # Do not model a tap drill, thread depth or screw clearance.
    def mark(solid, origin, direction):
        axis = gp_Ax2(gp_Pnt(*origin), gp_Dir(*direction))
        cutter = BRepPrimAPI_MakeCylinder(axis, case.diameter / 2, 2).Shape()
        return BRepAlgoAPI_Cut(solid, cutter).Shape()

    for x, y in case.base_xy:
        body = mark(body, (x, y, -1), (0, 0, 1))
    for x, z in case.side_xz:
        body = mark(body, (x, -1, z), (0, 1, 0))
        if case.both_sides:
            body = mark(body, (x, case.width + 1, z), (0, -1, 0))
    return body


def verify(path: Path, case: Case) -> None:
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone or reader.TransferRoots() != 1:
        raise ValueError(f"Cannot import {path}")
    shape = reader.OneShape()
    solids = TopExp_Explorer(shape, TopAbs_SOLID)
    if not solids.More() or not BRepCheck_Analyzer(shape).IsValid():
        raise ValueError(f"Invalid solid in {path}")
    solids.Next()
    if solids.More():
        raise ValueError(f"Multiple solids in {path}")
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)
    expected = (0, 0, 0, case.length, case.width, case.height)
    extrema = bounds.CornerMin().Coord() + bounds.CornerMax().Coord()
    if any(abs(a - b) > 1e-5 for a, b in zip(extrema, expected, strict=True)):
        raise ValueError(f"Unexpected size or origin in {path}")
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, properties)
    count = len(case.base_xy) + len(case.side_xz) * (2 if case.both_sides else 1)
    volume = case.length * case.width * case.height - count * pi * (case.diameter / 2) ** 2
    if not isclose(properties.Mass(), volume, abs_tol=1e-5):
        raise ValueError(f"Unexpected mounting features in {path}")


def generate(output: Path) -> None:
    license_text = (Path(__file__).resolve().parents[3] / "LICENSE").read_text()
    license_text = license_text.partition("This license applies only")[0].strip()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as temp:
        for family, case in CASES.items():
            name = f"MakersFridge-{family}-mounting.step"
            path = Path(temp) / name
            writer = STEPControl_Writer()
            if (writer.Transfer(build(case), STEPControl_AsIs) != IFSelect_RetDone
                    or writer.Write(str(path)) != IFSelect_RetDone):
                raise ValueError(f"Cannot write {name}")
            # Use the drawing review date to avoid time-dependent file hashes.
            header = (
                f"FILE_NAME('{name}','2026-12-19T00:00:00',('MakersFridge'),"
                "('MakersFridge'),'Open CASCADE','MakersFridge','');"
            )
            text = re.sub(r"FILE_NAME\(.*?\);", header, path.read_text(), count=1, flags=re.S)
            text = text.replace("HEADER;", f"HEADER;\n/* {license_text} */", 1)
            text = text.replace(
                "Open CASCADE Model",
                f"{family} nominal case, 1 mm mounting marks only, terminals at X=0",
            )
            path.write_text(text)
            verify(path, case)
            target = output / name
            if not target.exists() or path.read_bytes() != target.read_bytes():
                path.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    generate(parser.parse_args().output)
