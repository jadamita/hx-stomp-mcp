"""Revision-guarded live editing through pinned TonePush v0.13.0.

All CLI invocations use argv, never a shell. A revision describes raw preset
bytes, not the formatted JSON export. Other clients/front-panel changes cannot
be locked by this process; the revision check and subsequent CLI session are
not a hardware-atomic compare-and-swap.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
from typing import Literal, NamedTuple
import uuid

ROOT = Path(__file__).resolve().parent
EXE = ROOT / 'tools/tonepush-v0.13.0/tonepush-v0.13.0-x86_64-pc-windows-msvc/tonepush.exe'
BACKUPS = ROOT / 'backups/live'
RESOURCES = Path(os.environ.get('HX_EDIT_RESOURCES', os.environ.get('HX_EDIT_RES', r'C:\Program Files (x86)\Line6\HX Edit\res')))
TIMEOUT = 60
_LOCK = threading.RLock()
Operation = Literal['param', 'enable', 'model', 'clear', 'move', 'copy_block', 'tempo', 'snapshot', 'snapshot_name']


class Profile(NamedTuple):
    name: str
    pid: str
    presets: int
    snapshots: int


STOMP = Profile('HX Stomp', '0x4246', 126, 3)
XL = Profile('HX Stomp XL', '0x4253', 128, 4)
PROFILES = (STOMP, XL)


class LiveError(RuntimeError):
    def __init__(self, message, evidence=None):
        super().__init__(message)
        self.evidence = evidence or {}

    def __str__(self):
        detail = self.evidence.get('stderr', '')
        backup = self.evidence.get('pre_write_backup', '')
        return super().__str__() + (f' Details: {detail[-2000:]}' if detail else '') + (f' Backup: {backup}' if backup else '')


class StaleRevision(LiveError):
    pass


def _text(value, label='text', maximum=512, allow_leading_dash=False):
    if not isinstance(value, str) or not value or len(value) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError(f'{label} must be nonempty text without control characters (max {maximum})')
    if value.startswith('-') and not allow_leading_dash:
        raise ValueError(f'{label} cannot begin with a dash')
    return value


def _revision(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', value):
        raise ValueError('expected_revision must be a raw preset SHA256 from read_live')
    return value.lower()


def _integer(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{label} must be an integer in {low}..{high}')
    return str(value)


def _number(value, label, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f'{label} must be a finite number')
    if low is not None and not low <= value <= high:
        raise ValueError(f'{label} must be in {low}..{high}')
    return str(value)


def _value(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _number(value, 'value')
    text = _text(value, 'value', 128, allow_leading_dash=True)
    try:
        numeric = float(text)
    except ValueError:
        # Named enum values are accepted by TonePush's catalog parser.
        return text
    if not math.isfinite(numeric):
        raise ValueError('value must be finite')
    return text


def _quote(value):
    # TonePush's batch parser has literal backslashes and adjacent quote segments.
    return '"' + str(value).replace('"', '"\'"\'"') + '"'


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')


@contextmanager
def _serialized():
    with _LOCK:
        BACKUPS.mkdir(parents=True, exist_ok=True)
        with (BACKUPS / '.lock').open('a+b') as lock:
            lock.seek(0, 2)
            if not lock.tell():
                lock.write(b'0')
                lock.flush()
            lock.seek(0)
            if os.name == 'nt':
                import msvcrt
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise LiveError('Another live operation holds the adapter lock') from exc
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield _assert_device()
            finally:
                lock.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _run(args, *, input_text=None, mutation=False):
    if os.environ.get('HX_USB_BACKEND', 'persistent') == 'legacy':
        return _run_legacy(args, input_text=input_text, mutation=mutation)
    import session_transport
    try:
        return session_transport.run(args, input_text=input_text, mutation=mutation)
    except session_transport.TransportError as error:
        raise LiveError(str(error), error.evidence) from error


def _run_legacy(args, *, input_text=None, mutation=False):
    if not EXE.is_file():
        raise LiveError(f'Pinned TonePush executable missing: {EXE}')
    env = os.environ.copy()
    env['HX_EDIT_RESOURCES'] = str(RESOURCES)
    argv = [str(EXE), *args]
    evidence = {'argv': argv, 'stdin': input_text, 'mutation_requested': mutation}
    attempts = []
    for attempt in range(2):
        try:
            completed = subprocess.run(argv, input=input_text, capture_output=True, text=True,
                                       encoding='utf-8', errors='replace', timeout=TIMEOUT,
                                       env=env, shell=False, cwd=str(ROOT))
        except subprocess.TimeoutExpired as exc:
            def decoded(value):
                return value.decode('utf-8', 'replace') if isinstance(value, bytes) else (value or '')
            current = {'timeout':True, 'stdout':decoded(exc.stdout), 'stderr':decoded(exc.stderr)}
            attempts.append(current)
            evidence.update(current, attempts=attempts,
                            device_state='unknown' if mutation else 'not modified by this command')
            raise LiveError('TonePush timed out; the timed-out command was not retried. Device state is uncertain.' if mutation
                            else 'TonePush read timed out; the timed-out command was not retried.', evidence) from exc
        except OSError as exc:
            current = {'error':str(exc), 'command_started':False}
            attempts.append(current)
            evidence.update(current, attempts=attempts)
            raise LiveError('Could not start TonePush', evidence) from exc
        current = {'returncode':completed.returncode, 'stdout':completed.stdout, 'stderr':completed.stderr}
        unopened = _claim_failed_before_command(completed)
        current['command_started'] = False if unopened else None
        attempts.append(current)
        evidence.update(current, attempts=attempts)
        if completed.returncode == 0:
            return evidence
        if unopened and attempt == 0:
            current['retry_reason'] = 'Exact WinUSB access-denied error in open_session before command dispatch; one fresh process permitted.'
            continue
        evidence['device_state'] = ('requested command never started' if unopened else
                                    'unknown; operation may have partially applied' if mutation else 'not modified by this command')
        raise LiveError('TonePush failed before command dispatch; the single fresh-process retry was exhausted.' if unopened else
                        'TonePush command failed and was not retried.' + (' Device may have partially changed.' if mutation else ''), evidence)


def _claim_failed_before_command(completed):
    """Recognize only the pinned CLI's pre-dispatch Windows claim failure.

    v0.13.0 main.rs: on_device calls open_session()? before run_on; run_batch
    likewise opens before entering its command loop. open_session adds the exact
    `opening the device` context. Empty stdout alone would NOT prove this phase.
    A timeout, arbitrary USB error, or error emitted from a batch line is never
    classified as safe. Handshake may have run; the requested edit has not.
    """
    prefix = ('Error: opening the device\n\nCaused by:\n'
              '    could not claim interface 0 (failed to open device (error 5)).')
    stderr = completed.stderr.replace('\r\n','\n').strip()
    return completed.returncode != 0 and not completed.stdout.strip() and (stderr == prefix or stderr.startswith(prefix+'\n'))


def _assert_device():
    evidence = _run(['list'])
    devices = re.findall(r'^(.+?) \(pid (0x[0-9a-fA-F]+)\) serial (.+?) - (\d+) presets\s*$',
                         evidence['stdout'], re.MULTILINE)
    if len(devices) == 1:
        name, pid, _, count = devices[0]
        for profile in PROFILES:
            if (name, pid.lower(), int(count)) == profile[:3]:
                return profile
    raise LiveError('Connect exactly one HX Stomp or HX Stomp XL with a matching PID and preset count.', evidence)


def _capture(profile):
    directory = BACKUPS / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex)
    directory.mkdir()
    before, after, exported = directory/'preset.hxpreset', directory/'after.hxpreset', directory/'export.json'
    commands = [['info'], ['chain'], ['backup', str(before)], ['export', str(exported)], ['backup', str(after)], ['chain']]
    script = '\n'.join(' '.join(_quote(part) for part in command) for command in commands) + '\n'
    try:
        evidence = _run(['batch'], input_text=script)
        _json(directory/'capture-evidence.json', evidence)
        if not before.is_file() or not after.is_file() or not before.stat().st_size:
            raise LiveError('Raw backup was not produced; refusing to authorize a write', evidence)
        raw_sha256 = _hash(before)
        if raw_sha256 != _hash(after):
            raise LiveError('Preset changed during capture. Read again after leaving the pedal unchanged.',
                            {'backup_path':str(before), 'before_raw_sha256':raw_sha256, 'after_raw_sha256':_hash(after), 'capture':evidence})
        headings = list(re.finditer(r'^\d{2,}[A-Z] [^\r\n]+$', evidence['stdout'], re.MULTILINE))
        if len(headings) != 2 or headings[0].group() != headings[1].group():
            raise LiveError('Preset identity changed or was unavailable during capture; no write authorized.', evidence)
        identity_text = evidence['stdout'][:headings[0].start()].strip()
        preset_identity = headings[0].group().strip()
        chain_text = evidence['stdout'][headings[1].start():].strip()
        revision = hashlib.sha256((raw_sha256 + '\n' + identity_text + '\n' + preset_identity).encode('utf-8')).hexdigest()
        document = json.loads(exported.read_text(encoding='utf-8'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        if not isinstance(document, dict) or not isinstance(document.get('blocks'), list):
            raise ValueError('Export does not contain a blocks array')
        if not identity_text.startswith(f'{profile.name} ({profile.presets} presets)'):
            raise LiveError('Unknown device identity during capture', evidence)
        manifest = {'device_pid':profile.pid, 'schema':'hx-stomp-mcp-live-backup-v1', 'revision':revision, 'raw_sha256':raw_sha256,
                    'backup_path':str(before.resolve()), 'created_utc':datetime.now(timezone.utc).isoformat()}
        _json(directory/'manifest.json', manifest)
        return {'revision':revision, 'raw_sha256':raw_sha256, 'preset_identity':preset_identity,
                'backup_path':str(before.resolve()), 'export':document,
                'identity_text':identity_text, 'chain_text':chain_text, 'evidence':evidence,
                'notes':['Export parameters are formatted display values; revision binds raw backup digest and device/preset identity.',
                         'Revision check is not atomic with front-panel changes or other editor sessions.']}
    except LiveError as exc:
        _json(directory/'failure.json', {'message':str(exc), 'evidence':exc.evidence})
        raise
    except (OSError, ValueError) as exc:
        error = LiveError(f'Capture could not be validated: {exc}', {'directory':str(directory)})
        _json(directory/'failure.json', {'message':str(error), 'evidence':error.evidence})
        raise error from exc


def read_live() -> dict:
    """Capture coherent live state and retain raw bytes; does not change presets."""
    with _serialized() as profile:
        return _capture(profile)


def _guard(expected_revision, profile):
    current = _capture(profile)
    if current['revision'] != expected_revision:
        raise StaleRevision('Live preset changed since it was read; no mutation was sent.',
                            {'expected_revision':expected_revision, 'current':current})
    return current


def _apply(args, expected_revision, profile):
    before = _guard(expected_revision, profile)
    directory = Path(before['backup_path']).parent
    try:
        result = _run(args, mutation=True)
        _json(directory/'mutation-evidence.json', result)
    except LiveError as exc:
        exc.evidence['pre_write_backup'] = before['backup_path']
        exc.evidence['pre_write_revision'] = before['revision']
        _json(directory/'mutation-failure.json', {'message':str(exc), 'evidence':exc.evidence})
        raise
    try:
        after = _capture(profile)
    except LiveError as exc:
        raise LiveError('Command succeeded but read-back failed; device state is uncertain. No retry or rollback was attempted.',
                        {'command':result,'readback_failure':exc.evidence,'pre_write_backup':before['backup_path']}) from exc
    return {'command_succeeded':True, 'before_revision':before['revision'], 'pre_write_backup':before['backup_path'],
            'after':after, 'evidence':result, 'persisted':args[0]=='save',
            'note':'Read-back captured; compare the requested field with after.export. Command success alone is not semantic verification.'}


def edit_live(operation: Operation, expected_revision: str, **kwargs) -> dict:
    """Edit the current buffer. Block positions are one-based from read_live/chain."""
    expected_revision = _revision(expected_revision)
    fields = {'param':{'block','param','value'},'enable':{'block','enabled'},'model':{'block','model'},
              'clear':{'block'},'move':{'source','destination'},'copy_block':{'source','destination'},
              'tempo':{'bpm'},'snapshot':{'number'},'snapshot_name':{'number','name'}}
    if operation not in fields or set(kwargs) != fields[operation]:
        raise ValueError('Unknown operation or incorrect argument fields')
    block = lambda key='block': _integer(kwargs[key], key, 1, 64)
    if operation == 'param':
        param = str(kwargs['param']) if type(kwargs['param']) is int and kwargs['param'] >= 0 else _text(kwargs['param'],'param')
        args = ['set','--',block(),param,_value(kwargs['value'])]
    elif operation == 'enable':
        if type(kwargs['enabled']) is not bool:
            raise ValueError('enabled must be boolean')
        args = ['enable',block(),'on' if kwargs['enabled'] else 'off']
    elif operation == 'model':
        args = ['model',block(),_text(kwargs['model'],'model')]
    elif operation == 'clear':
        args = ['clear',block()]
    elif operation in ('move','copy_block'):
        args = [operation.replace('_','-'),block('source'),block('destination')]
    elif operation == 'tempo':
        args = ['tempo',_number(kwargs['bpm'],'bpm',40,240)]
    else:
        number = _integer(kwargs['number'], 'snapshot', 1, max(p.snapshots for p in PROFILES))
        args = ['snapshot', number] if operation == 'snapshot' else [
            'snapshot-name', number, _text(kwargs['name'], 'name', 16)]
    with _serialized() as profile:
        if operation in ('snapshot', 'snapshot_name'):
            _integer(kwargs['number'], 'snapshot', 1, profile.snapshots)
        return _apply(args, expected_revision, profile)


def save_live(expected_revision: str) -> dict:
    """Explicitly persist the current buffer to its currently loaded preset slot."""
    expected_revision = _revision(expected_revision)
    with _serialized() as profile:
        return _apply(['save'], expected_revision, profile)


def restore_live(backup_path: str, expected_revision: str) -> dict:
    """Restore only an unmodified raw backup previously generated by this adapter."""
    expected_revision = _revision(expected_revision)
    path = Path(_text(backup_path,'backup_path',4096)).resolve(strict=True)
    root = BACKUPS.resolve()
    if not path.is_relative_to(root) or path.name != 'preset.hxpreset':
        raise ValueError('Restore is restricted to generated live backup files')
    manifest_path = path.parent/'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('schema') != 'hx-stomp-mcp-live-backup-v1' or manifest.get('backup_path') != str(path) or manifest.get('raw_sha256') != _hash(path):
        raise ValueError('Backup provenance or digest does not match its manifest')
    with _serialized() as profile:
        # Before device profiles, only XL units could produce these manifests.
        if manifest.get('device_pid', XL.pid) != profile.pid:
            raise ValueError('Backup and connected device models differ')
        return _apply(['restore',str(path)], expected_revision, profile)


def import_live(path: str, expected_revision: str, dry_run: bool = True) -> dict:
    """Preview or apply a local .hlx file; application changes the current buffer only."""
    expected_revision = _revision(expected_revision)
    if type(dry_run) is not bool:
        raise ValueError('dry_run must be boolean')
    source = Path(_text(path,'path',4096)).resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != '.hlx' or source.stat().st_size > 16*1024*1024:
        raise ValueError('Expected a local .hlx file no larger than 16 MiB')
    document = json.loads(source.read_text(encoding='utf-8-sig'), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    if not isinstance(document, dict) or not isinstance(document.get('data',{}).get('tone'),dict):
        raise ValueError('Missing .hlx data.tone object')
    with _serialized() as profile:
        if not dry_run:
            return _apply(['import',str(source)], expected_revision, profile)
        before = _guard(expected_revision, profile)
        result = _run(['import',str(source),'--dry-run'])
        return {'dry_run':True, 'preview':result['stdout'], 'revision':before['revision'],
                'backup_path':before['backup_path'], 'evidence':result,
                'note':'CLI dry run previews the file offline; hardware fit is not guaranteed.'}


def list_live_presets(setlist: int = 0) -> dict:
    """Read preset names without selecting or changing a preset."""
    value = _integer(setlist,'setlist',0,0)
    with _serialized():
        result = _run(['presets','--setlist',value])
        return {'setlist':setlist,'presets_text':result['stdout'],'evidence':result}
