import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest

spec = importlib.util.spec_from_file_location('container_smoke', Path(__file__).parents[1] / 'container_smoke.py')
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


@pytest.fixture
def portal():
    responses = {
        '/api/health': (200, {'status': 'UP', 'engineAvailable': True, 'bridgeAvailable': True, 'runActive': False}),
        '/api/auth/session': (200, {'csrfToken': 'test-csrf', 'setupRequired': True, 'user': None}),
        '/api/runs': (401, {}), '/api/reports': (401, {}),
    }
    methods = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            methods.append('GET')
            status, body = responses.get(self.path, (200, b'<!doctype html><html><body>Portal</body></html>'))
            self.send_response(status)
            self.send_header('Content-Type', 'text/html' if isinstance(body, bytes) else 'application/json')
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

        def log_message(self, *_args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', responses, methods
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_isolated_fresh_container_is_checked_without_creating_accounts_or_runs(portal):
    base, _responses, methods = portal
    smoke.check_http(base, allow_setup=True, attempts=1)
    assert set(methods) == {'GET'}


@pytest.mark.parametrize('problem', ['engine', 'run-active', 'frontend', 'csrf', 'history', 'reports'])
def test_incomplete_or_unprotected_container_is_rejected(portal, problem):
    base, responses, _methods = portal
    if problem == 'engine':
        responses['/api/health'][1]['engineAvailable'] = False
    elif problem == 'run-active':
        responses['/api/health'][1].pop('runActive')
    elif problem == 'frontend':
        responses['/history'] = (404, b'Not found')
    elif problem == 'csrf':
        responses['/api/auth/session'][1].pop('csrfToken')
    elif problem == 'history':
        responses['/api/runs'] = (200, [])
    else:
        responses['/api/reports'] = (200, [])
    with pytest.raises(RuntimeError):
        smoke.check_http(base, allow_setup=True, attempts=1)


def test_setup_exception_must_be_explicit(portal):
    with pytest.raises(RuntimeError, match='no administrator'):
        smoke.check_http(portal[0], attempts=1)


def test_missing_pipeline_files_stop_the_image_check(tmp_path):
    with pytest.raises(RuntimeError, match='Missing packaged file'):
        smoke.check_layout(tmp_path)
