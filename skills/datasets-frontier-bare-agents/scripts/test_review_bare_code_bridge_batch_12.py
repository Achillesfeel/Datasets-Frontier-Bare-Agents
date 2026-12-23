"""Offline tests for bridge_batch.py: one for each reviewed fault C120 to C122. No holder, no model, no network.

Every bridge here is a small stand-in written into tmp_path; prefetch's own bridge.py is not in this repository.
Run with: python -m pytest -q test_review_bare_code_bridge_batch_12.py
"""
import json
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bridge_batch  # noqa: E402

BUSY = {"live": True, "busy": True, "note": "the holder is busy; ask again, do not start a second holder"}

# What bridge.py's main does with a verb it does not know: usage on standard output, exit 2.
USAGE_BRIDGE = '''"""Ask the live index one thing.

  python3 bridge.py INDEX status
  python3 bridge.py INDEX confirm PATH LINE QUOTE
SECOND-LINE-OF-USAGE and more of the docstring that says nothing about this request.
"""
import sys
if sys.argv[3] == "reason-first":
    print("lines needs FIRST and LAST as whole numbers")
print(__doc__)
sys.exit(2)
'''

# What bridge.py's call does when the holder is alive but slow: the note as JSON, then exit 3.
BUSY_BRIDGE = f'''import json
import sys


def call(index, path, payload):
    if payload.get("path") == "gone":
        print("no LIVE.json in " + str(index))
        sys.exit(3)
    if payload.get("path") == "slow":
        print(json.dumps({BUSY!r}))
        print("ask again, do not start a second holder", file=sys.stderr)
        sys.exit(3)
    return {{"path": payload.get("path")}}


if __name__ == "__main__":
    call(sys.argv[1], "/" + sys.argv[2], {{"path": sys.argv[3]}})
    print("answered " + sys.argv[3])
'''

# Answers the first request at once and never the second, as a holder that waits its 600 seconds would.
HANGING_BRIDGE = '''import time


def call(index, path, payload):
    if payload["path"] == "second":
        time.sleep(100)
    return {"copies_of": payload["path"]}
'''


def write(tmp_path, source, requests=None):
    bridge = tmp_path / "bridge.py"
    bridge.write_text(source, encoding="utf-8")
    asks = tmp_path / "asks.json"
    asks.write_text(json.dumps(requests or []), encoding="utf-8")
    return bridge, asks


def refusal(bridge, tmp_path, path):
    with pytest.raises(bridge_batch.Refused) as caught:
        bridge_batch.by_process(bridge, tmp_path, "copies", {"path": path})
    return str(caught.value)


def test_c120_usage_on_exit_2_names_an_older_prefetch_not_the_docstring(tmp_path):
    bridge, _ = write(tmp_path, USAGE_BRIDGE)
    said = refusal(bridge, tmp_path, "src/a.py")
    assert said.startswith("the bridge exited 2: ")
    assert "older Prefetch" in said, said
    # Only the first line of what the bridge printed; the rest of its usage is noise.
    assert "Ask the live index one thing." in said
    assert "SECOND-LINE-OF-USAGE" not in said and "bridge.py INDEX" not in said, said
    assert "\n" not in said


def test_c120_a_reason_printed_before_the_usage_is_still_quoted(tmp_path):
    bridge, _ = write(tmp_path, USAGE_BRIDGE)
    said = refusal(bridge, tmp_path, "reason-first")
    assert said.endswith("lines needs FIRST and LAST as whole numbers"), said
    assert "older Prefetch" in said, said


def test_c121_busy_holder_by_process_is_a_refusal_not_a_dead_index(tmp_path):
    bridge, _ = write(tmp_path, BUSY_BRIDGE)
    said = refusal(bridge, tmp_path, "slow")  # NotLive here is the fault
    assert "busy" in said and "ask" in said and "second holder" in said, said
    # Exit 3 without the busy note is still a holder that is not there.
    with pytest.raises(bridge_batch.NotLive):
        bridge_batch.by_process(bridge, tmp_path, "copies", {"path": "gone"})


def test_c121_busy_holder_in_process_is_a_refusal_not_a_dead_index(tmp_path):
    bridge, _ = write(tmp_path, BUSY_BRIDGE)
    mod = bridge_batch.load_bridge(bridge)
    assert mod is not None
    with pytest.raises(bridge_batch.Refused) as caught:
        bridge_batch.in_process(mod, tmp_path, "copies", {"path": "slow"})
    assert "busy" in str(caught.value) and "second holder" in str(caught.value)
    with pytest.raises(bridge_batch.NotLive):
        bridge_batch.in_process(mod, tmp_path, "copies", {"path": "gone"})


