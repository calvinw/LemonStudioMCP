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


def test_platform_paths_match_the_host_without_home_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv('LEMON_DIAGNOSTICS_DIR', raising=False)
    monkeypatch.delenv('OPENSTUDIO_USER_DIR', raising=False)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'appdata'))
    for platform, base in [('darwin', tmp_path / 'home/Library/Application Support'),
                           ('linux', tmp_path / 'xdg'), ('win32', tmp_path / 'appdata')]:
        monkeypatch.setattr(diag.sys, 'platform', platform)
        assert diag._folder() == base / 'Lemon Studio/Logs'
    monkeypatch.setenv('OPENSTUDIO_USER_DIR', str(tmp_path / 'host'))
    assert diag._folder() == tmp_path / 'host/Logs'
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR', 'relative')
    assert diag._folder() is None


def test_default_location_never_creates_the_app_user_folder(tmp_path, monkeypatch):
    monkeypatch.delenv('LEMON_DIAGNOSTICS_DIR', raising=False)
    host = tmp_path / 'host'
    monkeypatch.setenv('OPENSTUDIO_USER_DIR', str(host))
    diag.record('STARTED')
    assert not host.exists()
    host.mkdir(mode=0o700)
    diag.record('STARTED')
    assert json.loads((host / 'Logs/mcp-events.jsonl').read_text())['error_code'] == 'STARTED'


def test_existing_directory_permissions_are_never_changed(tmp_path, monkeypatch):
    directory = tmp_path / 'shared'
    directory.mkdir(mode=0o755)
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR', str(directory))
    diag.record('STARTED')
    assert directory.stat().st_mode & 0o777 == 0o755
    assert list(directory.iterdir()) == []


def test_symlinks_and_shared_files_are_not_used_for_diagnostics(tmp_path, monkeypatch):
    directory = tmp_path / 'private'
    directory.mkdir(mode=0o700)
    outside = tmp_path / 'canary'
    outside.write_text('CANARY_PRIVATE_CONTENT')
    target = directory / 'mcp-events.jsonl'
    target.symlink_to(outside)
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR', str(directory))
    diag.record('STARTED')
    assert outside.read_text() == 'CANARY_PRIVATE_CONTENT'
    target.unlink()
    os.link(outside, target)
    diag.record('STARTED')
    assert outside.read_text() == 'CANARY_PRIVATE_CONTENT'


def test_no_follow_unavailable_does_not_weaken_file_access(tmp_path, monkeypatch):
    monkeypatch.setenv('LEMON_DIAGNOSTICS_DIR', str(tmp_path / 'diagnostics'))
    monkeypatch.delattr(diag.os, 'O_NOFOLLOW')
    diag.record('STARTED')
    assert not (tmp_path / 'diagnostics').exists()


def test_install_tolerates_windows_without_resource(monkeypatch):
    import builtins
    original = builtins.__import__
    def without_resource(name, *args, **kwargs):
        if name == 'resource':
            raise ModuleNotFoundError('synthetic unavailable module')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', without_resource)
    monkeypatch.setattr(diag, 'record', Mock())
    logger = logging.getLogger()
    handlers, level = logger.handlers[:], logger.level
    exception_hook, thread_hook = diag.sys.excepthook, diag.threading.excepthook
    try:
        diag.install()
        diag.record.assert_called_once_with('STARTED')
    finally:
        logger.handlers, logger.level = handlers, level
        diag.sys.excepthook, diag.threading.excepthook = exception_hook, thread_hook


def test_server_import_has_no_logging_or_filesystem_side_effects(tmp_path):
    import subprocess
    import sys
    env = {**os.environ, 'LEMON_DIAGNOSTICS_DIR': str(tmp_path / 'diagnostics')}
    result = subprocess.run([sys.executable, '-c',
        'import logging, sys; before=(logging.getLogger().handlers[:], sys.excepthook); '
        'import lemon_studio_mcp.server; '
        'assert before == (logging.getLogger().handlers, sys.excepthook)'],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    assert result.returncode == 0
    assert not (tmp_path / 'diagnostics').exists()
