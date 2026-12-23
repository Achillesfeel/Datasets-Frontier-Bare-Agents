import subprocess
import sys

import workflow

CHECK = '''def check(m):
    main = m["x052main"]
    assert m["json"].VALUE == 1, "the job's own json.py loads"
    assert main.TEXT == "[1]", "a neighbour gets the library json"
    assert main.NAME == "LATIN CAPITAL LETTER A", "a neighbour gets the library unicodedata"
    assert main.TEST is m["test"], "a neighbour gets the job's test.py"
    assert main.MOD is m["x052mod"], "a neighbour gets the same module by its short name"
'''
MAIN = '''import json
import test
import unicodedata
import x052mod
TEXT = json.dumps([1])
NAME = unicodedata.name("A")
TEST = test
MOD = x052mod
'''
# Python 3.9 has no sys.stdlib_module_names, so "old" removes it before the generated check runs.
RUNNER = '''import sys
if sys.argv[1] == "old":
    vars(sys).pop("stdlib_module_names", None)
exec(compile(open("CHECK.py", encoding="utf-8").read(), "CHECK.py", "exec"))
'''


def test_x052_subfolder_check_runs_without_stdlib_module_names(tmp_path):
    package = tmp_path / "x052pkg"
    package.mkdir()
    names = ["json", "unicodedata", "test", "x052mod"]
    for name in names:
        (package / f"{name}.py").write_text("VALUE = 1\n", encoding="utf-8")
    (package / "x052main.py").write_text(MAIN, encoding="utf-8")
    files = [f"x052pkg/{name}.py" for name in [*names, "x052main"]]
    script = workflow.LOADER.replace("@FILES@", ascii(files)) + CHECK + workflow.CALL
    (tmp_path / "CHECK.py").write_text(script, encoding="utf-8")
    for version in ("current", "old"):
        proc = subprocess.run(
            [sys.executable, "-I", "-B", "-c", RUNNER, version],
            cwd=tmp_path,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{version}: {proc.stderr}"
