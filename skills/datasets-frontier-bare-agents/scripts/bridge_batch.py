"""Ask prefetch's bridge many things in one run, so a doer spends one turn on them, not one turn a request.

A doer granted Write and Bash writes its questions into one JSON file, runs this once, and reads one answer.
Every request is one the bridge itself takes, and gets the answer `bridge.py` would print for it.

  python3 bridge_batch.py --bridge BRIDGE INDEX REQUESTS.json
On Windows, type `python` in place of `python3`, here and in the examples.

Examples:
  python3 bridge_batch.py --bridge "<prefetch skill>/scripts/bridge.py" "LANE/index" asks.json
  python3 bridge_batch.py --bridge "<prefetch skill>/scripts/bridge.py" "LANE/index" asks.json > answers.md
INDEX is the full path to the `index` folder inside a Prefetch lane (the one holding LIVE.json); keep the lane
outside the project.

REQUESTS.json is a list (or one object) of these:
  {"do": "confirm", "path": "src/a.py", "line": 12, "quote": "words copied from that line"}
  {"do": "lines",   "path": "src/a.py", "first": 1, "last": 40}
  {"do": "find",    "text": "exact text", "limit": 20}
  {"do": "ask",     "report": "plain words", "max_bytes": 24000}
  {"do": "copies",  "path": "src/a.py"}
Only these read-only requests are taken; status, refresh and stop are not.
The answer, on standard output, has one part for each request, in order: `## Request N: <do> [TOKEN]`, then the answer.
TOKEN is 32 hex digits, new each run and the same in every header; the first line of the output is a real header,
so a line in an answer that lacks that token is not a header. Answers stay word for word.
A request that is malformed or that the holder refuses gets REFUSED on one line in its part, and the rest go on.

The bridge's `call` is loaded once and every request asked in this process, the way run_chain.py confirms picks.
A bridge that cannot be loaded safely runs as one `bridge.py` process for each request; the answers are the same.
Exit codes: 0 every request has its part; 2 bad usage or a file that is not JSON; 3 the live index is not live.
"""
import argparse
import contextlib
import io
import json
import re
import secrets
import subprocess
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_chain import load_bridge  # noqa: E402

NEEDS = {"confirm": ("path", "line", "quote"), "lines": ("path", "first", "last"), "find": ("text",),
         "ask": ("report",), "copies": ("path",)}


class NotLive(Exception):
    pass


class Refused(Exception):
    pass


def label(req):
    """The request's `do` on one line, so a malformed one cannot forge another part of the answer."""
    return " ".join(str(req.get("do") if isinstance(req, dict) else None).split())


def words(req, key):
    value = req[key]
    if not isinstance(value, str) or not value.strip():
        raise Refused(f"`{key}` must be text that is not blank")
    return value


def whole(req, key, default=None):
    """A whole number of 1 or more; digits in quotes are taken too, as bridge.py's command line takes them."""
    value = req.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise Refused(f"`{key}` must be a whole number")
    try:
        number = int(value)
    except ValueError:
        raise Refused(f"`{key}` must be a whole number") from None
    if number < 1:
        raise Refused(f"`{key}` must be 1 or more")
    return number


def payload(req):
    do = req.get("do") if isinstance(req, dict) else None
    if not isinstance(do, str) or do not in NEEDS:
        raise Refused(f"`{label(req)}` is not a request this takes; it takes {', '.join(NEEDS)}")
    missing = [k for k in NEEDS[do] if k not in req]
    if missing:
        raise Refused(f"a {do} request needs {', '.join(NEEDS[do])}; it has no {', '.join(missing)}")
    if do == "confirm":
        return do, {"path": words(req, "path"), "line": whole(req, "line"), "quote": words(req, "quote")}
    if do == "lines":
        p = {"path": words(req, "path"), "first": whole(req, "first"), "last": whole(req, "last")}
        if p["last"] < p["first"]:
            raise Refused("`last` must not be before `first`")
        return do, p
    if do == "find":
        return do, {"text": words(req, "text"), "limit": whole(req, "limit", 20)}
    if do == "ask":
        return do, {"report": words(req, "report"), "max_bytes": whole(req, "max_bytes", 24000)}
    return do, {"path": words(req, "path")}


def shown(do, p, out):
    """What bridge.py prints for this request, line for line."""
    if do == "confirm":
        rows = [("CONFIRMED" if out.get("confirmed") else "NOT CONFIRMED")
                + (" on that exact line" if out.get("on_that_exact_line") else "") + f": {out.get('note', '')}"]
        return rows + [f"{n:5}  {s}" for n, s in out.get("lines", [])]
    if do == "lines":
        return [f"{p['path']}: {out.get('note', '')}"] + [f"{n:5}  {s}" for n, s in out.get("lines", [])]
    if do == "find":
        return [f"{out['places_in_all']} places in all; showing {len(out['shown'])} distinct"] + [
            f"{h['path']}:{h['line']}  {h['text']}"
            + (f"   ({h['identical_places']} identical places)" if h["identical_places"] > 1 else "")
            for h in out["shown"]]
    if do == "ask":
        return [out["packet"]]
    return [json.dumps(out, indent=1)]


def busy(*printed):
    """Whether the bridge said the holder is live but busy: it exits 3 for that too, and a busy holder is not gone."""
    for text in printed:
        for chunk in (text, *text.splitlines()):
            try:
                said = json.loads(chunk)
            except (ValueError, RecursionError):
                continue
            if isinstance(said, dict) and said.get("busy") is True:
                return True
    return False


