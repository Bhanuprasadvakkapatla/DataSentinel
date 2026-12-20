"""Import immutable ready-marked batches into a running local installation."""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import time
import json
import insights
from app import ROOT, audit, submit, initialize, Conflict


def scan(folder, database):
    with closing(sqlite3.connect(database, timeout=15)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS imports(path TEXT PRIMARY KEY, run_id INTEGER REFERENCES runs(id))')
        for marker in sorted(folder.glob('*/READY')):
            directory = marker.parent
            label = str(directory.resolve())
            if directory.is_symlink() or not marker.is_file():
                continue
            try:
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM imports WHERE path=?', (label,)).fetchone():
                        continue
                    payload = dict(scenario='custom')
                    names=['customers','orders']
                    if any((directory/(n+'.csv')).exists() for n in ['reference_orders','reference_customers']):
                        names.extend(['reference_orders','reference_customers'])
                    settings=directory/'batch.json'
                    if settings.exists():
                        if settings.is_symlink() or not settings.is_file() or settings.stat().st_size>2048:
                            raise ValueError('Invalid batch metadata file')
                        metadata=json.loads(settings.read_text(encoding='utf8'))
                        if not isinstance(metadata,dict) or set(metadata)-{'dataset','currency','reference_currency','batch_id'}:
                            raise ValueError('Unexpected batch metadata')
                        payload.update(metadata)
                    for name in names:
                        source = directory / (name+'.csv')
                        if source.is_symlink() or not source.is_file() or source.stat().st_size > 104857600:
                            raise ValueError(f'Provide regular {name}.csv up to 100 MiB')
                        payload[name] = source.read_text(encoding='utf-8-sig')
                    key,reused = submit(db,payload)
                    audit(db,key,'Imported',f'Folder watcher · {directory.name}')
                    db.execute("INSERT INTO imports VALUES (?,?)", (label,key))
                if not reused:
                    insights.notify(json.loads(db.execute('SELECT body FROM runs WHERE id=?',(key,)).fetchone()[0]))
                print(f'{directory.name} imported as run {key}', flush=True)
            except (OSError, ValueError, Conflict) as exc:
                print(f'Skipping {directory.name}: {exc}', flush=True)


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument('folder',type=Path)
    args.add_argument('--db', default=str(ROOT/'sentinel.sqlite3'))
    args.add_argument('--once',action='store_true')
    config = args.parse_args()
    config.folder.mkdir(exist_ok=True, parents=True)
    initialize(config.db, seed=False)
    try:
        while True:
            scan(config.folder,config.db)
            if config.once:
                break
            time.sleep(10)
    except KeyboardInterrupt:
        pass
