import json
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import live


class LiveTests(unittest.TestCase):
    CLAIM_ERROR = ('Error: opening the device\n\nCaused by:\n'
                   '    could not claim interface 0 (failed to open device (error 5)).\n'
                   '    If HX Edit is running, quit it - it holds the interface exclusively.\n')
    def setUp(self):
        backend = patch.dict(live.os.environ, {'HX_USB_BACKEND':'legacy'})
        backend.start()
        self.addCleanup(backend.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.exe = self.root/'tonepush.exe'
        self.exe.touch()
        self.calls = []
        self.raw = b'raw preset bytes'
        self.identity = '01A Test Preset   120.0 BPM'
        self.fail_backup = False
        self.fail_write = False
        self.timeout_write = False
        self.change_capture = False
        self.devices = 'HX Stomp XL (pid 0x4253) serial 4294967295 - 128 presets\n'
        for name, value in [('EXE',self.exe),('BACKUPS',self.root/'backups')]:
            p = patch.object(live,name,value)
            p.start()
            self.addCleanup(p.stop)
        p=patch.object(live.subprocess,'run',side_effect=self.fake_run)
        p.start()
        self.addCleanup(p.stop)

    def fake_run(self, argv, **kwargs):
        self.calls.append((argv,kwargs))
        self.assertFalse(kwargs['shell'])
        if argv[1] == 'list':
            return subprocess.CompletedProcess(argv,0,self.devices,'')
        if argv[1] != 'batch':
            if self.timeout_write:
                raise subprocess.TimeoutExpired(argv,60,output='partial')
            if self.fail_write:
                return subprocess.CompletedProcess(argv,1,'partial','write failed')
            self.raw += b' changed'
            return subprocess.CompletedProcess(argv,0,'done','')
        output = []
        backup_count = 0
        for line in kwargs['input'].splitlines():
            # Paths in the fake environment have no embedded quotes/backslashes.
            cmd = shlex.split(line)
            if cmd[0] == 'backup':
                backup_count += 1
                if not self.fail_backup:
                    Path(cmd[1]).write_bytes(self.raw + (b' changed' if self.change_capture and backup_count == 2 else b''))
                output.append('wrote '+cmd[1])
            elif cmd[0] == 'export':
                Path(cmd[1]).write_text(json.dumps({'blocks':[{'position':2,'params':{'Mix':'100%'}}]}))
                output.append('wrote '+cmd[1])
            elif cmd[0] == 'info':
                if '0x4246' in self.devices:
                    output.append('HX Stomp (126 presets)\ndevice id: 0x00210006\nfirmware: 3.80')
                    continue
                output.append('HX Stomp XL (128 presets)\ndevice id: 0x0021000b\nfirmware: 3.80')
            elif cmd[0] == 'chain':
                output.append(self.identity+'\n 2. UK Wah846 (bypassed)\n      Mix 100%')
        return subprocess.CompletedProcess(argv,1 if self.fail_backup else 0,'\n'.join(output)+'\n','backup failed' if self.fail_backup else '')

    def test_stale_revision_never_sends_mutation(self):
        state=live.read_live()
        self.raw=b'front panel changed it'
        with self.assertRaises(live.StaleRevision):
            live.edit_live('param',state['revision'],block=2,param='Mix',value=99)
        self.assertTrue(all(c[0][1] in ('batch','list') for c in self.calls))

    def test_identical_preset_different_slot_is_stale(self):
        state=live.read_live()
        self.identity='02A Test Preset   120.0 BPM'
        with self.assertRaises(live.StaleRevision):
            live.save_live(state['revision'])
        self.assertTrue(all(c[0][1] in ('batch','list') for c in self.calls))

    def test_backup_failure_stops_write(self):
        state=live.read_live()
        self.fail_backup=True
        with self.assertRaises(live.LiveError):
            live.save_live(state['revision'])
        self.assertTrue(all(c[0][1] in ('batch','list') for c in self.calls))

    def test_failed_mutation_no_readback_or_retry(self):
        state=live.read_live()
        self.fail_write=True
        with self.assertRaises(live.LiveError) as failure:
            live.edit_live('enable',state['revision'],block=2,enabled=True)
        self.assertEqual(self.calls[-1][0][1:],['enable','2','on'])
        self.assertEqual(len(self.calls),5)
        self.assertIn('pre_write_backup',failure.exception.evidence)

    def test_timeout_mutation_no_retry(self):
        state=live.read_live()
        self.timeout_write=True
        with self.assertRaises(live.LiveError) as failure:
            live.save_live(state['revision'])
        self.assertEqual(len(self.calls),5)
        self.assertTrue(failure.exception.evidence['timeout'])

    def test_success_retains_original_backup_and_readback(self):
        state=live.read_live()
        result=live.edit_live('param',state['revision'],block=2,param='Mix',value=99)
        self.assertEqual(Path(result['pre_write_backup']).read_bytes(),b'raw preset bytes')
        self.assertNotEqual(result['after']['revision'],state['revision'])
        self.assertEqual(self.calls[4][0][1:],['set','--','2','Mix','99'])

    def test_negative_values_are_positionals(self):
        state=live.read_live()
        live.edit_live('param',state['revision'],block=2,param='Level',value='-3.5')
        self.assertEqual(self.calls[4][0][1:],['set','--','2','Level','-3.5'])

    def test_stomp_snapshot_limits(self):
        self.devices = 'HX Stomp (pid 0x4246) serial    TEST - 126 presets\n'
        revision = live.read_live()['revision']
        for op, kwargs in [('snapshot', {}), ('snapshot_name', {'name': 'Test'})]:
            with self.assertRaises(ValueError):
                live.edit_live(op, revision, number=4, **kwargs)
        self.assertEqual(self.raw, b'raw preset bytes')
        live.edit_live('snapshot', revision, number=3)

    def test_xl_fourth_snapshot(self):
        live.edit_live('snapshot_name', live.read_live()['revision'], number=4, name='Fourth')

    def test_mismatched_identity_is_rejected(self):
        for name, count in [('HX Stomp XL', 126), ('HX Stomp', 128)]:
            self.devices = f'{name} (pid 0x4246) serial TEST - {count} presets\n'
            with self.assertRaises(live.LiveError):
                live.read_live()

    def test_cross_model_restore_is_rejected(self):
        backup = live.read_live()['backup_path']
        self.devices = 'HX Stomp (pid 0x4246) serial TEST - 126 presets\n'
        with self.assertRaises(ValueError):
            live.restore_live(backup, live.read_live()['revision'])
        self.assertEqual(self.raw, b'raw preset bytes')

    def test_multiple_devices_refused(self):
        self.devices += 'Helix Floor (pid 0x4248) serial other - 128 presets\n'
        with self.assertRaises(live.LiveError):
            live.read_live()
        self.assertEqual(len(self.calls),1)

    def test_changed_capture_rejected(self):
        self.change_capture=True
        with self.assertRaises(live.LiveError):
            live.read_live()

    def test_invalid_arguments_touch_no_hardware(self):
        for kwargs in ({'block':2,'param':'Mix\nsave','value':1},
                       {'block':2,'param':'Mix','value':float('nan')},
                       {'block':2,'param':'Mix','value':'inf'},
                       {'block':0,'param':'Mix','value':1}):
            with self.assertRaises(ValueError):
                live.edit_live('param','a'*64,**kwargs)
        self.assertFalse(self.calls)

    def test_restore_refuses_foreign_backup(self):
        foreign=self.root/'foreign.hxpreset'
        foreign.write_bytes(b'file')
        with self.assertRaises(ValueError):
            live.restore_live(str(foreign),'a'*64)
        self.assertFalse(self.calls)

    def test_exact_predispatch_claim_error_retries_once_and_retains_both_attempts(self):
        failed=subprocess.CompletedProcess([],1,'',self.CLAIM_ERROR)
        success=subprocess.CompletedProcess([],0,'block 2 engaged','')
        with patch.object(live.subprocess,'run',side_effect=[failed,success]) as run:
            evidence=live._run(['enable','2','on'],mutation=True)
        self.assertEqual(run.call_count,2)
        self.assertEqual(len(evidence['attempts']),2)
        self.assertFalse(evidence['attempts'][0]['command_started'])
        self.assertIn('retry_reason',evidence['attempts'][0])
        self.assertEqual(evidence['attempts'][1]['returncode'],0)

    def test_claim_retry_is_bounded(self):
        failed=subprocess.CompletedProcess([],1,'',self.CLAIM_ERROR)
        with patch.object(live.subprocess,'run',side_effect=[failed,failed]) as run:
            with self.assertRaises(live.LiveError) as caught:
                live._run(['save'],mutation=True)
        self.assertEqual(run.call_count,2)
        self.assertEqual(len(caught.exception.evidence['attempts']),2)
        self.assertEqual(caught.exception.evidence['device_state'],'requested command never started')

    def test_claim_like_errors_after_dispatch_are_not_retried(self):
        for stdout,stderr in [('partial output',self.CLAIM_ERROR),
                              ('','line 2: save: '+self.CLAIM_ERROR),
                              ('',self.CLAIM_ERROR.replace('error 5','error 6')),
                              ('','Error: usb error: transfer timed out')]:
            with self.subTest(stdout=stdout,stderr=stderr):
                with patch.object(live.subprocess,'run',return_value=subprocess.CompletedProcess([],1,stdout,stderr)) as run:
                    with self.assertRaises(live.LiveError):
                        live._run(['save'],mutation=True)
                self.assertEqual(run.call_count,1)

    def test_timeout_after_safe_open_retry_is_not_retried(self):
        failed=subprocess.CompletedProcess([],1,'',self.CLAIM_ERROR)
        with patch.object(live.subprocess,'run',side_effect=[failed,subprocess.TimeoutExpired([],60)]) as run:
            with self.assertRaises(live.LiveError) as caught:
                live._run(['save'],mutation=True)
        self.assertEqual(run.call_count,2)
        self.assertEqual(len(caught.exception.evidence['attempts']),2)
        self.assertEqual(caught.exception.evidence['device_state'],'unknown')


if __name__=='__main__':
    unittest.main()
