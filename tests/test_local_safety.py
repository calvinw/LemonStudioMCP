import json
import logging
import os
from pathlib import Path
from unittest.mock import Mock
import pytest
from lemon_studio_mcp import safe_diagnostics as diag
from lemon_studio_mcp.client import LemonClient, LemonError

def test_canary_never_enters_diagnostics(tmp_path,monkeypatch):
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR',str(tmp_path))
    h=diag.SafeHandler()
    secret='CANARY_PRIVATE_EXCEPTION_PAYLOAD'
    try:
        raise RuntimeError(secret)
    except RuntimeError:
        import sys
        r=logging.LogRecord('private-user-name',logging.ERROR,'/private/user/path',42,secret,(),sys.exc_info())
        h.emit(r)
    diag.record(secret)
    files=list(tmp_path.iterdir())
    assert len(files)==1
    text=files[0].read_text()
    assert secret not in text and '/private/' not in text and 'private-user-name' not in text
    assert json.loads(text)['error_code']=='MCP_ERROR'
    assert files[0].stat().st_mode & 0o777 == 0o600

def test_rotation_bounds_storage(tmp_path,monkeypatch):
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR',str(tmp_path))
    monkeypatch.setattr(diag,'CAP',512)
    for _ in range(25):diag.record('RENDER_DONE')
    assert len(list(tmp_path.iterdir()))==2
    assert sum(p.stat().st_size for p in tmp_path.iterdir()) <= 2*(512+128)

def test_mutations_never_retry_after_lost_response(tmp_path,monkeypatch):
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR',str(tmp_path))
    c=LemonClient();c._file=Mock();c._rpc=Mock(side_effect=TimeoutError('CANARY_SDK_PAYLOAD'))
    with pytest.raises(LemonError,match='OPERATION_RESULT_UNKNOWN'):
        c.apply([{'op':'add_channel','name':'Test'}])
    assert c._rpc.call_count==1
    assert 'CANARY_SDK_PAYLOAD' not in ''.join(p.read_text() for p in tmp_path.iterdir())
