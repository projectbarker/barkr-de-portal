"""Read-only packaging and startup checks. Never connects to a database, signs in, or submits a run.

Used in two places: inside the freshly built image in CI (layout + HTTP), and against the
live site after a deploy (--skip-layout --url https://...).
"""
from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse
from zipfile import ZipFile

ASSETS = ('artwork', 'card', 'car', 'gpu', 'jet', 'jewelry', 'memorabilia', 'watch')


def check_layout(root=Path('/app')):
    engine = root / 'barkr-database-qa'
    required = [root / 'portal.jar', engine / 'main.py', engine / 'pipeline.py',
                engine / 'verified-barkr-database.sql', engine / 'config/qa_rules.json',
                root / 'barkr-qa-portal/bridge/qa_bridge.py',
                root / 'barkr-qa-portal/bridge/database_settings.py',
                root / 'barkr-qa-portal/bridge/load_pipeline.py',
                root / 'barkr-qa-portal/bridge/pipeline_reports.py',
                root / 'barkr-qa-portal/bridge/review_tools.py',
                root / 'sot_checker/SOT_Guidelines/barkr-unified-db-dev.sql',
                root / 'sot_checker/SOT_Guidelines/source_name_policy.json']
    for asset in ASSETS:
        required += [engine / f'config/sot_feature_rules/{asset}.json',
                     root / f'pushing_data_to_db/loader/barkr_{asset}_db_loader.py']
    for path in required:
        if not path.is_file():
            raise RuntimeError(f'Missing packaged file: {path.relative_to(root)}')
    with ZipFile(root / 'portal.jar') as archive:
        names = archive.namelist()
        if 'BOOT-INF/classes/static/index.html' not in names:
            raise RuntimeError('Spring Boot JAR does not contain the Angular index page')
        if not any(name.startswith('BOOT-INF/classes/static/') and name.endswith('.js') for name in names):
            raise RuntimeError('Spring Boot JAR does not contain the Angular JavaScript bundle')
    for asset in ASSETS:
        json.loads((engine / f'config/sot_feature_rules/{asset}.json').read_text(encoding='utf-8'))
    sys.path[:0] = [str(root), str(engine)]
    for module in ['psycopg2', 'dotenv', 'docx', 'src.database', 'src.rule_loader',
                   'sot_checker.checker', 'sot_checker.loader.source_policy',
                   'pushing_data_to_db.general_loader_script']:
        importlib.import_module(module)
    for asset in ASSETS:
        importlib.import_module(f'pushing_data_to_db.loader.barkr_{asset}_db_loader')


def request(base, path):
    try:
        with urllib.request.urlopen(base.rstrip('/') + path, timeout=5) as response:
            data = response.read()
            if response.headers.get_content_type() == 'application/json':
                data = json.loads(data)
            return response.status, data
    except urllib.error.HTTPError as error:
        return error.code, None


def check_http(base, allow_setup=False, attempts=90, interval=1):
    url = urlparse(base)
    if url.scheme not in {'http', 'https'} or not url.netloc or url.username or url.password:
        raise ValueError('Supply an HTTP(S) URL without embedded credentials')
    last = 'not ready'
    for attempt in range(attempts):
        try:
            status, health = request(base, '/api/health')
            if status == 200 and isinstance(health, dict) and health.get('status') == 'UP':
                if not health.get('engineAvailable') or not health.get('bridgeAvailable'):
                    raise RuntimeError('The running portal cannot find the engine or Python bridge')
                if not isinstance(health.get('runActive'), bool):
                    raise RuntimeError('Health does not report runActive, which the deploy waits on')
                break
            last = f'health HTTP {status}'
        except (OSError, ValueError) as error:
            last = type(error).__name__
        if attempt + 1 < attempts:
            time.sleep(interval)
    else:
        raise RuntimeError('Portal did not become healthy: ' + last)
    for path in ['/', '/login', '/run', '/history', '/reports', '/qa-review', '/activity', '/configuration']:
        status, body = request(base, path)
        if status != 200 or not isinstance(body, bytes) or b'<html' not in body.lower():
            raise RuntimeError(f'Angular route {path} did not return its HTML page (HTTP {status})')
    status, session = request(base, '/api/auth/session')
    if status != 200 or not isinstance(session, dict) or not session.get('csrfToken'):
        raise RuntimeError('Session/CSRF API is unavailable')
    if session.get('user') is not None:
        raise RuntimeError('Anonymous smoke client unexpectedly has an application account')
    if session.get('setupRequired') and not allow_setup:
        raise RuntimeError('The portal has no administrator account')
    for path in ['/api/runs', '/api/reports']:
        if request(base, path)[0] != 401:
            raise RuntimeError(f'{path} must require sign-in')
    return session


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--layout-only', action='store_true')
    parser.add_argument('--skip-layout', action='store_true', help='Check only HTTP, e.g. the live site after a deploy')
    parser.add_argument('--url')
    parser.add_argument('--allow-setup', action='store_true')
    parser.add_argument('--attempts', type=int, default=90)
    args = parser.parse_args()
    if not args.layout_only and not args.url:
        parser.error('Supply --url or --layout-only')
    if args.layout_only and args.skip_layout:
        parser.error('--layout-only and --skip-layout cannot be combined')
    checked = []
    if not args.skip_layout:
        check_layout()
        checked.append('packaged application files and Python imports')
    if not args.layout_only:
        session = check_http(args.url, args.allow_setup, attempts=args.attempts)
        checked.append('HTTP startup, Angular routes, CSRF, and API sign-in protection')
        if session.get('setupRequired'):
            print('NOTE: no administrator account exists yet; create it with the one-time setup key.')
    print('PASS: ' + '; '.join(checked))
