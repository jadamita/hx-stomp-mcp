Persistent HX USB helper

Based on TonePush v0.13.0, commit 3dcece2dee06579bfd4cc980f7712aa6170dc136.
Copyright (c) 2026 Carmine Paolino, MIT; see LICENSE.
Only the tonepush-cli entry point and new src/persistent.rs are changed. The
workspace omits GUI/Ruby crates and related patches. Protocol, command and
catalog sources remain as shipped in the pinned tag.

Launch tools/persistent/hx-session.exe --daemon with HX_EDIT_RESOURCES set to
the installed resource directory. Exactly one supported device must be connected,
and it must be an HX Stomp XL (PID 0x4253). Startup claims the editor interface
once and reports a marker on stdout:
  @@HX_RESPONSE@@{"id":null,"ok":true,"session_usable":true,"error":null}

Write one JSON request per stdin line:
  {"id":"unique-id","argv":["chain"]}
  {"id":"unique-id","argv":["batch"],"batch_text":"info\nchain\n"}

The CLI's normal stdout precedes a completion marker with the request id.
Read output until the matching marker, not until the first newline. Errors are
in marker.error. session_usable=false means do not send another device command;
shut down and explicitly start a new process. No commands are replayed.
An idle transport failure is reported with id=null/session_usable=false.

Send {"id":"unique-id","argv":["shutdown"]} for graceful closure. EOF also
drops the session. The main thread services one request at a time. Between
requests it polls and ACKs notifications every ~100 ms and sends keepalives at
most once per 700 ms. Commands use the upstream session's own read loops.
Batch parsing happens before execution, and execution stops at the first error.

Build: see BUILD.txt for portable Windows and WSL instructions. Cargo.lock pins dependencies. The Windows helper needs no separately deployed project runtime DLL.
