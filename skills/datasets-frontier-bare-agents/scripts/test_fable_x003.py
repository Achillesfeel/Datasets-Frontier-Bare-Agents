"""X003: the worker environment must carry the POSIX temp, user and locale names, as it does the Windows ones.

worker_env does not branch on the platform, so setting the POSIX names in os.environ shows the fault on Windows too.
"""
import importlib.util
from pathlib import Path

HERE = Path(__file__).parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bare = _load("bare")


def test_x003_posix_temp_user_locale_reach_worker(tmp_path, monkeypatch):
    posix = {"TMPDIR": str(tmp_path), "USER": "sam", "LOGNAME": "sam", "LANG": "en_US.UTF-8",
             "LC_ALL": "en_US.UTF-8", "LC_CTYPE": "en_US.UTF-8"}
    for name, value in posix.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setenv("CLAUDECODE", "1")

    env = bare.worker_env()

    missing = sorted(name for name in posix if env.get(name) != posix[name])
    assert not missing, f"worker_env dropped POSIX names: {missing}"
    # The allow-list still keeps secrets and the session's own variables out.
    assert "GH_TOKEN" not in env
    assert "CLAUDECODE" not in env
    assert env["BARE_AGENTS_WORKER"] == "1"
