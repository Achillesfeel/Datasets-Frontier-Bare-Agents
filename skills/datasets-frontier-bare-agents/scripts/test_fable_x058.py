import pytest

import workflow


def test_x058_python_not_found_hints_python3(tmp_path, monkeypatch):
    # Simulate stock Ubuntu: PATH holds python3 only, and on_path tries no other names.
    def posix_on_path(exe):
        return "/usr/bin/python3" if exe == "python3" else None

    monkeypatch.setattr(workflow, "on_path", posix_on_path)
    for name in ("python", "python.exe", "py"):
        with pytest.raises(ValueError) as caught:
            workflow.command(tmp_path, [name, "check.py"])
        message = str(caught.value)
        assert message.startswith(f"check executable not found: {name}"), message
        assert "python3" in message, f"no hint that python3 is the name to use: {message}"
    # Other names get no hint, and a found name still resolves as before.
    with pytest.raises(ValueError) as caught:
        workflow.command(tmp_path, ["make", "test"])
    assert str(caught.value) == "check executable not found: make"
    assert workflow.command(tmp_path, ["python3", "check.py"]) == ["/usr/bin/python3", "check.py"]
