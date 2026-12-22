import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow  # noqa: E402


def test_x057_check_keeps_venv_symlink(tmp_path, monkeypatch):
    base = tmp_path.resolve()
    target = base / "usr" / "python3.12"
    target.parent.mkdir()
    target.write_text("real interpreter")
    link = base / ".venv" / "bin" / "python"
    link.parent.mkdir(parents=True)
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError, AttributeError):
        # No symlink privilege here (Windows): simulate what resolve() does to a POSIX venv link.
        link.write_text("link stand-in")
        real = Path.resolve

        def fake(self, *args, **kwargs):
            if self.name == "python" and self.parent.name == "bin":
                return target
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", fake)
    # Take the execute bit and PATHEXT out of the picture: any existing file is runnable.
    monkeypatch.setattr(workflow.shutil, "which", lambda p, *a, **k: p if os.path.isfile(p) else None)

    argv = workflow.command(base, [".venv/bin/python", "-m", "pytest", "-q"])

    assert argv[1:] == ["-m", "pytest", "-q"]
    got = os.path.normcase(argv[0])
    assert got != os.path.normcase(str(target)), "the venv link was followed to the system interpreter"
    assert got == os.path.normcase(os.path.abspath(link))
