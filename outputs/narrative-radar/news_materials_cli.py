"""Index existing local news without launching the web server or any collector."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from backend.product.news_materials import NewsMaterials
from backend.product.sector_news_collect import SectorNewsCollector
from backend.product.sector_news_jobs import SectorNewsOnlineJobs
from backend.subscriptions.store import SubscriptionStore, now_iso

ROOT = Path(__file__).resolve().parent


class ReadOnlyDatabase:
    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            yield db
        finally:
            db.close()


class SavedDaily(ReadOnlyDatabase, SectorNewsCollector):
    def __init__(self, root):
        self.root = root
        self.path = root / '.private-social/sector-news/runs.sqlite'
        self.private = self.path.parent / 'runs'

    def _recover(self):
        # Archive reads must not recover/alter a different live worker's jobs.
        return None


class SavedJobs(ReadOnlyDatabase, SectorNewsOnlineJobs):
    def __init__(self, root):
        self.path = root / '.private-social/sector-news/online-jobs.sqlite'
        self.private = self.path.parent / 'online-jobs'

    def get(self, job_id):
        with self.db() as db:
            return self.public(self._read(db, job_id))


class SavedSubscriptions(SubscriptionStore):
    def __init__(self, root):
        self.path = root / '.private-subscriptions/subscriptions.sqlite'
        self.clock = now_iso


def saved_hub(root=ROOT):
    root = Path(root).resolve()
    daily, subscriptions, jobs = SavedDaily(root), SavedSubscriptions(root), SavedJobs(root)
    public = SimpleNamespace(path=root / '.private-social/narrative-tracking/public-sources.sqlite')
    hub = NewsMaterials(root / '.private-social/news-materials/materials.sqlite',
                        daily=daily if daily.path.is_file() else None,
                        subscriptions=subscriptions if subscriptions.path.is_file() else None,
                        public=public if public.path.is_file() else None)
    hub.jobs = jobs if jobs.path.is_file() else None
    return hub


def main():
    parser = argparse.ArgumentParser(description='共享新闻资料：仅同步已保存的本地原件，不访问外网')
    parser.add_argument('action', choices=('status', 'sync'))
    parser.add_argument('--limit', type=int, default=200)
    args = parser.parse_args()
    hub = saved_hub()
    print(json.dumps(hub.sync(args.limit) if args.action == 'sync' else hub.status(), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
