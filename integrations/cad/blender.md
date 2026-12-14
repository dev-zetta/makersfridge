# Blender for organic, printable parts

Use the [Blender skill](../../skills/makersfridge-blender/SKILL.md) for freeform
surfaces, ergonomic grips, mesh cleanup and renders. Use the [CAD skill](../../skills/makersfridge-cad/SKILL.md)
to verify purchased parts and hand off exact dimensions. Keep precision features
in CAD when possible. A tessellated reference loses the STEP solid's exact surfaces.

## Connect a local Blender

Tested with Blender 5.3.1 and [rust-blender-mcp v0.5.5](https://github.com/EL4CTEO/rust-blender-mcp/releases/tag/v0.5.5)
on Apple Silicon. Both are optional. The ordinary desktop app needs neither.

1. Install [Blender](https://www.blender.org/download/) for the host OS.
2. Download the matching server archive from the pinned release. Check its
   SHA-256 against the GitHub asset digest before extracting. Keep the executable
   and native bridge together in a versioned directory. The macOS arm64 archive
   is `rust-blender-mcp-aarch64-apple-darwin.tar.gz`, SHA-256
   `c37013c1736ff7cbe190b6640e0aab58f21bdee6419bc4ccf03c5d55530d147b`. The bundled `libbmcp_bridge.dylib`
   has SHA-256 `f1a5a5ced0e748651ed9f0204a543f81143a809cc4bc271718d1c39ad72fdf5f`.
   Linux and Windows users should use the archive for their architecture.
3. [Build, scan and install both skills](../../skills/README.md). Register one
   local stdio server named `blender`. For [Codex](https://developers.openai.com/codex/mcp/),
   add the following entry to the user config, substituting absolute paths.
   Preserve existing entries. Other clients can use the same command and arguments.

```toml
[mcp_servers.blender]
command = "/absolute/path/to/rust-blender-mcp"
args = ["--exec", "off", "--factory-startup", "--blender", "/Applications/Blender.app/Contents/MacOS/Blender"]
disabled_tools = ["exec", "assets"]
tool_timeout_sec = 180
```

Confirm with `codex mcp get blender` and start a fresh agent session. The
[session launcher](https://github.com/EL4CTEO/rust-blender-mcp/blob/v0.5.5/crates/server/src/sessions.rs)
loads the bridge on demand. No permanent add-on, remote listener or service
at login is needed. Leave remote connection and TCP listener variables unset.
The optional extension check in `doctor` can report a missing extension with
this setup. Verify the connection by launching a session and reading the scene.

## Try it with an agent

> Use makersfridge-cad to check the EA028 bearing. Use makersfridge-blender
> in its own session to design a three-lobed grip with a retaining lip. Keep
> the seat circular. Render the assembly and underside, then export only the
> printable grip and verify its dimensions. Leave my open designs alone.

Launch a dedicated session with `action=launch`, `factory_startup=true` and
`headless=true`. Pass its returned PID as `instance` to subsequent calls.
Use `headless=false` for a visible review. If the connection drops, verify the
PID and file again. Close only your own background session. The bridge supports
mesh editing and modifiers but has no dedicated sculpt-brush control.

## Reproduce the bearing example

Run these commands from a checkout with the EA028 STEP available locally.
Use a private project folder. The export contains supplier geometry with
`rights_status=unknown`. Keep the reference and the assembled scene local.
The example uses a separate Python environment for Open Cascade. Reuse an
existing compatible installation in place of `uv run --no-project --with ...`
if available. The final script runs explicitly in a clean background Blender
and requires no scripting permission on the MCP server.

```bash
set -eu
project="$(mktemp -d "$HOME/EA028-grip.XXXXXX")"
blender="/Applications/Blender.app/Contents/MacOS/Blender"
python3 -B skills/makersfridge-cad/scripts/catalog.py --catalog . \
  export ea028-high-performance-bearings --asset-id model-3f4ff15eee8cf265bc90 \
  --output "$project/catalog"
uv run --no-project --python 3.12 --with cadquery-ocp==8.0.1.1.0 \
  python -B integrations/cad/examples/blender_bearing_reference.py \
  --reference "$project/catalog" --output "$project/ea028.stl" > "$project/ea028.json"
"$blender" --background --factory-startup --python-exit-code 1 \
  --python integrations/cad/examples/blender_bearing_housing.py -- \
  --reference-stl "$project/ea028.stl" --receipt "$project/ea028.json" \
  --output "$project/grip"
printf 'Project saved in %s\n' "$project"
```

The converter verifies the catalog hash, two closed solids and the 8 × 22 × 7 mm
envelope. The STEP is shared with EA029 and labeled EA029 internally. Use it for
fit checks only. The EU example uses one bearing from one two-piece pack.

Open `grip/housing.blend` to edit the **Grip** vertex group. Preserve the
**Bearing interface** group. The nominal seat is 22.20 mm across and 7.20 mm
deep with a 1.20 mm retaining lip and an 18 mm opening. The 0.20 mm diametral
clearance is a prototype assumption. Check the actual bearing and printer fit.
The scene separates **Authored**, **Reference** and **Studio** objects.

Review `overview.png`, `underside.png` and `validation.json`. The script
reimports the binary STL and checks the mesh, volume and seat. Use
`--skip-renders` for a faster geometry check. Choose a fresh output directory
for each run.

## Verify the handoff through MCP

Launch a new session with the trusted `housing.blend` as its `file`. Use the
returned instance for each of the following typed tool calls.

| Tool | Arguments | Check |
| --- | --- | --- |
| `file` | `action=info` | Correct project and Blender version |
| `scene` | `collection=Authored` | Only the object named `Housing` |
| `measure` | `action=check`, `profile=print`, `objects=["Housing"]` | One watertight shell, no errors or warnings |
| `look` | `view=angles`, `targets=["Housing"]`, `isolate=true`, `angles=["iso","top","bottom","right"]` | Open bore, retaining lip, flat base and grip contours |
| `file` | `action=validate`, absolute project `path`, `cold_reopen=true` | Scene reopens in a fresh process |
| `file` | `action=export`, new absolute STL `path`, `preset=print`, `objects=["Housing"]`, `options.ascii_format=false` | Compare triangle geometry and millimeter bounds to `housing.stl` |

The [print preset](https://github.com/EL4CTEO/rust-blender-mcp/blob/v0.5.5/crates/bridge/src/ops/io.rs)
already scales by 1000 times the scene unit scale. In the tested build, both
exports yielded the same 25,488 triangles and measured 51.844 × 55.123 × 8.400 mm.
Follow the [draft import instructions](../../skills/makersfridge-cad/references/catalog-workflow.md#import-a-model)
only for an explicitly selected STL. Check the receipt hash and verify the
download after restart. Publication is a separate action.
