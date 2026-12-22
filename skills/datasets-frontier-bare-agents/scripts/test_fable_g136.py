import types

import pytest

import flow_io


def test_g136_prefetch_failure_names_exit_code_and_log_path(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for code in (1, 2):
        script = tmp_path / f"fake_prefetch_{code}.py"
        script.write_text(f"import sys\nprint('boom')\nsys.exit({code})\n", encoding="utf-8")
        out = tmp_path / f"out{code}"
        job = types.SimpleNamespace(output=out, files=["a.txt"], prefetch=script, root=root)
        with pytest.raises(ValueError) as caught:
            flow_io.snapshot(job)
        message = str(caught.value)
        assert (out / "prefetch.log").is_file()
        assert str(out / "prefetch.log") in message
        assert f"exit {code}" in message
