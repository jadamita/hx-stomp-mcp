"""HX Stomp MCP: offline preset/model tools and documented MIDI control."""
import json
import math
import re
import os
from pathlib import Path
from typing import Literal
from mcp.server.fastmcp import FastMCP
import live

RES = Path(os.environ.get('HX_EDIT_RES', r'C:\Program Files (x86)\Line6\HX Edit\res'))
mcp = FastMCP('hx-stomp', instructions='Use read_live_preset before live edits and pass its revision to each mutation. Live edits change the audible edit buffer, with automatic local backups; save_live_preset explicitly commits to pedal storage. Keep HX Edit closed during USB operations and avoid front-panel changes during a call. Live block positions are returned by read_live_preset and are NOT .hlx block indexes. Parameter values use HX Edit display units. MIDI defaults to dry run and existing CC assignments are required.')


def models():
    result = {}
    for path in sorted(RES.glob('*.models')):
        for model in json.loads(path.read_text(encoding='utf-8-sig')):
            if isinstance(model, dict) and 'symbolicID' in model:
                result[model['symbolicID']] = model
    if not result:
        raise ValueError(f'No model definitions found at {RES}')
    return result


def read_preset(path):
    p = Path(path).resolve(strict=True)
    if p.suffix.lower() != '.hlx':
        raise ValueError('Expected an .hlx preset')
    value = json.loads(p.read_text(encoding='utf-8-sig'))
    if not isinstance(value.get('data', {}).get('tone'), dict):
        raise ValueError('Missing data.tone preset object')
    return value


@mcp.tool()
def capabilities() -> dict:
    """Report implemented features and hardware limitations."""
    return {'offline': ['search_models', 'model_parameters', 'inspect_preset', 'edit_preset_parameter'],
            'midi': ['list_midi_ports', 'select_preset', 'select_snapshot', 'send_assigned_cc'],
            'device_profiles': [profile._asdict() for profile in live.PROFILES],
            'live_preset_read': True, 'live_usb_parameter_edit': True,
            'live_tools': ['read_live_preset', 'edit_live_preset', 'save_live_preset',
                           'restore_live_backup', 'import_live_preset', 'list_device_presets', 'close_usb_session'],
            'hardware_validation': 'Representative tests passed for all exposed edit operations on HX Stomp XL firmware 3.80; see README.md for the validation summary. This does not cover every model, preset or firmware.',
            'transport': 'Persistent USB session built from TonePush 0.13.0', 'resource_directory': str(RES)}


@mcp.tool()
def read_live_preset() -> dict:
    """Read the pedal's current preset, named blocks/parameters, and snapshots. Creates a lossless backup and returns the revision required for edits. Keep HX Edit closed."""
    return live.read_live()


@mcp.tool()
def edit_live_preset(operation: Literal['param','enable','model','clear','move','copy_block','tempo','snapshot','snapshot_name'],
                     expected_revision: str, block: int | None = None,
                     param: str | None = None, value: str | None = None,
                     enabled: bool | None = None, model: str | None = None,
                     source: int | None = None, destination: int | None = None,
                     bpm: float | None = None, number: int | None = None,
                     name: str | None = None) -> dict:
    """Edit the LIVE buffer, backup first, then read it back; does not save to flash. param: block,param,value (display units, e.g. Mix='39'); enable: block,enabled; model: block,model name; clear: block; move/copy_block: source,destination (move swaps the two positions); tempo: bpm; snapshot: number; snapshot_name: number,name. Use block positions and revision from read_live_preset. Returns the new state under after."""
    options = dict(block=block, param=param, value=value, enabled=enabled, model=model,
                   source=source, destination=destination, bpm=bpm, number=number, name=name)
    return live.edit_live(operation, expected_revision, **{k:v for k,v in options.items() if v is not None})


@mcp.tool()
def save_live_preset(expected_revision: str) -> dict:
    """Explicitly commit the current edit buffer to the current preset slot on the pedal. Backs up first. Call only when the user asks to save; this is a persistent write."""
    return live.save_live(expected_revision)


@mcp.tool()
def restore_live_backup(backup_path: str, expected_revision: str) -> dict:
    """Restore an automatically generated lossless .hxpreset backup into the live edit buffer. Does not save to flash. Requires current revision, and backs up current buffer first."""
    return live.restore_live(backup_path, expected_revision)


@mcp.tool()
def import_live_preset(path: str, expected_revision: str, dry_run: bool = True) -> dict:
    """Preview or apply a local .hlx to the current live preset. Defaults to preview; application backs up first and does not save to flash. A representative import was verified on this pedal; model compatibility and DSP limits still apply."""
    return live.import_live(path, expected_revision, dry_run)


@mcp.tool()
def list_device_presets(setlist: int = 0) -> dict:
    """Read preset names from the pedal without switching the active preset."""
    return live.list_live_presets(setlist)


@mcp.tool()
def close_usb_session() -> dict:
    """Release the persistent USB connection so HX Edit or another client can connect. The next live tool opens a new session. Does not save or discard preset edits."""
    import session_transport
    with live._LOCK:
        session_transport.close_session()
    return {'closed':True, 'preset_modified':False}


@mcp.tool()
def search_models(query: str = '', limit: int = 30) -> list[dict]:
    """Search installed HX Edit model definitions. Availability on a given pedal is not guaranteed."""
    if not 1 <= limit <= 100:
        raise ValueError('limit must be 1..100')
    return [{'id': k, 'name': v.get('name', k), 'category': v.get('category')}
            for k, v in models().items() if query.casefold() in (k + ' ' + v.get('name', '')).casefold()][:limit]


