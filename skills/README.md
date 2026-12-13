# Agent skills

[`makersfridge-cad`](makersfridge-cad/SKILL.md) connects a local Maker's Fridge
Archive catalog to an agent's CAD workflow. It includes official vendor downloads,
offline product search, verified file exports, model library imports, a BOM handoff, and guidance
for Chili3D, SolidCraft, Extrudo, build123d, CadQuery, FreeCAD, and OpenSCAD.

The same skill folder follows the [Agent Skills format](https://agentskills.io/specification).
It requires Python 3.10+. Offline lookup and export use a checkout's `data/products/`
or a portable `catalog.sqlite` with matching `assets/`. Import uses a running app
with the model library. Metadata-only checkouts work for lookup. Exporting requires
the asset files, and CAD tools are installed separately.

## Install

Download `makersfridge-cad.zip` from the
[Maker's Fridge app release](https://github.com/dev-zetta/makersfridge/releases/latest),
or build it from this checkout. Scan the ZIP before installation. Extract its complete
`makersfridge-cad` directory into your agent's skills directory.

| Agent | Per-project destination | Personal destination |
| --- | --- | --- |
| Antigravity | `<cad-project>/.agents/skills/makersfridge-cad` (auto-enabled in this checkout via `.agents/skills.json`) | `~/.agents/skills/makersfridge-cad` |
| Claude Code | `<cad-project>/.claude/skills/makersfridge-cad` | `~/.claude/skills/makersfridge-cad` |
| Other Agent Skills clients | `<cad-project>/.agents/skills/makersfridge-cad` or client skill directory | `~/.agents/skills/makersfridge-cad` |

When you open this repository directly in Antigravity, `.agents/skills.json`
exposes `skills/makersfridge-cad` automatically on any machine without copying
files. To make the skill available in separate CAD repositories on a machine,
extract the scanned ZIP (or symlink `skills/makersfridge-cad`) into your
personal skills directory.

For example, to install a locally built ZIP for a new Claude Code project on
Linux or macOS, run from this repository after the scan:

```bash
mkdir -p /path/to/cad-project/.claude/skills
unzip -n dist/agent-skills/makersfridge-cad.zip -d /path/to/cad-project/.claude/skills
```

For Antigravity or other `.agents/skills` clients, use `~/.agents/skills` or
`<cad-project>/.agents/skills` in the same commands. For an upgrade, replace
the old skill directory as a unit (and remove any legacy `makers-supply-cad`
copy) so obsolete scripts do not remain. On Windows, extract the folder with
Explorer or PowerShell. Start a new session to discover a newly installed skill.
See the [Agent Skills specification](https://agentskills.io/specification)
and [Claude Code skill locations](https://code.claude.com/docs/en/skills).

Cloud agents can download official vendor packs in their execution environment.
Mount any private CAD files or local catalogs they need, along with the CAD runtime.

## Use

Ask your agent to use `makersfridge-cad` (or invoke `/makersfridge-cad` in
Claude Code).
For example:

> Use makersfridge-cad with the catalog at /path/to/archive. Find the EA028 bearing,
> prepare its STEP reference, and use my connected Extrudo to design a parametric
> housing. Keep the bearing source and rights information in the hardware BOM.

Use your configured CAD tool to import verified references into the intended
design. The [developer CAD guides](../integrations/cad/cad-tools.md) document
the tested Chili3D, SolidCraft, and Extrudo examples kept in the source checkout.

You can also run the helper directly, from any directory:

```bash
python /path/to/skills/makersfridge-cad/scripts/catalog.py \
  --catalog /path/to/archive search "bearing" --region eu --limit 5
```

Search and inspection are read-only. Export writes chosen files and a provenance
manifest to a new output directory after checking their hashes and sizes.
Import saves a selected CAD file as a draft in the running app.
[Model import instructions](makersfridge-cad/references/catalog-workflow.md#import-a-model)

Run `catalog.py fetch-vendor VENDOR_ID --assets` to get an official vendor catalog
and its available offline files when a CAD reference is missing locally.
[Vendor download instructions](makersfridge-cad/references/catalog-workflow.md#download-a-vendor-catalog)

## Maintain and validate

Run the skill and CAD integration tests from the repository:

```bash
uv run python -B -m pytest tests/test_agent_catalog.py tests/test_skill_vendor_download.py tests/test_chili3d_adapter.py tests/test_solidcraft_adapter.py tests/test_solidcraft_desktop.py
uv run ruff check skills integrations/cad tests/test_agent_catalog.py tests/test_skill_vendor_download.py tests/test_chili3d_adapter.py tests/test_solidcraft_adapter.py tests/test_solidcraft_desktop.py
python scripts/build-agent-skills.py
```

The build command writes the installable ZIP under `dist/agent-skills/`.
It contains the skill instructions, catalog helper, reference guide, and license.
Catalog data comes in its own release archives. The developer examples live
in the source checkout.

### SkillSpector review

For v1.8.0, SkillSpector completed static analysis of the source and rebuilt ZIP
with a `SAFE` recommendation, one `LP3` advisory, and zero suppressed findings.
The ZIP SHA-256 is `0f4094a35527ccce0c054a8d9401158a97c1b46bf9c6bd394bc530844ea2be59`.

Both `skills/makersfridge-cad` (`v1.7.0`) and the rebuilt
`dist/agent-skills/makersfridge-cad.zip` received `SAFE` (score `7`, `LOW`) with
100% static analysis coverage and zero suppressed findings in
[NVIDIA SkillSpector v2.13.7](https://github.com/NVIDIA/SkillSpector/releases/tag/v2.13.7),
continuing the earlier `v1.4.1` standalone review
([audit summary](../reports/makersfridge-cad-skillspector-review-2026-12-13.md)).

The scan reports one permissions advisory (`LP3`) for detected `env`,
`file_read`, `file_write`, and `network` capabilities (used for local catalog
reads, verified reference exports, the one-time token environment variable for
Model Library draft imports, and checksummed official vendor pack downloads).
Normal client approvals apply, and the skill grants no `allowed-tools`
preapprovals.

Before installation or publication, scan the exact ZIP you intend to use.

```bash
skillspector scan --no-llm --format json --fail-on-incomplete -- dist/agent-skills/makersfridge-cad.zip
```

Check that `execution_successful` is true, `analysis_completeness.status` is
`complete`, and `risk_assessment.recommendation` is `SAFE`. Review any entries
in `issues` before using the bundle.

The CAD reference records upstream research separately from local verification.
Check the installed CAD version's schema and capabilities before use. Update source
links and guidance when upstream interfaces change. The skill is MIT licensed;
mirrored third-party models and documents retain their own recorded rights.
