import os
from pathlib import Path
import shutil
import subprocess
import time

import pytest


@pytest.mark.skipif(os.name == 'nt' or not shutil.which('flock'), reason='Linux flock launcher')
def test_launcher_records_pid_and_prevents_duplicate_process(tmp_path):
    script = Path(__file__).resolve().parents[1] / 'scripts' / 'run_lifetogether.sh'
    project = tmp_path / 'project'
    (project / 'scripts').mkdir(parents=True)
    shutil.copy2(script, project / 'scripts' / script.name)
    fake_python = tmp_path / 'fake python'
    fake_python.write_text('#!/bin/sh\nif [ "$1" = "-c" ]; then exit 0; fi\nexec sleep 60\n')
    fake_python.chmod(0o700)
    environment = {**os.environ, 'LIFE_RUNTIME_PYTHON': str(fake_python)}
    command = ['bash', str(project / 'scripts' / script.name)]
    process = subprocess.Popen(command, cwd=project, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        pid_file = project / 'saves' / 'bot-runtime.pid'
        for _ in range(200):
            if pid_file.exists():
                break
            if process.poll() is not None:
                pytest.fail(process.communicate()[1].decode())
            time.sleep(0.01)
        assert int(pid_file.read_text()) == process.pid
        duplicate = subprocess.run(command, cwd=project, env=environment, capture_output=True, text=True, timeout=5)
        assert duplicate.returncode != 0
        assert '已有一個' in duplicate.stderr
        assert int(pid_file.read_text()) == process.pid
    finally:
        process.terminate()
        process.communicate(timeout=5)