@mcp.tool()
def model_parameters(model_id: str) -> dict:
    """Return original model metadata, including units, ranges, and defaults."""
    return models()[model_id]


@mcp.tool()
def inspect_preset(path: str) -> dict:
    """Read an existing local .hlx file. Does not query hardware."""
    return read_preset(path)


@mcp.tool()
def edit_preset_parameter(source: str, destination: str, dsp: str, block: str,
                          parameter: str, value: float) -> dict:
    """Edit an existing numeric block parameter into a NEW .hlx file; never overwrites. Values use the model's stored units, not display units. Snapshot overrides are preserved."""
    preset = read_preset(source)
    if dsp not in ('dsp0', 'dsp1') or not block.startswith('block') or not block[5:].isdigit():
        raise ValueError('Expected dsp0/dsp1 and blockN')
    target = preset['data']['tone'][dsp][block]
    model = models()[target['@model']]
    definition = next((p for p in model.get('params', []) if p.get('symbolicID') == parameter), None)
    if definition is None or parameter not in target:
        raise ValueError('Parameter must exist in both model definition and preset block')
    old = target[parameter]
    if isinstance(old, bool) or not isinstance(old, (int, float)):
        raise ValueError('Only numeric parameters are supported')
    if not math.isfinite(value):
        raise ValueError('Value must be finite')
    stereo = target.get('@stereo')
    # If block stereo mode is absent/unknown, use the intersection of both ranges.
    mins = [definition[k] for k in ('min', 'min_stereo') if k in definition]
    maxs = [definition[k] for k in ('max', 'max_stereo') if k in definition]
    low = definition.get('min_stereo', definition.get('min')) if stereo is True else (max(mins) if mins else None)
    high = definition.get('max_stereo', definition.get('max')) if stereo is True else (min(maxs) if maxs else None)
    if low is None or high is None or not low <= value <= high:
        raise ValueError(f'Value outside verified bounds {low}..{high}')
    if isinstance(old, int) and not float(value).is_integer():
        raise ValueError('Existing parameter requires an integer')
    target[parameter] = int(value) if isinstance(old, int) else value
    dest = Path(destination).resolve()
    if dest.suffix.lower() != '.hlx':
        raise ValueError('Destination must end in .hlx')
    serialized = json.dumps(preset, indent=2, allow_nan=False) + '\n'
    with dest.open('x', encoding='utf-8') as output:
        output.write(serialized)
    return {'path': str(dest), 'previous': old, 'value': target[parameter], 'sent_to_pedal': False,
            'note': 'Snapshot overrides are unchanged; import compatibility has not been hardware tested.'}


def midi():
    import mido
    mido.set_backend('mido.backends.rtmidi')
    return mido


@mcp.tool()
def list_midi_ports() -> dict:
    """Enumerate MIDI ports without sending messages."""
    backend = midi()
    return {'inputs': backend.get_input_names(), 'outputs': backend.get_output_names()}


def dispatch(port, channel, messages, dry_run):
    if not 1 <= channel <= 16:
        raise ValueError('MIDI channel must be 1..16')
    if not port.strip():
        raise ValueError('An explicit output port is required')
    wire = [[status | (channel - 1), *data] for status, *data in messages]
    result = {'port': port, 'channel': channel, 'bytes': wire, 'dry_run': dry_run,
              'sent': False, 'device_acknowledged': False}
    if not dry_run:
        backend = midi()
        if port not in backend.get_output_names():
            raise ValueError('Exact output port was not found; call list_midi_ports')
        with backend.open_output(port) as output:
            for message in wire:
                output.send(backend.Message.from_bytes(message))
        result['sent'] = True
    return result


def _midi_profile(port: str):
    # A MIDI port may be unrelated to the USB editor. Preserve XL support
    # on generic MIDI interfaces and recognize named Line 6 ports directly.
    if re.search(r'\bHX Stomp(?!\s*XL)\b', port, re.IGNORECASE):
        return live.STOMP
    return live.XL


@mcp.tool()
def select_preset(port: str, preset_number: int, channel: int = 1, dry_run: bool = True) -> dict:
    """Send a zero-based MIDI PC. Stomp 0..125, XL 0..127. May discard unsaved edits."""
    profile = _midi_profile(port)
    if not 0 <= preset_number < profile.presets:
        raise ValueError(f'{profile.name} preset number must be 0..{profile.presets - 1}')
    return dispatch(port, channel, [[0xC0, preset_number]], dry_run)


@mcp.tool()
def select_snapshot(port: str, snapshot: int, channel: int = 1, dry_run: bool = True) -> dict:
    """Select a snapshot using CC69. Stomp 1..3, XL 1..4."""
    profile = _midi_profile(port)
    if not 1 <= snapshot <= profile.snapshots:
        raise ValueError(f'{profile.name} snapshot must be 1..{profile.snapshots}')
    return dispatch(port, channel, [[0xB0, 69, snapshot - 1]], dry_run)


@mcp.tool()
def send_assigned_cc(port: str, controller: int, value: int, channel: int = 1, dry_run: bool = True) -> dict:
    """Send a user-specified MIDI CC (0..119). For effect bypass/parameters, a matching assignment must already exist. This tool neither creates nor verifies that assignment. Reserved CCs can trigger other pedal functions."""
    if not 0 <= controller <= 119 or not 0 <= value <= 127:
        raise ValueError('Expected controller 0..119 and value 0..127')
    return dispatch(port, channel, [[0xB0, controller, value]], dry_run)


if __name__ == '__main__':
    mcp.run(transport='stdio')
