import json
import queue
import subprocess
import time
import unittest
from unittest.mock import MagicMock, patch
import session_transport as st


class SessionTransportTests(unittest.TestCase):
    def tearDown(self):
        st._client=None

    def test_matching_response_captures_normal_output(self):
        client=st._Client()
        client.events.put(('line','a preset line\n'))
        client.events.put(('line',st.MARKER+json.dumps({'id':'abc','ok':True,'session_usable':True})+'\n'))
        output,result=client._receive('abc',time.monotonic()+1)
        self.assertEqual(output,'a preset line\n')
        self.assertTrue(result['ok'])

    def test_idle_failure_is_not_a_successful_response(self):
        client=st._Client()
        client.events.put(('line',st.MARKER+json.dumps({'id':None,'ok':False,'session_usable':False,'error':'disconnect'})+'\n'))
        with self.assertRaises(st.TransportError):
            client._receive('abc',time.monotonic()+1)

    def test_timeout_never_replays_command(self):
        client=st._Client()
        client.process=MagicMock()
        client.process.poll.return_value=None
        with patch.object(client,'_receive',side_effect=st.TransportError('timeout',{'timeout':True})):
            with self.assertRaises(st.TransportError):
                client.command(['set','2','Mix','99'],mutation=True)
        self.assertEqual(client.process.stdin.write.call_count,1)

    def test_requests_reuse_one_session(self):
        fake=MagicMock()
        fake.command.side_effect=[{'returncode':0},{'returncode':0}]
        with patch.object(st,'_Client',return_value=fake):
            first=st.run(['info'])
            second=st.run(['chain'])
        fake.start.assert_called_once()
        self.assertFalse(first['session_reused'])
        self.assertTrue(second['session_reused'])

    def test_fatal_failure_closes_without_replaying(self):
        fake=MagicMock()
        fake.command.side_effect=st.TransportError('bad',{'response':{'session_usable':False}})
        st._client=fake
        with self.assertRaises(st.TransportError): st.run(['set','2','Mix','99'],mutation=True)
        fake.command.assert_called_once()
        fake.close.assert_called_once()
        self.assertIsNone(st._client)

    def test_recoverable_refusal_keeps_session(self):
        fake=MagicMock()
        fake.command.side_effect=st.TransportError('bad',{'response':{'session_usable':True}})
        st._client=fake
        with self.assertRaises(st.TransportError): st.run(['set','2','Mix','bad'],mutation=True)
        fake.close.assert_not_called()
        self.assertIs(st._client,fake)

    def test_offline_command_never_starts_session(self):
        completed=subprocess.CompletedProcess([],0,'models\n','')
        with patch.object(st.subprocess,'run',return_value=completed),patch.object(st,'_Client') as factory:
            result=st.run(['models'])
        factory.assert_not_called()
        self.assertEqual(result['stdout'],'models\n')

    def test_output_overflow_is_bounded(self):
        client=st._Client()
        client.events.put(('line','12345\n'))
        with patch.object(st,'MAX_OUTPUT',4):
            with self.assertRaises(st.TransportError): client._receive('abc',time.monotonic()+1)

    def test_startup_retries_only_predispatch_claim_failure(self):
        client=st._Client()
        failure={'id':None,'ok':False,'session_usable':False,'error':'opening the device: could not claim interface 0 (failed to open device (error 5)).'}
        ready={'id':None,'ok':True,'session_usable':True,'error':None}
        with patch.object(st,'EXE', MagicMock()),patch.object(client,'acquire'),patch.object(client,'_stop_process'),patch.object(client,'_receive',side_effect=[('',failure),('',ready)]),patch.object(st.threading,'Thread'),patch.object(st.subprocess,'Popen') as process:
            client.start()
        self.assertEqual(process.call_count,2)
        self.assertEqual(len(client.startup_attempts),2)

    def test_other_startup_failures_are_not_retried(self):
        client=st._Client()
        failure={'id':None,'ok':False,'session_usable':False,'error':'no device'}
        with patch.object(st,'EXE', MagicMock()),patch.object(client,'acquire'),patch.object(client,'close'),patch.object(client,'_stop_process'),patch.object(client,'_receive',return_value=('',failure)),patch.object(st.threading,'Thread'),patch.object(st.subprocess,'Popen') as process:
            with self.assertRaises(st.TransportError): client.start()
        self.assertEqual(process.call_count,1)


if __name__=='__main__': unittest.main()
