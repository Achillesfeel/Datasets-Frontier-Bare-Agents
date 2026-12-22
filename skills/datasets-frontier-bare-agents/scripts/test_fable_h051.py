from pathlib import Path

import pytest

import workflow


def test_h051_refusal_names_real_path(tmp_path, monkeypatch):
    real = Path.resolve
    base = real(tmp_path)
    (base / "runneradmin" / "src").mkdir(parents=True)

    def resolve(self, *args, **kwargs):
        # Stand in for Windows expanding an 8.3 short name to its long name.
        return Path(str(real(self, *args, **kwargs)).replace("RUNNER~1", "runneradmin"))

    monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(ValueError) as caught:
        workflow.checked_directory(base, "RUNNER~1/src")
    message = str(caught.value)
    assert "root and output must not traverse links" in message
    assert "short names" in message, message
    assert str(base / "runneradmin" / "src") in message, message
