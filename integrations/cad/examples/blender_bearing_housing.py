"""Build a three-lobed EA028 grip with an editable quad mesh and a printable STL.

Run in a new background Blender. Supply a verified EA028 tessellation in mm,
centred at the origin with Z along the shaft. Never distribute the reference or
the .blend containing it without checking the supplier's redistribution rights.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

MM = 0.001  # metres per mm. All section dimensions below are in millimetres.
SEGMENTS = 216
DIAMETRAL_CLEARANCE = 0.2  # Design assumption. Calibrate for your printer and material.
SEAT = (22 + DIAMETRAL_CLEARANCE) / 2
FLOOR = 1.2
HEIGHT = FLOOR + 7.2
RELIEF = 9.0
BODY, TRIM, RECESS = range(3)


def reference_digest(path, receipt):
    """Tie the actual input bytes to the verified converter output."""
    data = json.loads(receipt.read_text(encoding="utf-8"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if (
        data.get("product_id") != "ea028-high-performance-bearings"
        or data.get("source_asset", {}).get("id") != "model-3f4ff15eee8cf265bc90"
        or data.get("units") != "mm"
        or data.get("axis") != "Z"
        or data.get("sha256") != digest
    ):
        raise ValueError("Reference STL does not match the EA028 conversion receipt")
    return digest


def check_output(status, path):
    if "FINISHED" not in status or not path.is_file() or not path.stat().st_size:
        raise ValueError(f"Blender failed to write {path.name}")


def section(angle):
    """Closed radial section, from the shaft opening up and over to the base.

    The third value is the material of the band leading to the next ring.
    Sweeping the seat separately from the outer contour keeps its bore circular.
    """
    wave = 3 * angle
    radius = 25.0 + 4.9 * math.cos(wave) + 0.7 * math.sin(2 * wave)
    yield RELIEF, 0, BODY
    yield RELIEF, FLOOR, BODY
    yield SEAT, FLOOR, BODY
    yield SEAT, HEIGHT - 0.35, BODY
    yield SEAT + 0.35, HEIGHT, BODY  # lead-in
    yield 12.35, HEIGHT, BODY
    yield 12.5, HEIGHT - 0.15, TRIM
    yield 13.1, HEIGHT - 0.15, BODY
    yield 13.25, HEIGHT, BODY

    # Three shallow finger scoops twist across the crown and fade at both edges.
    shoulder = radius - 2.8
    for i in range(1, 33):
        t = i / 32
        hollow = ((1 + math.cos(wave + 1.6 * (1 - t))) / 2) ** 2
        drop = 0.7 * t * t * (3 - 2 * t) + 2.1 * math.sin(t * math.pi) ** 2 * hollow
        yield 13.25 + t * (shoulder - 13.25), HEIGHT - drop, BODY
    for i in range(1, 13):
        a = i * math.pi / 24
        yield shoulder + 2.8 * math.sin(a), HEIGHT - 3.5 + 2.8 * math.cos(a), BODY
    yield radius, 3.2, BODY
    yield radius - 0.25, 2.95, RECESS
    yield radius - 0.25, 2.3, RECESS
    yield radius, 2.05, BODY
    yield radius, 1.45, BODY
    yield radius - 1.45, 0, BODY


def geometry():
    """Return mm coordinates, outward quads and one material index per face."""
    points, bands, quads = [], [], []
    for i in range(SEGMENTS):
        angle = math.tau * i / SEGMENTS
        for r, z, band in section(angle):
            points.append((r * math.cos(angle), r * math.sin(angle), z))
            bands.append(band)
    stride = len(points) // SEGMENTS
    for i in range(len(points)):
        j = i + 1 if (i + 1) % stride else i + 1 - stride
        quads.append((i, j, (j + stride) % len(points), (i + stride) % len(points)))
    return points, quads, bands


def bounds(points):
    return [(min(axis), max(axis)) for axis in zip(*points, strict=True)]


def check_reference(points):
    """Reject a wrong scale, pose or bearing before placing the purchased part."""
    if not points or not all(math.isfinite(v) for p in points for v in p):
        raise ValueError("Missing or invalid EA028 mesh coordinates")
    radii = [math.hypot(x, y) for x, y, _ in points]
    limits = [*bounds(points), (min(radii), max(radii))]
    nominal = [(-11, 11), (-11, 11), (-3.5, 3.5), (4, 11)]
    if any(math.dist(a, b) > 0.04 for a, b in zip(limits, nominal, strict=True)):
        raise ValueError(f"Expected a centred Z-axis 8 × 22 × 7 mm EA028, got {limits}")


def check_seat(points):
    """Measure the opening and both edges of the seat on the STL round trip."""
    for r, z in ((RELIEF, 0), (RELIEF, FLOOR), (SEAT, FLOOR), (SEAT, HEIGHT - 0.35)):
        ring = [
            (x, y) for x, y, h in points if abs(h - z) < 0.001 and abs(math.hypot(x, y) - r) < 0.001
        ]
        if len(ring) != SEGMENTS:
            raise ValueError(f"Expected a complete ring at radius {r} mm, height {z} mm")


def material(name, color, metallic=0, roughness=0.36):
    import bpy

    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True
    inputs = mat.node_tree.nodes.get("Principled BSDF").inputs
    inputs["Base Color"].default_value = mat.diffuse_color
    inputs["Roughness"].default_value = roughness
    inputs["Metallic"].default_value = metallic
    return mat


def collection(name):
    import bpy

    result = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(result)
    return result


def make_housing():
    import bpy

    points, quads, bands = geometry()
    mesh = bpy.data.meshes.new("EA028 grip")
    mesh.from_pydata([(x * MM, y * MM, z * MM) for x, y, z in points], [], quads)
    mesh.update()
    body = bpy.data.objects.new("Housing", mesh)
    collection("Authored").objects.link(body)
    mesh.materials.append(material("Lagoon", (0.012, 0.185, 0.205)))
    mesh.materials.append(material("Copper", (0.88, 0.31, 0.085), 0.55, 0.24))
    mesh.materials.append(material("Deep teal", (0.003, 0.035, 0.042)))
    for poly, band in zip(mesh.polygons, bands, strict=True):
        poly.material_index = band
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=math.radians(30))
    # Named groups let the maker reshape the exterior without moving fit surfaces.
    for name, inside in (("Bearing interface", True), ("Grip", False)):
        group = body.vertex_groups.new(name=name)
        group.add(
            [i for i, (x, y, _) in enumerate(points) if (math.hypot(x, y) < 13.26) == inside],
            1,
            "REPLACE",
        )
    return body


def import_mm(path):
    import bpy

    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.wm.stl_import(filepath=str(path), global_scale=MM, use_scene_unit=False)
    (obj,) = bpy.context.selected_objects
    bpy.context.view_layer.update()
    return obj, [tuple((obj.matrix_world @ v.co) / MM) for v in obj.data.vertices]


def place_reference(path):
    obj, points = import_mm(path)
    check_reference(points)
    obj.name = "EA028 · purchased reference"
    for owner in list(obj.users_collection):
        owner.objects.unlink(obj)
    collection("Reference").objects.link(obj)
    obj.location.z += (FLOOR + 3.5) * MM
    obj.data.materials.append(material("Brushed steel", (0.48, 0.55, 0.62), 0.9, 0.24))
    obj.data.materials.append(material("Shield", (0.06, 0.085, 0.105), 0.7, 0.35))
    # Give the recessed shield a contrasting finish for illustration only.
    for face in obj.data.polygons:
        x, y, _ = obj.matrix_world @ face.center
        if 6.05 < math.hypot(x, y) / MM < 8.88:
            face.material_index = 1
    obj.data.shade_smooth()
    obj.data.set_sharp_from_angle(angle=math.radians(25))
    return obj


def volume(obj):
    """Check the closed, consistently wound surface and measure volume in mm³."""
    import bmesh
    from mathutils import Matrix

    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        mesh.transform(obj.matrix_world)
        mesh.transform(Matrix.Scale(1 / MM, 4))
        value = mesh.calc_volume(signed=True)
        if (
            not all(v.is_manifold for v in mesh.verts)
            or not all(e.is_contiguous for e in mesh.edges)
            or not value > 0
        ):
            raise ValueError("The grip must be a closed, outward-oriented manifold")
        return value
    finally:
        mesh.free()


def export_housing(body, path):
    import bpy

    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    original = volume(body)
    status = bpy.ops.wm.stl_export(
        filepath=str(path),
        export_selected_objects=True,
        ascii_format=False,
        global_scale=1 / MM,
        use_scene_unit=False,
        apply_modifiers=True,
    )
    check_output(status, path)
    triangles = 2 * len(body.data.polygons)
    if path.stat().st_size != 84 + 50 * triangles:
        raise ValueError("Expected binary STL of the housing alone")
    check, points = import_mm(path)
    actual = volume(check)
    if not math.isclose(actual, original, rel_tol=0.0001):
        raise ValueError("STL volume changed during export")
    check_seat(points)
    bpy.data.meshes.remove(check.data, do_unlink=True)
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    return {"triangles": triangles, "volume_mm3": actual, "bounds_mm": bounds(points)}


def studio(scene, bearing, output, render):
    """Two orthographic studio views. Keep presentation objects out of the STL."""
    import bpy
    from mathutils import Vector

    rig = collection("Studio")
    camera = bpy.data.objects.new("Review", bpy.data.cameras.new("Review"))
    rig.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 0.075
    camera.data.clip_start = 0.001
    scene.world = bpy.data.worlds.new("Softbox")
    scene.world.color = (0.55, 0.55, 0.55)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 24
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1200
    scene.render.resolution_y = 1000
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = -2.65
    lights = []
    for name, x, y, watts in (
        ("Key", -65, -45, 0.45),
        ("Fill", 75, -65, 0.26),
        ("Rim", 0, 55, 0.35),
    ):
        light = bpy.data.lights.new(name, "AREA")
        light.energy = watts
        if name == "Rim":
            light.color = (1, 0.81, 0.63)
        light.shape = "DISK"
        light.size = 0.075
        lamp = bpy.data.objects.new(name, light)
        rig.objects.link(lamp)
        lamp.location = (x * MM, y * MM, 0)
        lights.append(lamp)
    bpy.ops.mesh.primitive_plane_add(size=1)
    ground = bpy.context.object
    scene.collection.objects.unlink(ground)
    rig.objects.link(ground)
    ground.data.materials.append(material("Porcelain", (0.57, 0.62, 0.69)))
    for view, sign in (("underside", -1), ("overview", 1)):
        bearing.hide_render = sign < 0
        ground.location.z = -0.00002 if sign > 0 else HEIGHT * MM + 0.00002
        camera.location = (0.05, -0.11, sign * 0.125)
        for obj in lights:
            obj.location.z = sign * (0.03 if obj.name == "Fill" else 0.08)
        for obj in [camera, *lights]:
            obj.rotation_euler = (
                (Vector((0, 0, 0.004)) - obj.location).to_track_quat("-Z", "Y").to_euler()
            )
        if render:
            path = output / f"{view}.png"
            scene.render.filepath = str(path)
            check_output(bpy.ops.render.render(write_still=True), path)
    scene.render.filepath = "//overview.png"
    rig.hide_viewport = True
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.clip_start = 0.0001
            space.region_3d.view_distance = 0.105
            space.shading.color_type = "MATERIAL"


def build(reference, receipt, output, *, render=True):
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new directory for --output")
    digest = reference_digest(reference, receipt)
    import bpy

    if not bpy.app.background or bpy.data.filepath:
        raise ValueError("Run in a fresh background Blender without a loaded design")
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "MILLIMETERS"
    scene.unit_settings.scale_length = 1
    bearing = place_reference(reference)
    if hashlib.sha256(reference.read_bytes()).hexdigest() != digest:
        raise ValueError("Reference STL changed during import")
    body = make_housing()
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        stl = work / "housing.stl"
        report = export_housing(body, stl)
        studio(scene, bearing, work, render)
        bpy.ops.object.select_all(action="DESELECT")
        body.select_set(True)
        bpy.context.view_layer.objects.active = body
        project = work / "housing.blend"
        check_output(bpy.ops.wm.save_as_mainfile(filepath=str(project)), project)
        report.update(
            reference_stl_sha256=digest,
            housing_stl_sha256=hashlib.sha256(stl.read_bytes()).hexdigest(),
            seat_diameter_mm=2 * SEAT,
            seat_depth_mm=HEIGHT - FLOOR,
            lip_height_mm=FLOOR,
            diametral_clearance_mm=DIAMETRAL_CLEARANCE,
            aperture_mm=2 * RELIEF,
        )
        (work / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
        work.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-stl", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, required=True, help="Converter JSON receipt")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skip-renders", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    build(
        args.reference_stl.absolute(),
        args.receipt.absolute(),
        args.output.absolute(),
        render=not args.skip_renders,
    )
