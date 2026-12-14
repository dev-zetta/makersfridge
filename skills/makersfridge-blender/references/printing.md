# Hardware references and printing

These settings target `rust-blender-mcp` v0.5.5. Check the connected tool
schemas for differences. Use the intended Blender PID on each call.

## Bring in a reference

- Verify asset ID, SHA-256, variant, units and a known dimension. Keep the
  original file unchanged. Preserve source rights, including `unknown`.
- For STEP/STP, check the selected solids in a CAD tool, then tessellate a copy
  to STL at a resolution suitable for the fit. Use a compatible converter for
  3MF and check assembly transforms. This bridge lacks direct STEP and 3MF I/O.
- Put purchased parts in a separate `Reference` collection. Keep cutters,
  printable bodies and render props distinct. Give each printable body a
  unique, stable name.
- Inspect the scene unit scale. In a scene with one metre per Blender unit,
  import a millimetre STL using `file` with `action=import` and
  `options.global_scale=0.001`. STL stores no unit.
- The STL importer can ignore `collection`. Move the newly imported object
  names with `object`, `action=collection`, `collection=Reference` and
  `options.mode=move`. Confirm membership with `scene` filtered by collection.
  Check orientation and world bounds with `measure`. Its bounds display
  rounds to three decimals, so verify small clearances on the actual mesh.

For example, an EA028 608ZZ bearing measures 8 mm bore, 22 mm outside diameter,
and 7 mm width. With the axis along Z, expect bounds of 0.022 × 0.022 × 0.007
in a metre scene. Check the bore separately in section. Record the chosen fit
and whether clearance is radial or diametral. For radial clearance *c*, the
nominal pocket diameter is 22 mm + 2*c*. Keep the hardware dimensions unchanged.

## Check and export

1. Evaluate the final modifier stack. Inspect sections for wall thickness,
   mating diameters, seat depth, clearances and an unobstructed assembly path.
   Check for unintended overlaps with the references. Record the measured
   values and distinguish printer allowances from vendor dimensions.
2. Run `measure` with `action=check`, `profile=print` and the exact printable
   object names. Investigate boundary or non-manifold edges, flipped normals,
   loose or degenerate geometry and unexpected disconnected islands. Inspect
   face orientation and check again after repairs. Preserve intentional holes.
3. Export each intended part with `file`, `action=export`, a new `.stl` path,
   an explicit `objects` list, `preset=print` and `options.ascii_format=false`.
   The print preset scales by 1000 times the scene unit scale. Avoid a second
   conversion. Omitting `objects` can include the entire scene.
4. Check the actual binary STL in a fresh session or an independent mesh
   reader. Compare millimetre bounds, interface dimensions and connected
   components against the design. Verify that only authored geometry was
   exported. Report any failed checks before recommending a print.
5. Only when asked, use the `makersfridge-cad` import workflow to save the
   selected STL (up to 32 MiB) as a private Model Library draft. Verify the
   receipt's SHA-256 against the STL. Keep the one-time code private and
   return the draft link. Publication is a separate action. Keep the
   editable `.blend` in the project.
