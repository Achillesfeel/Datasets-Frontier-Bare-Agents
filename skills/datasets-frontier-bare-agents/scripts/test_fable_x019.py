"""X019: build() must pass the POSIX locale variables LC_ALL and LC_CTYPE on to the check.

The environment filter does not branch on the platform, so the POSIX condition (locale set only
through LC_ALL / LC_CTYPE, LANG unset) is simulated with monkeypatch and the environment handed to
subprocess.run is captured. No child process is started.
"""
import contextlib
import types

import flow_io


def test_x019_check_keeps_posix_locale(tmp_path, monkeypatch):
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("LC_CTYPE", "en_US.UTF-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    seen = {}

    def fake_popen(command, **kwargs):
        seen["env"] = dict(kwargs["env"])
        child = types.SimpleNamespace(pid=0, returncode=0, communicate=lambda data=None, timeout=None: (None, None))
        return contextlib.nullcontext(child)

    monkeypatch.setattr(flow_io.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(flow_io, "job_object", lambda pid: None)
    job = types.SimpleNamespace(
        root=tmp_path,
        output=tmp_path.resolve(),
        check=["check"],
        witness=None,
        timeout=30,
        share_check_output=False,
    )
    feedback = flow_io.build(job, "cand", {"a.txt": b"x\n"})
    assert feedback == {"check_exit": 0}
    env = seen["env"]
    assert "ANTHROPIC_API_KEY" not in env  # credentials are still stripped
    assert env.get("LC_ALL") == "C.UTF-8"
    assert env.get("LC_CTYPE") == "en_US.UTF-8"
