"""Persistent TonePush JSON-lines client. No hardware is opened on import."""
import atexit
from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
EXE = ROOT/'tools/persistent/hx-session.exe'
CLI = ROOT/'tools/tonepush-v0.13.0/tonepush-v0.13.0-x86_64-pc-windows-msvc/tonepush.exe'
LOCK_PATH = ROOT/'backups/live/.backend.lock'
MARKER = '@@HX_RESPONSE@@'
TIMEOUT = 60
MAX_OUTPUT = 8 * 1024 * 1024
_LOCK = threading.RLock()
_client = None


class TransportError(RuntimeError):
    def __init__(self, message, evidence=None):
        super().__init__(message)
        self.evidence = evidence or {}


def _env():
    env = os.environ.copy()
    env['HX_EDIT_RESOURCES'] = os.environ.get('HX_EDIT_RESOURCES', os.environ.get('HX_EDIT_RES', r'C:\Program Files (x86)\Line6\HX Edit\res'))
    return env


def _offline(args):
    return args[0] in {'list','models','inspect','export-hlx','export-hxb','extract-backup','bundle-to-presets','ir-info','decode'} or (args[0]=='import' and '--dry-run' in args)


class _Client:
    def __init__(self):
        self.process = None
        self.events = queue.Queue(maxsize=256)
        self.stderr = deque(maxlen=128)
        self.lock_file = None
        self.startup_attempts = []

    def acquire(self):
        LOCK_PATH.parent.mkdir(parents=True,exist_ok=True)
        handle = LOCK_PATH.open('a+b')
        handle.seek(0,2)
        if not handle.tell():
            handle.write(b'0'); handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:
            handle.close()
            raise TransportError('Another MCP process owns the persistent HX USB session. Close it before starting this one.') from error
        self.lock_file=handle

    def _stdout(self, process, events):
        try:
            while True:
                line=process.stdout.readline(1024*1024+1)
                if not line:
                    events.put(('eof','')); return
                if len(line)>1024*1024:
                    events.put(('overflow','stdout line exceeded 1 MiB')); return
                events.put(('line',line))
        except (OSError,ValueError) as error:
            events.put(('eof',str(error)))

    def _stderr(self,process,lines):
        try:
            while True:
                line=process.stderr.readline(32768)
                if not line: return
                lines.append(line)
        except (OSError,ValueError):
            return

    def _receive(self, request_id, deadline):
        output=[]; size=0
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise TransportError('Persistent backend response timed out; command was not replayed.',{'stdout':''.join(output),'timeout':True})
            try:
                kind,line=self.events.get(timeout=remaining)
            except queue.Empty as error:
                raise TransportError('Persistent backend response timed out; command was not replayed.',{'stdout':''.join(output),'timeout':True}) from error
            if kind!='line':
                raise TransportError('Persistent backend closed or exceeded output bounds; command was not replayed.',{'stdout':''.join(output),'event':kind,'detail':line})
            if line.startswith(MARKER):
                try: response=json.loads(line[len(MARKER):])
                except ValueError: response=None
                if isinstance(response,dict) and response.get('id')==request_id:
                    return ''.join(output),response
                if isinstance(response,dict) and response.get('id') is None and response.get('session_usable') is False:
                    raise TransportError('USB session failed while idle; command was not replayed.',{'stdout':''.join(output),'response':response})
            size+=len(line.encode('utf-8'))
            if size>MAX_OUTPUT:
                raise TransportError('Persistent backend output exceeded 8 MiB; command was not replayed.',{'output_overflow':True})
            output.append(line)

    def _stop_process(self, graceful=False):
        process=self.process
        if process is None: return
        if graceful and process.poll() is None:
            try:
                request_id=uuid.uuid4().hex
                process.stdin.write(json.dumps({'id':request_id,'argv':['shutdown']})+'\n')
                process.stdin.flush()
                self._receive(request_id,time.monotonic()+3)
            except (TransportError,OSError,ValueError): pass
        if process.poll() is None:
            try: process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.terminate()
                try: process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=2)
        for stream in (process.stdin,process.stdout,process.stderr):
            if stream:
                try: stream.close()
                except (OSError,ValueError): pass
        self.process=None

    def start(self):
        if not EXE.is_file(): raise TransportError(f'Persistent backend missing: {EXE}')
        self.acquire()
        try:
            for attempt in range(2):
                self.events=queue.Queue(maxsize=256)
                self.stderr=deque(maxlen=128)
                self.process=subprocess.Popen([str(EXE),'--daemon'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    text=True,encoding='utf-8',errors='replace',bufsize=1,env=_env(),cwd=str(ROOT),shell=False)
                threading.Thread(target=self._stdout,args=(self.process,self.events),daemon=True).start()
                threading.Thread(target=self._stderr,args=(self.process,self.stderr),daemon=True).start()
                stdout,response=self._receive(None,time.monotonic()+TIMEOUT)
                self.startup_attempts.append({'stdout':stdout,'response':response,'stderr':''.join(self.stderr)})
                if response.get('ok') is True and response.get('session_usable') is True:
                    return
                message=str(response.get('error',''))
                safe=('opening the device' in message and 'could not claim interface 0 (failed to open device (error 5))' in message)
                self._stop_process()
                if not safe or attempt:
                    raise TransportError('Could not open persistent HX session: '+message,{'startup_attempts':self.startup_attempts,'command_started':False})
            raise AssertionError('unreachable')
        except Exception:
            self.close(); raise

    def command(self,args,input_text=None,mutation=False):
        request_id=uuid.uuid4().hex
        request={'id':request_id,'argv':args}
        if input_text is not None: request['batch_text']=input_text
        started=time.perf_counter()
        evidence={'argv':args,'stdin':input_text,'mutation_requested':mutation,'transport':'persistent','request_id':request_id,'startup_attempts':self.startup_attempts}
        try:
            # Pending idle failure messages are consumed by _receive; a dead
            # process is rejected here without silently replaying the request.
            if self.process is None or self.process.poll() is not None:
                raise TransportError('Persistent backend is no longer running; request was not sent.',{'command_started':False})
            self.process.stdin.write(json.dumps(request,allow_nan=False)+'\n')
            self.process.stdin.flush()
            stdout,response=self._receive(request_id,time.monotonic()+TIMEOUT)
            evidence.update(stdout=stdout,stderr=''.join(self.stderr),returncode=0 if response.get('ok') else 1,response=response,
                attempts=[response],elapsed_seconds=time.perf_counter()-started)
            if response.get('ok') is not True:
                raise TransportError(str(response.get('error') or 'Persistent command failed'),evidence)
            return evidence
        except (OSError,ValueError,TransportError) as error:
            if isinstance(error,TransportError): evidence.update(error.evidence)
            evidence.update(elapsed_seconds=time.perf_counter()-started,device_state='unknown; inspect before further changes' if mutation else 'read failed')
            raise TransportError(str(error),evidence) from error

    def close(self):
        self._stop_process(graceful=True)
        if self.lock_file:
            self.lock_file.close(); self.lock_file=None


def run(args,input_text=None,mutation=False):
    """Run exactly one request; a submitted command is never replayed."""
    global _client
    started=time.perf_counter()
    if not args: raise ValueError('args cannot be empty')
    with _LOCK:
        if _offline(args):
            try:
                result=subprocess.run([str(CLI),*args],input=input_text,capture_output=True,text=True,
                    encoding='utf-8',errors='replace',timeout=TIMEOUT,env=_env(),cwd=str(ROOT),shell=False)
            except (OSError,subprocess.TimeoutExpired) as error:
                raise TransportError('Offline CLI failed: '+str(error),{'command':args,'mutation_requested':False}) from error
            evidence={'argv':[str(CLI),*args],'stdout':result.stdout,'stderr':result.stderr,'returncode':result.returncode,
                'attempts':[],'elapsed_seconds':time.perf_counter()-started,'session_reused':False,'mutation_requested':False}
            if result.returncode: raise TransportError(result.stderr,evidence)
            return evidence
        reused=_client is not None
        if _client is None:
            candidate=_Client()
            candidate.start()
            _client=candidate
        try:
            result=_client.command(args,input_text,mutation)
            result.update(session_reused=reused,total_elapsed_seconds=time.perf_counter()-started)
            return result
        except TransportError as error:
            usable=error.evidence.get('response',{}).get('session_usable')
            if usable is not True:
                close_session()
            raise


def close_session():
    global _client
    with _LOCK:
        client=_client
        _client=None
        if client: client.close()


atexit.register(close_session)
