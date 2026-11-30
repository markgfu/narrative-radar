"""Launch the isolated public Narrative Radar workbench on loopback 127.0.0.1:8788.

Runs on the Linux cloud server inside the unpacked public workspace directory:
  - Initializes the official sdk-minimal Harness profile on Linux if absent.
  - Injects the local loopback relay bearer token (never the real DeepSeek key)
    into harness/.env.local before serving.
  - Starts radar_server with social_enabled=False and startup_jobs=False.
  - Seeds the public observation watch if absent.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys


def ensure_harness_profile(root: Path) -> None:
    profile = root / '.harness-home/profiles/narrative-radar/package.json'
    if profile.is_file():
        return
    from deepseek_harness_runtime import bundled_runtime_path
    runtime_path = bundled_runtime_path()
    home = root / '.harness-home'
    home.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [str(runtime_path), '--profile', 'narrative-radar', '--from-default-profile', 'sdk-minimal', '--dump-default-config'],
        env=dict(os.environ, DSH_HOME=str(home), DSH_TELEMETRY_MODE='DISABLED'),
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    if result.returncode:
        raise RuntimeError('Harness sdk-minimal profile initialization failed: ' + result.stderr.decode('utf8', 'replace')[:400])


def sync_relay_env(root: Path, relay_token_file: Path, relay_port: int, model: str) -> None:
    token = relay_token_file.read_text(encoding='utf8').strip()
    if not token or len(token) > 200:
        raise ValueError('Relay token file is empty or invalid')
    env_path = root / 'harness/.env.local'
    env_path.write_text(
        f'DEEPSEEK_API_KEY={token}\n'
        f'DEEPSEEK_BASE_URL=http://127.0.0.1:{relay_port}\n'
        f'DEEPSEEK_MODEL={model}\n'
        f'DEEPSEEK_WEB_ENABLED=true\n',
        encoding='utf8',
    )
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass


def create_public_workbench(root: Path, port: int = 8788):
    root = Path(root).resolve()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from radar_server import create_radar
    server = create_radar(root=root, port=port, social_enabled=False, startup_jobs=False)
    watch_file = root / 'config/guest-public-watch.json'
    if watch_file.is_file():
        watch = json.loads(watch_file.read_text(encoding='utf8'))
        path = root / '.private-social/narrative-tracking/tracking.sqlite'
        with closing(sqlite3.connect(path)) as db:
            if not db.execute('SELECT 1 FROM watches WHERE id=?', (watch['id'],)).fetchone():
                db.execute('INSERT INTO watches VALUES(?,?,?)', (watch['id'], watch['revision'], json.dumps(watch, ensure_ascii=False)))
                db.execute('INSERT INTO definitions VALUES(?,?,?,?)', (watch['id'], watch['revision'], watch['updated_at'], json.dumps(watch, ensure_ascii=False)))
                db.commit()
    return server


def main():
    parser = argparse.ArgumentParser(description='Launch isolated public Narrative Radar workbench.')
    parser.add_argument('--workspace', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--port', type=int, default=8788)
    parser.add_argument('--relay-token-file', type=Path, required=True)
    parser.add_argument('--relay-port', type=int, default=8789)
    parser.add_argument('--model', default='')
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    ensure_harness_profile(workspace)
    sync_relay_env(workspace, args.relay_token_file, args.relay_port, args.model)
    server = create_public_workbench(workspace, args.port)
    print(json.dumps({'workbench_port': server.server_port, 'workspace': str(workspace)}, ensure_ascii=False), flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
