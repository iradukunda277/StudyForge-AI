import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which('node'), reason='Node is required for the browser decoder contract')
def test_browser_stream_decoder():
    script = Path(__file__).with_name('stream_client_checks.cjs')
    result = subprocess.run(['node', str(script)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '5 contracts passed' in result.stdout