@pytest.mark.parametrize("loaded", [True, False], ids=["in_process", "by_process"])
def test_c121_one_busy_request_does_not_stop_the_batch(tmp_path, monkeypatch, capsys, loaded):
    bridge, asks = write(tmp_path, BUSY_BRIDGE, [{"do": "copies", "path": "slow"}, {"do": "copies", "path": "b"}])
    if not loaded:
        monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: None)
    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(asks)])
    got = capsys.readouterr()
    out = re.sub(r" \[[0-9a-f]{32}\]", "", got.out)
    assert code == 0, got.err
    assert out.startswith("## Request 1: copies\nREFUSED: "), out
    assert "busy" in out.splitlines()[1]
    assert "\n## Request 2: copies\n" in out and "REFUSED" not in out.split("## Request 2")[1], out
    assert "is not live" not in got.err


def test_c121_a_holder_that_is_gone_still_stops_the_batch_with_3(tmp_path, capsys):
    bridge, asks = write(tmp_path, BUSY_BRIDGE, [{"do": "copies", "path": "a"}, {"do": "copies", "path": "gone"},
                                                {"do": "copies", "path": "c"}])
    code = bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(asks)])
    got = capsys.readouterr()
    assert code == 3
    assert "is not live, at request 2" in got.err
    assert got.out.count("## Request") == 1 and got.out.endswith('}\n\n')  # the bytes it printed before the fix


def test_c122_an_answer_is_on_standard_output_before_the_next_request_ends(tmp_path):
    bridge, asks = write(tmp_path, HANGING_BRIDGE, [{"do": "copies", "path": "first"},
                                                   {"do": "copies", "path": "second"}])
    proc = subprocess.Popen([sys.executable, "-I", "-B", str(HERE / "bridge_batch.py"), "--bridge", str(bridge),
                             str(tmp_path), str(asks)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL)
    lines = queue.Queue()

    def read():
        for raw in proc.stdout:
            lines.put(raw.decode("utf-8", "replace"))

    threading.Thread(target=read, daemon=True).start()
    seen = ""
    try:
        while '"copies_of": "first"' not in seen:
            seen += lines.get(timeout=30)  # nothing in 30 s: the answer is held back until the batch ends
    except queue.Empty:
        pass
    finally:
        proc.kill()  # what the doer's time limit does to it
        proc.wait(timeout=30)
        proc.stdout.close()
        proc.stderr.close()
    assert re.match(r"## Request 1: copies \[[0-9a-f]{32}\]\r?\n", seen), repr(seen)  # a Windows pipe gives CRLF
    assert '"copies_of": "first"' in seen


def test_c122_ctrl_c_keeps_the_answers_already_obtained(tmp_path, monkeypatch, capsys):
    bridge, asks = write(tmp_path, "", [{"do": "copies", "path": "first"}, {"do": "copies", "path": "second"}])

    class Stopped:
        @staticmethod
        def call(index, path, payload):
            if payload["path"] == "second":
                raise KeyboardInterrupt
            return {"copies_of": "first"}

    monkeypatch.setattr(bridge_batch, "load_bridge", lambda path: Stopped)
    with pytest.raises(KeyboardInterrupt):
        bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(asks)])
    out = capsys.readouterr().out
    assert out.startswith("## Request 1: copies [") and '"copies_of": "first"' in out, repr(out)


def test_c122_a_whole_batch_prints_the_same_bytes_as_before(tmp_path, monkeypatch, capsys):
    bridge, asks = write(tmp_path, HANGING_BRIDGE, [{"do": "copies", "path": "a"}, {"do": "delete"},
                                                   {"do": "copies", "path": "c"}])
    assert bridge_batch.main(["--bridge", str(bridge), str(tmp_path), str(asks)]) == 0
    out = re.sub(r" \[[0-9a-f]{32}\]", "", capsys.readouterr().out)
    refused = "REFUSED: `delete` is not a request this takes; it takes confirm, lines, find, ask, copies\n"
    assert out == ('## Request 1: copies\n{\n "copies_of": "a"\n}\n\n## Request 2: delete\n' + refused
                   + '\n## Request 3: copies\n{\n "copies_of": "c"\n}\n')
