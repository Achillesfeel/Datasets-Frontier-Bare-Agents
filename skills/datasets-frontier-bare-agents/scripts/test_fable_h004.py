"""H004: the prompt's line ends must reach the worker as they were written, on every platform.

No claude call: the worker is a small Python child that reports the bytes it got on stdin.
Run with: python3 -m pytest -q test_h004.py
"""
import io
import subprocess
import sys

import bare

CHILD = "import sys; sys.stdout.write(sys.stdin.buffer.read().hex())"


def test_h004_prompt_newlines_reach_worker_unchanged(tmp_path, monkeypatch):
    class WindowsPipes(subprocess.Popen):
        """Popen whose text stdin translates \\n to \\r\\n, as the default wrapper does on Windows."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            if isinstance(self.stdin, io.TextIOWrapper):
                self.stdin = io.TextIOWrapper(self.stdin.detach(), encoding="utf-8", errors="replace",
                                              newline="\r\n", write_through=True)

    monkeypatch.setattr(bare.subprocess, "Popen", WindowsPipes)
    prompt = "first\nsecond\r\nthird\n"
    tree = bare.WorkerTree([sys.executable, "-c", CHILD], tmp_path, bare.worker_env())
    try:
        tree.proc.stdin.write(prompt)
        tree.proc.stdin.close()
        got = bytes.fromhex(tree.proc.stdout.read().strip())
        tree.proc.stdout.close()
        tree.proc.stderr.close()
        tree.proc.wait(timeout=30)
    finally:
        tree.kill()
        tree.close()
    assert got == prompt.encode("utf-8")
