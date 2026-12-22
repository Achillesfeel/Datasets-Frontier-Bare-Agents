import os
import subprocess
import sys

import bare

# The worker starts a long-lived process that inherits its stdout and stderr, prints its answer and exits 0.
WORKER = '''
import subprocess, sys
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], stdout=sys.stdout, stderr=sys.stderr)
print("answer")
'''


def test_h009_leftover_holding_pipes_is_not_a_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(bare, "DRAIN_SECONDS", 2)
    script = tmp_path / "worker.py"
    script.write_text(WORKER, encoding="utf-8")
    try:
        proc = bare.run_tree([sys.executable, str(script)], cwd=tmp_path, env=dict(os.environ), timeout=15)
    except subprocess.TimeoutExpired:
        raise AssertionError("the worker ended with its answer, but run_tree waited for a leftover process and timed out")
    assert proc.returncode == 0
    assert proc.stdout.strip() == "answer"
