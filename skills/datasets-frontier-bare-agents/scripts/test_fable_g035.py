"""Offline test for G035: prepare.py must load when installed at a shallow path."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
# The test may sit beside prepare.py or in the skill's scripts folder.
SOURCE = next(path for path in (HERE / "prepare.py", HERE.parent / "examples" / "prepare.py") if path.is_file())


def _load_shallow():
    # Run the real source as if installed three folders below the root. Nothing is written there.
    # The unusual folder name keeps any real Prefetch install on this machine out of the result.
    shallow = Path(HERE.anchor) / "g035-absent-skills" / "datasets-frontier-bare-agents" / "examples" / "prepare.py"
    assert len(shallow.parent.parents) == 3
    ns = {"__name__": "prepare_shallow", "__file__": str(shallow)}
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), ns)
    return ns


def test_g035_shallow_install_asks_for_prefetch(tmp_path, monkeypatch, capsys):
    ns = _load_shallow()  # IndexError from HERE.parents[3] before the fix
    assert ns["PREFETCH"].is_absolute()
    dest = tmp_path / "job"

    monkeypatch.setattr(sys, "argv", ["prepare.py", "paging", str(dest)])
    with pytest.raises(SystemExit) as stop:
        ns["main"]()
    assert stop.value.code == 2
    assert "Give --prefetch the path" in capsys.readouterr().err
    assert not dest.exists()

    monkeypatch.setattr(sys, "argv", ["prepare.py", "--help"])
    with pytest.raises(SystemExit) as stop:
        ns["main"]()
    assert stop.value.code == 0
    assert "--prefetch" in capsys.readouterr().out
