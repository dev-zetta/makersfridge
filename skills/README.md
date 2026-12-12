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
| Codex | `<cad-project>/.agents/skills/makersfridge-cad` | `~/.agents/skills/makersfridge-cad` |
| Claude Code | `<cad-project>/.claude/skills/makersfridge-cad` | `~/.claude/skills/makersfridge-cad` |
| Other Agent Skills clients | Follow the client's skill-directory setting | Extract the same complete folder |

For example, to install a locally built ZIP for a new Claude Code project on
Linux or macOS, run from this repository after the scan:

```bash
mkdir -p /path/to/cad-project/.claude/skills
unzip -n dist/agent-skills/makersfridge-cad.zip -d /path/to/cad-project/.claude/skills
```

For Codex use `.agents/skills` in the same commands. For an upgrade, replace
the old skill directory as a unit to remove obsolete scripts. On Windows, extract
the folder with Explorer or PowerShell. Some older Codex clients use
`~/.codex/skills`. Start a new session to discover the installed skill.
See the official [Codex skill locations](https://developers.openai.com/codex/skills)
and [Claude Code skill locations](https://code.claude.com/docs/en/skills).

Cloud agents can download official vendor packs in their execution environment.
Mount any private CAD files or local catalogs they need, along with the CAD runtime.

## Use

In Codex, invoke `$makersfridge-cad`. In Claude Code, invoke `/makersfridge-cad`.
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

The v1.4.1 skill's source and rebuilt ZIP received `SAFE` with 100% coverage
in the static review of offline catalog lookup and verified local export.
[NVIDIA SkillSpector v2.13.7](https://github.com/NVIDIA/SkillSpector/releases/tag/v2.13.7)

That scan reports one permissions advisory (`LP3`) for the helper's local file
access. Normal client approvals apply, and the skill grants no tool preapprovals.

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
