# HX Stomp and HX Stomp XL MCP

Control a Line 6 HX Stomp or HX Stomp XL from Codex or another local MCP client. This Windows MVP provides live preset reads, parameter editing, block operations, snapshots, import/restore, and explicit saving through a persistent USB editor connection.

## Requirements

- Windows x64 and Python 3.12 (`py -3.12`).
- HX Stomp or HX Stomp XL connected by USB. Tested with firmware **3.80**.
- HX Edit installed for its model catalog and the Line 6 USB drivers. Close HX Edit while using this server.
- Codex installed if using the optional registration command.

Connect exactly one supported device. USB detection checks model name, PID and preset count. The HX Stomp (0x4246) supports 126 presets and snapshots 1–3. The XL (0x4253) supports 128 presets and snapshots 1–4. MIDI selection uses the port name independently of USB. Generic MIDI ports retain the XL limits. Backups made before this change are treated as XL backups. No HX Edit binaries, model resources, or user presets are distributed in this repository.

## Quick start

**Standard HX Stomp:** The v0.1.0 helper downloaded by setup.ps1 only accepts the XL. After setup, run `.\persistent-backend\build.ps1` with a Rust toolchain before starting the server. See [build instructions](persistent-backend/BUILD.txt). The existing Codex registration name is retained for compatibility.


```powershell
git clone https://github.com/jadamita/hx-stomp-mcp.git
cd hx-stomp-mcp
.\setup.ps1 -RegisterCodex
```

The setup script creates `.venv312`, installs pinned Python dependencies, downloads checksum-verified native helpers, and optionally registers `hx_stomp_xl` in Codex. Omit `-RegisterCodex` for another MCP client. Restart Codex after registration.

Try asking:

- “Show my current HX Stomp XL preset.”
- “Set the delay mix to 25 percent.”
- “Switch to snapshot 2.”
- “Save this preset.”

For another stdio MCP client, set the command to the absolute path of `.venv312\Scripts\python.exe` and pass the absolute `server.py` path as its argument. Recommended startup timeout: 30 seconds; tool timeout: 120 seconds.

## Tools and workflow

1. `read_live_preset` returns the named signal chain, display-unit parameter values, snapshots, a lossless backup, and a revision.
2. `edit_live_preset` requires that revision. Operations: `param`, `enable`, `model`, `clear`, `move` (swap positions), `copy_block`, `tempo`, `snapshot`, and `snapshot_name`.
3. Use the returned `after.revision` for the next edit. Stale revisions are rejected. Block positions come from the live read; they are not `.hlx` block indexes.
4. Ordinary edits change the audible edit buffer. **`save_live_preset` explicitly writes the current slot to flash.**

Other tools include `list_device_presets`, `restore_live_backup`, `import_live_preset` (preview by default), model search, offline `.hlx` inspection/editing, and MIDI control (dry-run by default).

The USB connection remains open between calls. Use `close_usb_session` before opening HX Edit or handing the pedal to another client. Only one MCP process may own the session. Backups and captures stay under the local `backups/` directory and are ignored by Git.

Keep front-panel controls unchanged during an edit: revision checks cannot atomically lock the physical pedal. A failed write may have partially applied; the server keeps its backup and never replays a submitted command. Read the current state before deciding how to recover.

## Validation and limits

Representative hardware tests passed for all exposed edit operations, including save/reload on a temporary slot. The original active edit buffer and all 121 occupied stored presets were restored byte-for-byte; seven empty slots remained empty. Private test captures are intentionally not published.

Measured on the development rig: full warm reads took **0.34–0.39 seconds**, compared with **1.3–12 seconds** using separate processes. A true close/reopen can still take about **12 seconds**. These results are not a guarantee for every model, preset, driver, or firmware.

```powershell
.\.venv312\Scripts\python.exe -m unittest -v
```

The 29 unit tests do not write to hardware. One installed-catalog check is skipped if HX Edit resources are unavailable. Do not assume a firmware update or every possible preset has been tested.

## Configuration

| Variable | Purpose |
| --- | --- |
| `HX_EDIT_RES` | HX Edit resource directory; defaults to `C:\Program Files (x86)\Line6\HX Edit\res` |
| `HX_EDIT_RESOURCES` | Native helper resource override; takes precedence over `HX_EDIT_RES` |
| `HX_USB_BACKEND` | `persistent` (default), or `legacy` for the process-per-command fallback |

## Native helper and attribution

The helper is built from [TonePush v0.13.0](https://github.com/crmne/tonepush/tree/3dcece2dee06579bfd4cc980f7712aa6170dc136), with a local JSON-lines wrapper that retains the USB session and services idle notifications. The original CLI is used for offline operations and legacy fallback. Protocol, command, and catalog logic are credited to TonePush, copyright 2026 Carmine Paolino, MIT licensed.

Source and build instructions are in [persistent-backend](persistent-backend/BUILD.txt). The release includes a Windows x64 helper for users who do not want to build Rust. HX Edit remains a separate user-installed dependency. This project is not affiliated with or endorsed by Line 6.

See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
