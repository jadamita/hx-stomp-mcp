import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import server


class ServerTests(unittest.TestCase):
    def test_midi_dry_run_never_loads_backend(self):
        with patch.object(server, 'midi', side_effect=AssertionError('Hardware touched')):
            self.assertEqual(server.select_preset('fake', 125, 16)['bytes'], [[207, 125]])
            self.assertEqual(server.select_snapshot('fake', 3)['bytes'], [[176, 69, 2]])
            self.assertFalse(server.send_assigned_cc('fake', 20, 127)['sent'])

    def test_model_specific_midi_limits(self):
        for port, count, snapshots in [('Line 6 HX Stomp 1', 126, 3), ('HX Stomp XL', 128, 4)]:
            self.assertEqual(server.select_preset(port, count - 1)['bytes'], [[192, count - 1]])
            self.assertEqual(server.select_snapshot(port, snapshots)['bytes'], [[176, 69, snapshots - 1]])
            with self.assertRaises(ValueError):
                server.select_preset(port, count)
            with self.assertRaises(ValueError):
                server.select_snapshot(port, snapshots + 1)

    def test_bad_midi_ranges(self):
        for fn, args in [(server.select_preset, ('fake',128)),
                         (server.select_snapshot, ('fake',0)),
                         (server.select_snapshot, ('fake',1,17)),
                         (server.send_assigned_cc, ('fake',120,0))]:
            with self.assertRaises(ValueError):
                fn(*args)

    def test_preset_edit_bounds_and_no_overwrite(self):
        mocked = patch.object(server, 'models', return_value={
            'HD2_DelayDuckedDelay': {'params':[{'symbolicID':'Feedback','min':0.0,'max':1.0}]}})
        mocked.start()
        self.addCleanup(mocked.stop)
        with tempfile.TemporaryDirectory() as directory:
            src, dst = Path(directory)/'in.hlx', Path(directory)/'out.hlx'
            original = {'data': {'tone': {'dsp0': {'block0': {
                '@model':'HD2_DelayDuckedDelay', 'Feedback':0.375}},
                'snapshot0': {'sentinel':123}}}}
            src.write_text(json.dumps(original), encoding='utf-8')
            with self.assertRaises(ValueError):
                server.edit_preset_parameter(str(src),str(dst),'dsp0','block0','Feedback',2.0)
            self.assertFalse(dst.exists())
            server.edit_preset_parameter(str(src),str(dst),'dsp0','block0','Feedback',0.5)
            result = json.loads(dst.read_text())
            self.assertEqual(result['data']['tone']['dsp0']['block0']['Feedback'],0.5)
            self.assertEqual(result['data']['tone']['snapshot0'], {'sentinel':123})
            self.assertEqual(json.loads(src.read_text()),original)
            with self.assertRaises(FileExistsError):
                server.edit_preset_parameter(str(src),str(dst),'dsp0','block0','Feedback',0.4)

    @unittest.skipUnless((server.RES / 'delay.models').is_file(), 'HX Edit resources not installed')
    def test_installed_catalog(self):
        self.assertIn('HD2_DelayDuckedDelay',server.models())
        self.assertTrue(server.search_models('Ducked Delay'))


if __name__ == '__main__':
    unittest.main()
