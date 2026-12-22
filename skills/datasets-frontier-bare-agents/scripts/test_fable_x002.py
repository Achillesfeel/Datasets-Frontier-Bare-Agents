"""X002: a worker on Linux or macOS must get USER, LOGNAME and SHELL, as it gets USERNAME and COMSPEC on Windows.

worker_env() does not branch on the platform, so setting the POSIX names in os.environ shows the fault on Windows too.
No claude call. Run with: python3 -m pytest -q test_x002_posix_identity_env.py
"""
import bare


def test_x002_posix_identity_env(monkeypatch):
    monkeypatch.setenv("USER", "cam")
    monkeypatch.setenv("LOGNAME", "cam")
    monkeypatch.setenv("SHELL", "/bin/zsh")
    monkeypatch.setenv("GH_TOKEN", "secret")
    env = bare.worker_env()
    assert env.get("USER") == "cam"
    assert env.get("LOGNAME") == "cam"
    assert env.get("SHELL") == "/bin/zsh"
    assert "GH_TOKEN" not in env   # secrets still stay out of the worker
    assert env["BARE_AGENTS_WORKER"] == "1"
