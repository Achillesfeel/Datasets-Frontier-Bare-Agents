"""C259: the environment run_oneshot.main itself hands a one-shot worker, read from what the worker received.

No claude call: the claude command is swapped for test_launcher_fixes.py's Python stand-in, and the probe is
answered here. Run with: python -m pytest -q test_review_bare_tests_launcher_fixes_56.py
"""
import json
import sys
from unittest import mock

import test_launcher_fixes as lf


class OneshotMainWorkerEnv(lf.Base):
    def test_main_gives_the_worker_the_allow_list_and_the_pass_env_name(self):
        probed = {}
        (self.dir / "s.md").write_text("s", encoding="utf-8")
        (self.dir / "p.md").write_text("p", encoding="utf-8")
        out = self.dir / "out"

        def probe(cmd, env, timeout):   # the probe passes, so main goes on to start the worker
            probed["env"] = env
            return {"input_tokens": 7, "cost_usd": None}

        with mock.patch.object(lf.ro, "probe", probe), \
                mock.patch.object(lf.ro, "oneshot_cmd", lambda *a: [sys.executable, "-c", lf.ONESHOT_CHILD]), \
                mock.patch.object(lf.ro.shutil, "which", lambda name: "/usr/bin/claude"), \
                mock.patch("sys.stderr"):
            code = lf.ro.main(["--prompt-file", str(self.dir / "s.md"), "--packet", str(self.dir / "p.md"),
                               "--model", "haiku", "--budget-usd", "1", "--out-dir", str(out),
                               "--pass-env", "MY_EXTRA", "--pass-env", "CLAUDECODE"])
        self.assertEqual(code, 0)
        answer, = (p for p in out.glob("*.md"))
        # GH_TOKEN, the session's own names and the rest are in os.environ here (Base), so a full copy shows.
        self.check_env(json.loads(answer.read_text(encoding="utf-8"))["env"], extra_passed=True)
        self.check_env((n.upper() for n in probed["env"]), extra_passed=True)
