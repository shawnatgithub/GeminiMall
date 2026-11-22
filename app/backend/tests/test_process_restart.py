"""A restarted API process keeps database leases and does not report ready while down."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx

BACKEND = Path(__file__).resolve().parents[1]
PASSWORD = 'Qualification-only-2026!'
CHANGED = 'Qualification-changed-2026!'


def _prepare(tmp_path):
    result = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('qualification_server.py')),
                             '--prepare-only', '--artifacts', str(tmp_path)],
                            capture_output=True, text=True, encoding='utf-8', timeout=90)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout.strip().splitlines()[-1])
    directory = Path(report['data_dir'])
    env = os.environ.copy()
    env.update({
        'DATABASE_URL': f"sqlite:///{(directory / 'qualification.db').as_posix()}",
        'CHOUKAI_DATA_DIR': str(directory),
        'CHOUKAI_RELEASE_DIR': report['release_dir'],
        'BUSINESS_CONFIG_FILE': str(directory / 'business.json'),
        'PROJECT_ID': 'choukai-qualification',
        'APP_ENV': 'development',
        'JWT_SECRET': 'restart-qualification-secret-0123456789',
        'AUTO_SEED': '0', 'SEED_DEMO': '0', 'IMPORT_DISPATCHER': '0',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    return env


def _port():
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _start(env, port, log_path):
    log = open(log_path, 'w', encoding='utf-8')
    proc = subprocess.Popen([sys.executable, '-m', 'uvicorn', 'app.main:app',
                             '--host', '127.0.0.1', '--port', str(port), '--workers', '1'],
                            cwd=BACKEND, env=env, stdout=log, stderr=subprocess.STDOUT)
    return proc, log


def _ready(port, proc, log_path):
    deadline = time.time() + 45
    last = ''
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError(Path(log_path).read_text(encoding='utf-8')[-4000:])
        try:
            response = httpx.get(f'http://127.0.0.1:{port}/api/health/ready', timeout=2)
            last = response.text
            if response.status_code == 200 and response.json().get('status') == 'ready':
                return
        except httpx.HTTPError as exc:
            last = str(exc)
        time.sleep(0.25)
    raise AssertionError(last + '\n' + Path(log_path).read_text(encoding='utf-8')[-4000:])


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=15)


def _token(client, username):
    login = client.post('/api/auth/login', json={'username': username, 'password': PASSWORD})
    assert login.status_code == 200, login.text
    token = login.json()['token']
    changed = client.post('/api/auth/change-password',
                          headers={'Authorization': f'Bearer {token}'},
                          json={'old_password': PASSWORD, 'new_password': CHANGED})
    assert changed.status_code == 200, changed.text
    return changed.json()['token']


def test_restarted_process_keeps_the_lease_and_readiness(tmp_path):
    env = _prepare(tmp_path)
    port = _port()
    log_path = tmp_path / 'api.log'
    proc, log = _start(env, port, log_path)
    try:
        _ready(port, proc, log_path)
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=10) as client:
            owner = _token(client, 'qa16')
            rival = _token(client, 'qa17')
            listed = client.get('/api/spaces', params={'page_size': 1},
                                headers={'Authorization': f'Bearer {owner}'})
            assert listed.status_code == 200, listed.text
            uid = listed.json()['items'][0]['space_uid']
            acquired = client.post(f'/api/spaces/{uid}/lease/acquire',
                                   headers={'Authorization': f'Bearer {owner}'},
                                   json={'edit_session_id': 'restart-tab'})
            assert acquired.status_code == 200, acquired.text
            proof = acquired.json()
        _stop(proc)
        try:
            httpx.get(f'http://127.0.0.1:{port}/api/health/ready', timeout=2)
            raise AssertionError('Stopped process still answered readiness')
        except httpx.HTTPError:
            pass
    finally:
        _stop(proc)
        log.close()
    proc, log = _start(env, port, log_path)
    try:
        _ready(port, proc, log_path)
        with httpx.Client(base_url=f'http://127.0.0.1:{port}', timeout=10) as client:
            blocked = client.post(f'/api/spaces/{uid}/lease/acquire',
                                  headers={'Authorization': f'Bearer {rival}'},
                                  json={'edit_session_id': 'other-tab'})
            assert blocked.status_code == 409, blocked.text
            assert blocked.json()['code'] == 'LEASE_BUSY'
            renewed = client.post(f'/api/spaces/{uid}/lease/renew',
                                  headers={'Authorization': f'Bearer {owner}'},
                                  json={'edit_session_id': proof['edit_session_id'],
                                        'token': proof['token'], 'generation': proof['generation']})
            assert renewed.status_code == 200, renewed.text
    finally:
        _stop(proc)
        log.close()
