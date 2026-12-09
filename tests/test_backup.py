import importlib.util
import json
from pathlib import Path
import sqlite3
import tarfile

import pytest

spec = importlib.util.spec_from_file_location('backup_script', Path(__file__).resolve().parents[1] / 'scripts/backup_lifetogether.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_backup_captures_committed_wal_and_preserves_configuration(tmp_path, monkeypatch):
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'saves').mkdir()
    (project / '.venv').mkdir()
    (project / '.env').write_text('DISCORD_TOKEN=private-test-only\n')
    (project / '.venv' / 'excluded').write_text('skip')
    db = project / 'saves/lifetogether.sqlite3'
    connection = sqlite3.connect(db)
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('CREATE TABLE items (n INTEGER)')
    connection.execute('INSERT INTO items VALUES (42)')
    connection.commit()
    monkeypatch.delenv('LIFE_DB_PATH', raising=False)
    try:
        folder = module.backup(project)
        assert folder.stat().st_mode & 0o777 == 0o700
        archive = folder / 'project-before.tar.gz'
        assert archive.stat().st_mode & 0o777 == 0o600
        with tarfile.open(archive) as tar:
            assert '.env' in tar.getnames()
            assert 'saves/lifetogether.sqlite3' in tar.getnames()
            assert not any('.venv' in n or n.endswith('-wal') for n in tar.getnames())
        with sqlite3.connect(folder / 'database.sqlite3') as c:
            assert c.execute('SELECT n FROM items').fetchone()[0] == 42
        assert json.loads((folder / 'BACKUP.json').read_text())['database_in_project'] == 'saves/lifetogether.sqlite3'
    finally:
        connection.close()


def test_backup_rejects_directory_inside_project_and_honors_external_database(tmp_path, monkeypatch):
    project = tmp_path / 'project'
    project.mkdir()
    with pytest.raises(ValueError):
        module.backup(project, project / 'backup')
    db = tmp_path / 'external.sqlite3'
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE keep (value TEXT)')
    monkeypatch.setenv('LIFE_DB_PATH', str(db))
    folder = module.backup(project)
    assert (folder / 'database.sqlite3').exists()
    assert json.loads((folder / 'BACKUP.json').read_text())['database_in_project'] is None
