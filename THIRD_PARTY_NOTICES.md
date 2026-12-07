# Third-party notices

The source under `persistent-backend/crates/` is derived from TonePush v0.13.0, commit `3dcece2dee06579bfd4cc980f7712aa6170dc136`.

- Source: https://github.com/crmne/tonepush
- Copyright (c) 2026 Carmine Paolino
- License: MIT; the original notice is retained in `persistent-backend/LICENSE` and beside distributed native executables.

Local changes narrow the Cargo workspace, rename the CLI entry point, and add `crates/tonepush-cli/src/persistent.rs` for persistent JSON-lines requests, idle processing, shutdown, and stored-slot backup operations. The Python MCP adapter and process client are separate project code.

Python and Rust dependencies retain their respective licenses; see `requirements.lock.txt` and `persistent-backend/Cargo.lock` for versions. HX Edit, its resources, and Line 6 drivers are not bundled.
