# Fresh-session Chili3D installed-skill acceptance test — 2026-11-16

Passed on 2026-11-16 against the historical [v1.3.0 release](https://github.com/dev-zetta/makers-supply-archive/releases/tag/v1.3.0)
skill ZIP (`f1c8adcc2d6a9ccdd86e645bbabba217f7f1ed8a678dedefdda63933ed84fa71`). Note: runnable CAD scripts were subsequently moved from the installable skill into `integrations/cad/` in `makersfridge-cad-v1.4.1` following NVIDIA SkillSpector hardening (see [makersfridge-cad-skillspector-review-2026-12-13.md](makersfridge-cad-skillspector-review-2026-12-13.md)).

An isolated fresh agent session (`01a1e2e3-983d-7611-a493-cc321540a0c1`, started without conversation history or memories in an empty workspace) discovered the installed skill, searched the local catalog, exported a hash-verified EA028 STEP reference, and executed 30 native MCP calls against Chili3D 0.8.0 on an isolated bridge (`17375`) without disturbing the existing bridge/document (`17374`).

The test harness pre-imported the verified EA028 STEP into a new page because stock Chili3D MCP has no file-import tool; the agent independently selected the catalog variant and verified the imported solids against its own export. After the agent finished, the parent harness saved and reopened the native `.cd` document.

| Check | Result |
| --- | --- |
| Variant | EU `48795653767516`, `ea028-high-performance-bearings`, 608ZZ P5 Steel, 2 bearings per pack |
| Source dimensions | 8 × 22 × 7 mm (from `source_tables`; normalized `measurements` empty) |
| Source STEP SHA-256 | `aeabc6c29cf32455b634f805e92e9f9ffb41d143d911a635c68d0034b7d288cf` |
| Housing | One valid solid, bounds `[-22, -16, 0]` to `[22, 16, 12]` mm |
| Volume | `7133.203766332574` mm³, matching analytic design |
| Editable features | 8 features preserved after native `.cd` save and reopen |
| Clearance `0.2` / `0.4` mm | Zero bearing/housing overlap |
| Clearance `-0.2` mm | `46.1618344977` mm³ overlap detected |
| Final state | `0.2` mm baseline restored |
| STEP independent reimport | SolidCraft 0.41.0 SMLib: one closed solid, `7133.203766347451` mm³ |
| Binary STL | 1,796 triangles, expected bounds, `0.0349%` volume difference from tessellation |
| Original user CAD document | Before/after document state identical |

Operational takeaways preserved for future Chili3D sessions:
- `get_node_properties` requires `ids` (array from `get_document_state`), not `id`.
- Verification/export operations can hide nodes; explicitly restore visibility and fit the viewport before capturing screenshots.
- The BOM accounts for 1 bearing used from 1 purchasable 2-bearing pack (1 spare), with third-party asset `rights_status` preserved as `unknown`.