BUSY = "the holder is live but busy; ask this one again, and do not start a second holder"


def in_process(mod, index, do, p):
    said, err = io.StringIO(), io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(err):
            out = mod.call(index, "/" + do, p)
        return "\n".join(shown(do, p, out)) + "\n"
    except SystemExit as exc:
        # The reason may be on standard output, on standard error, or be the exit code itself.
        why = (said.getvalue().strip() or " ".join(err.getvalue().split())[-300:]
               or (exc.code if isinstance(exc.code, str) else ""))
        if exc.code == 3:
            if busy(said.getvalue(), err.getvalue()):
                raise Refused(BUSY)
            raise NotLive(why)
        raise Refused(f"the holder refused: {' '.join(why.split())[:300]}")
    except (urllib.error.HTTPError, LookupError, AttributeError) as exc:
        # The holder did answer (an HTTPError is an OSError too), so only this request is refused.
        raise Refused(f"the bridge failed: {type(exc).__name__}: {' '.join(str(exc).split())[:300]}") from None
    except OSError as exc:  # the holder cannot be reached, so the requests after this one would fail too
        raise NotLive(f"{type(exc).__name__}: {' '.join(str(exc).split())}") from None
    finally:
        sys.stderr.write(err.getvalue())  # the bridge's own warnings still reach standard error


def by_process(bridge, index, do, p):
    args = {"confirm": [p.get("path"), str(p.get("line")), p.get("quote")],
            "lines": [p.get("path"), str(p.get("first")), str(p.get("last"))],
            "find": [p.get("text"), "--limit", str(p.get("limit"))],
            "ask": [p.get("report"), "--max-bytes", str(p.get("max_bytes"))],
            "copies": [p.get("path")]}[do]
    try:
        r = subprocess.run([sys.executable, "-I", "-B", str(bridge), str(index), do, *args], capture_output=True,
                           timeout=660, stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:  # longer than bridge.py's own 600, so a hung holder: stop, do not wait again
        raise NotLive("the bridge did not answer in 660 seconds") from None
    except OSError as exc:  # for one, a request too long for a command line
        raise Refused(f"the bridge could not be started: {' '.join(str(exc).split())[:300]}") from None
    text = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    # Usage errors and tracebacks go to standard error and end with the reason; one line cannot forge a part.
    why = text.strip()[:300] or " ".join(r.stderr.decode("utf-8", "replace").split())[-300:]
    if r.returncode == 3:
        if busy(text, r.stderr.decode("utf-8", "replace")):
            raise Refused(BUSY)
        raise NotLive(why)
    if r.returncode == 2:
        # bridge.py prints its usage on standard output for a verb or flag it lacks; only a reason comes first.
        why = "it did not take this form of request and may be an older Prefetch: " + (
            (text.strip().splitlines() or [""])[0][:300] or why)
    last = (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1]
    if r.returncode == 1 and re.match(r"(?:\w+\.)*(?:TimeoutError|timeout|Connection\w*Error|RemoteDisconnected|URLError)(?::|$)", last):
        raise NotLive(why)  # an older bridge.py ends this way when the holder is gone or hangs: the next request would too
    if r.returncode != 0:
        raise Refused(f"the bridge exited {r.returncode}: {' '.join(why.split())}")
    return text


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    about, mark, rest = (__doc__ or "").partition("\nREQUESTS.json")  # python -OO strips the docstring
    ap = argparse.ArgumentParser(prog="bridge_batch.py", description=about, epilog=mark.lstrip("\n") + rest,
                                 formatter_class=argparse.RawDescriptionHelpFormatter, usage=argparse.SUPPRESS)
    ap.add_argument("--bridge", required=True, help="the path to prefetch's bridge.py")
    ap.add_argument("index", help="the live index folder")
    ap.add_argument("requests", help="a JSON file: a list of requests, or one")
    a = ap.parse_args(argv)
    if not Path(a.bridge).is_file():
        ap.error(f"no bridge at {a.bridge}")
    try:
        reqs = json.loads(Path(a.requests).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, RecursionError) as exc:
        print(f"bridge_batch: {a.requests} is not a JSON file it can read: {exc}", file=sys.stderr)
        return 2
    if isinstance(reqs, dict):
        reqs = [reqs]
    if not isinstance(reqs, list):
        print("bridge_batch: the file must hold a list of requests, or one request", file=sys.stderr)
        return 2
    mod = load_bridge(a.bridge)
    token = secrets.token_hex(16)  # new each run, so a line inside an answer cannot pass for a header
    for n, req in enumerate(reqs, 1):
        do = label(req)
        try:
            verb, p = payload(req)
            text = in_process(mod, a.index, verb, p) if mod else by_process(a.bridge, a.index, verb, p)
        except NotLive as exc:
            print(flush=True)
            why = " ".join(str(exc).split())[:300]  # the bridge's standard output may be many lines
            print(f"bridge_batch: the live index {a.index} is not live, at request {n}: {why}",
                  file=sys.stderr)
            return 3
        except (Refused, ValueError, TypeError) as exc:
            text = f"REFUSED: {' '.join(str(exc).split())}\n"
        except Exception as exc:  # anything else one request raised: that request is refused and the rest go on
            text = f"REFUSED: {' '.join(f'{type(exc).__name__}: {exc}'.split())[:300]}\n"
        # Printed as soon as it is had: a run stopped part-way keeps the answers it already has.
        print(("\n" if n > 1 else "") + f"## Request {n}: {do} [{token}]\n{text}", end="", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
