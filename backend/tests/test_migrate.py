from pathlib import Path
import shutil
import subprocess
import sys


def test_migrate_rejects_a_package_without_migrations(tmp_path):
    root = Path(__file__).resolve().parents[2]
    scripts = tmp_path / 'scripts'
    scripts.mkdir()
    script = scripts / 'migrate.py'
    shutil.copy(root / 'scripts' / script.name, script)

    result = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)

    assert result.returncode == 1
    assert result.stderr.strip() == 'No PostgreSQL migrations found.'
