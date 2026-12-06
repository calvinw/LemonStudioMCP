"""Bounded local events; no message bodies, parameters, exception text or stack captures."""
import json
import logging
import os
import threading
from pathlib import Path

ALLOWED = frozenset({'CONNECT_FAILED','CONNECTION_LOST','RPC_FAILED','STARTED','LAUNCH_START','LAUNCH_READY','LAUNCH_FAILED','PROCESS_EXIT','RENDER_START','RENDER_DONE','RENDER_FAILED','MCP_ERROR','MCP_EVENT','UNCAUGHT'})
ALLOWED |= frozenset({'CONTROL_INPUT_REJECTED', 'CONTROL_READ', 'CONTROL_REQUESTED',
                      'CONTROL_UNKNOWN', 'CONTROL_FAILED', 'CONTROL_ACCEPTED', 'CONTROL_OBSERVED'})
LOCK = threading.Lock()
CAP = 262144

def record(code: str, status: int | None = None):
    if code not in ALLOWED:
        return
    event = {'component':'mcp','stage':'runtime','error_code':code,'build':'local1'}
    if type(status) is int and -255 <= status <= 255:
        event['exit_code'] = status
    data = (json.dumps(event,separators=(',',':'))+'\n').encode()
    try:
        with LOCK:
            folder = Path(os.environ.get('LEMON_DIAGNOSTICS_DIR', str(Path.home()/'Library/Application Support/Lemon Studio/Logs')))
            folder.mkdir(parents=True,exist_ok=True,mode=0o700)
            folder.chmod(0o700)
            path=folder/'mcp-events.jsonl'
            if path.exists() and path.stat().st_size >= CAP:
                path.replace(path.with_suffix('.jsonl.1'))
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'wb') as f: f.write(data)
    except OSError:
        pass

class SafeHandler(logging.Handler):
    def emit(self, r):
        # Do not format, inspect, queue or retain the record's payload/exception.
        record('MCP_ERROR' if r.levelno >= logging.ERROR else 'MCP_EVENT')

def install():
    import resource
    import sys
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    root=logging.getLogger()
    root.handlers=[SafeHandler()]
    root.setLevel(logging.WARNING)
    sys.excepthook=lambda *_: record('UNCAUGHT')
    threading.excepthook=lambda _: record('UNCAUGHT')
    record('STARTED')
