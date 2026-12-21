//! Project-local JSON-lines wrapper around the unchanged TonePush commands.
//! Transport/session implementation remains from TonePush v0.13.0 (MIT).
use super::*;
use serde_json::{json, Value};
use std::io::BufRead;
use std::sync::mpsc;
use std::time::{Duration, Instant};

fn reply(id: Value, ok: bool, usable: bool, error: Option<String>) -> Result<()> {
    println!("@@HX_RESPONSE@@{}", json!({"id":id,"ok":ok,"session_usable":usable,"error":error}));
    std::io::stdout().flush()?;
    Ok(())
}

fn open() -> Result<hx_usb::Session> {
    let devices = hx_usb::list().context("enumerating USB devices")?;
    if devices.len() != 1 || !matches!(devices[0].profile.product_id, 0x4246 | 0x4253) {
        bail!("Exactly one HX Stomp or HX Stomp XL must be connected");
    }
    devices[0].open().context("opening the device")
}

fn request(session: &mut hx_usb::Session, value: &Value) -> Result<()> {
    let argv = value.get("argv").and_then(Value::as_array).context("argv must be an array")?
        .iter().map(|v| v.as_str().map(str::to_owned).context("argv entries must be strings"))
        .collect::<Result<Vec<_>>>()?;
    if argv.first().map(String::as_str) == Some("read-slot-backup") {
        if argv.len() != 4 { bail!("read-slot-backup SETLIST INDEX PATH"); }
        let setlist = argv[1].parse::<i64>()?;
        let index = argv[2].parse::<i64>()?;
        let path = std::path::Path::new(&argv[3]);
        if path.exists() { bail!("Backup destination already exists"); }
        let preset = session.read_preset_at(setlist,index)?.context("slot is empty")?;
        let bytes = preset.encode();
        write_file(path, &bytes)?;
        println!("read stored slot {setlist}:{index} into {} ({} bytes)",path.display(),bytes.len());
        return Ok(());
    }
    if argv.first().map(String::as_str) == Some("write-slot-backup") {
        if argv.len() != 5 { bail!("write-slot-backup SETLIST INDEX NAME PATH"); }
        let setlist = argv[1].parse::<i64>()?;
        let index = argv[2].parse::<i64>()?;
        let bytes = std::fs::read(&argv[4])?;
        let preset = hx_proto::Preset::parse(&bytes).context("invalid preset document")?;
        session.write_preset_at(setlist,index,&argv[3],&preset)?;
        println!("wrote stored slot {setlist}:{index} from {}",argv[4]);
        return Ok(());
    }
    if argv.first().map(String::as_str) == Some("batch") {
        if argv.len() != 1 { bail!("batch requires batch_text rather than a file argument"); }
        let text = value.get("batch_text").and_then(Value::as_str).context("batch_text required")?;
        let steps = parse_batch(text)?;
        for step in steps {
            match step {
                BatchStep::Sleep(_) => bail!("sleep is not supported in persistent batches"),
                BatchStep::Run { cmd, .. } => {
                    allowed(&cmd)?;
                    run_on(session, &cmd)?;
                }
            }
        }
        return Ok(());
    }
    let cli = Cli::try_parse_from(std::iter::once("tonepush".to_owned()).chain(argv))?;
    allowed(&cli.cmd)?;
    run_on(session, &cli.cmd)
}

fn allowed(cmd: &Cmd) -> Result<()> {
    match cmd {
        Cmd::Watch | Cmd::Batch { .. } | Cmd::Pro { .. } => bail!("command not supported by persistent backend"),
        _ => Ok(()),
    }
}

pub(super) fn run() -> Result<()> {
    let (sender, receiver) = mpsc::channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            if sender.send(line).is_err() { break; }
        }
    });
    let mut session = match open() {
        Ok(session) => {
            reply(Value::Null, true, true, None)?;
            Some(session)
        }
        Err(error) => {
            reply(Value::Null, false, false, Some(format!("{error:#}")))?;
            return Ok(());
        }
    };
    let mut heartbeat = Instant::now();
    loop {
        match receiver.recv_timeout(Duration::from_millis(100)) {
            Ok(Ok(line)) => {
                if line.len() > 1024 * 1024 { reply(Value::Null,false,session.is_some(),Some("request too large".into()))?; continue; }
                let value: Value = match serde_json::from_str(&line) {
                    Ok(value) => value,
                    Err(error) => { reply(Value::Null,false,session.is_some(),Some(error.to_string()))?; continue; }
                };
                let id = value.get("id").cloned().unwrap_or(Value::Null);
                if value.get("argv").and_then(Value::as_array).and_then(|a| a.first()).and_then(Value::as_str) == Some("shutdown") {
                    drop(session.take());
                    reply(id,true,false,None)?;
                    break;
                }
                let Some(current) = session.as_mut() else {
                    reply(id,false,false,Some("Session failed; restart backend explicitly. Command was not sent.".into()))?;
                    continue;
                };
                let result = request(current, &value);
                let fatal = result.as_ref().err().and_then(|e| e.downcast_ref::<hx_usb::Error>()).is_some_and(|e| e.loses_session());
                if fatal { drop(session.take()); }
                reply(id,result.is_ok(),session.is_some(),result.err().map(|e| format!("{e:#}")))?;
                heartbeat = Instant::now();
            }
            Ok(Err(error)) => return Err(error.into()),
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Err(mpsc::RecvTimeoutError::Timeout) => {
                if let Some(current) = session.as_mut() {
                    let result = current.poll_notifications().map(|_| ()).and_then(|_| {
                        if heartbeat.elapsed() >= Duration::from_millis(700) {
                            heartbeat = Instant::now();
                            current.keepalive()
                        } else { Ok(()) }
                    });
                    if let Err(error) = result {
                        drop(session.take());
                        reply(Value::Null,false,false,Some(format!("Idle session failed: {error}")))?;
                    }
                }
            }
        }
    }
    Ok(())
}
