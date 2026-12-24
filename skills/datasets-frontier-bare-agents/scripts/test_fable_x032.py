"""X032: an answers folder that cannot be used is refused before the paid probe."""
import argparse
import errno
import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)


def test_x032_unusable_answers_folder_is_refused_before_the_probe(tmp_path, monkeypatch, capsys):
    answers = tmp_path / "answers"
    answers.mkdir()
    packet = tmp_path / "pack.md"
    packet.write_text("some packet text\n", encoding="utf-8")
    a = argparse.Namespace(out_dir=None, pass_env=[], max_output_tokens=100, model="haiku", budget_usd=0.5,
                           effort=None, contract=False, timeout=10, accept_embedded_json=False)
    probes = []
    monkeypatch.setattr(ro.shutil, "which", lambda name: "claude")
    monkeypatch.setattr(ro, "probe", lambda *args: probes.append(1) or {"error": "stop here", "cost_usd": 0.1})

    real_open, real_stat, real_lstat = Path.open, Path.stat, Path.lstat

    def deny(self, mode="r", *args, **kwargs):   # an existing folder that is read-only or root-owned
        if self.parent == answers and mode != "r":
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_open(self, mode, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", deny)
        try:
            code = ro.launch(a, [packet], "Summarise.", 1, 0.6)
        except PermissionError:
            code = "traceback"
    err = capsys.readouterr().err
    assert (code, probes) == (2, [])
    assert "cannot use" in err and "Permission denied" in err and "--out-dir" in err

    def altered(st, index, value):
        fields = list(st)[:10]
        fields[index] = value
        return os.stat_result(fields)

    def shared_stat(self, **kwargs):   # the packet's folder looks like /tmp
        st = real_stat(self, **kwargs)
        return altered(st, 0, st.st_mode | 0o1002) if self == tmp_path else st

    monkeypatch.setattr(Path, "stat", shared_stat)
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    for owner, expected, paid in ((4242, 2, 0), (1000, 12, 1)):   # another user's folder, then one's own
        monkeypatch.setattr(Path, "lstat", lambda self, o=owner: altered(real_lstat(self), 4, o))
        assert ro.launch(a, [packet], "Summarise.", 1, 0.6) == expected
        assert len(probes) == paid
    assert sorted(p.name for p in answers.iterdir()) == ["probes.jsonl", "run.lock"]
