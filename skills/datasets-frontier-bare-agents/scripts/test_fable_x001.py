"""X001: a worker must get the user's POSIX temp folder and locale. Offline; no claude call."""
import bare


def test_x001_posix_tmpdir_and_locale_reach_worker(monkeypatch):
    # worker_env filters os.environ the same way on every platform, so setting the POSIX names shows the fault here.
    monkeypatch.setenv("TMPDIR", "/scratch/me/tmp")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    monkeypatch.setenv("LC_ALL", "en_US.UTF-8")
    monkeypatch.setenv("LC_CTYPE", "en_US.UTF-8")
    monkeypatch.setenv("LANGUAGE", "en_US:en")
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("CLAUDECODE", "1")
    env = {k.upper(): v for k, v in bare.worker_env().items()}
    assert env.get("TMPDIR") == "/scratch/me/tmp"
    assert env.get("LANG") == "en_US.UTF-8"
    assert env.get("LC_ALL") == "en_US.UTF-8"
    assert env.get("LC_CTYPE") == "en_US.UTF-8"
    assert env.get("LANGUAGE") == "en_US:en"
    # the allow-list still keeps secrets and the session's own variables out
    assert "GH_TOKEN" not in env
    assert "CLAUDECODE" not in env
    assert env["BARE_AGENTS_WORKER"] == "1"
