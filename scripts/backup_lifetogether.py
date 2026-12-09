"""Private project backup plus a consistent SQLite snapshot; never uploads anything."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile
import tempfile


EXCLUDE = {'.git', '.venv', 'venv', 'env', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', 'node_modules'}


def backup(project: Path, destination: Path | None = None, database: Path | None = None) -> Path:
    project = project.resolve()
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d-%H%M%S')
    if destination is None:
        destination = Path(tempfile.mkdtemp(prefix=project.name + '-backup-' + stamp + '-', dir=project.parent))
    else:
        destination = destination.resolve()
        # Prevent recursive backups or overwriting an earlier backup.
        if destination == project or project in destination.parents:
            raise ValueError('備份必須放在專案資料夾外。')
        destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    destination.chmod(0o700)
    if database is None:
        configured = os.getenv('LIFE_DB_PATH')
        if configured is None and (project / '.env').exists():
            from dotenv import dotenv_values
            configured = dotenv_values(project / '.env').get('LIFE_DB_PATH')
        database = Path(configured or 'saves/lifetogether.sqlite3')
    if not database.is_absolute():
        database = project / database
    database = database.resolve()
    relative = database.relative_to(project) if database.is_relative_to(project) else None
    snapshot = destination / 'database.sqlite3'
    if database.exists():
        source = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=15)
        target = sqlite3.connect(snapshot)
        try:
            source.backup(target)
            if target.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('SQLite 備份完整性檢查失敗。')
        finally:
            target.close()
            source.close()
        snapshot.chmod(0o600)
    archive = destination / 'project-before.tar.gz'
    with archive.open('xb') as stream:
        archive.chmod(0o600)
        with tarfile.open(fileobj=stream, mode='w:gz') as tar:
            for folder, directories, filenames in os.walk(project, followlinks=False):
                directories[:] = [d for d in directories if d not in EXCLUDE and not Path(folder, d).is_symlink()]
                for filename in filenames:
                    path = Path(folder, filename)
                    if path.is_symlink() or str(path) in {str(database) + s for s in ('', '-wal', '-shm', '-journal')}:
                        continue
                    tar.add(path, arcname=str(path.relative_to(project)), recursive=False)
            if snapshot.exists() and relative is not None:
                tar.add(snapshot, arcname=str(relative), recursive=False)
    result = subprocess.run(['git', '-C', str(project), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    manifest = {'created_taiwan': datetime.now(timezone(timedelta(hours=8))).isoformat(),
                'project': str(project), 'commit': result.stdout.strip() if result.returncode == 0 else None,
                'database_path': str(database), 'database_in_project': str(relative) if relative else None,
                'database_exists': snapshot.exists(),
                'contains_private_configuration': True,
                'restore': 'Stop bot first. Extract project-before.tar.gz. External database requires restoring database.sqlite3 to database_path separately.'}
    path = destination / 'BACKUP.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    path.chmod(0o600)
    return destination


def main():
    parser = argparse.ArgumentParser(description='備份 LifeTogether 設定、資料與程式；請先停止 Bot。')
    parser.add_argument('--project', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--database', type=Path, help='覆寫 LIFE_DB_PATH；通常不需要填')
    args = parser.parse_args()
    try:
        directory = backup(args.project, args.destination, args.database)
    except Exception as error:
        raise SystemExit('備份未完成：' + str(error))
    print('備份完成：' + str(directory))
    print('此目錄含私人設定，請留在伺服器，不要提交到 Git。')


if __name__ == '__main__':
    main()
