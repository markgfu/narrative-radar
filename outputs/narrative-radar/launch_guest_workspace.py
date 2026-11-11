"""Launch only the prepared demo code/data root, never the author's workspace."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys


def create_demo(root, port):
    root = Path(root).resolve()
    if root != Path(__file__).resolve().parent or root.name != 'workspace' or '.private-share' not in root.parts:
        raise ValueError('Launch the copied demo script inside its isolated workspace')
    sys.path.insert(0, str(root))
    from radar_server import create_radar
    server = create_radar(root=root, port=port, social_enabled=False)
    watch = json.loads((root / 'config/guest-public-watch.json').read_text(encoding='utf8'))
    path = root / '.private-social/narrative-tracking/tracking.sqlite'
    with closing(sqlite3.connect(path)) as db:
        if not db.execute('SELECT 1 FROM watches WHERE id=?', (watch['id'],)).fetchone():
            db.execute('INSERT INTO watches VALUES(?,?,?)', (watch['id'], watch['revision'], json.dumps(watch, ensure_ascii=False)))
            db.execute('INSERT INTO definitions VALUES(?,?,?,?)', (watch['id'], watch['revision'], watch['updated_at'], json.dumps(watch, ensure_ascii=False)))
            db.commit()
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8788)
    args = parser.parse_args()
    server = create_demo(Path(__file__).resolve().parent, args.port)
    print('Isolated guest workspace listening on 127.0.0.1:' + str(server.server_port), flush=True)
    server.serve_forever()
