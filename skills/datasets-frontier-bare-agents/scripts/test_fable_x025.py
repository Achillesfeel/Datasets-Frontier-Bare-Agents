import importlib.util
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
spec = importlib.util.spec_from_file_location("run_oneshot", Path(__file__).with_name("run_oneshot.py"))
ro = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ro)

APPLEDOUBLE = b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X        " + b"\x00" * 16 + b"com.apple.quarantine"


def test_x025_macos_companion_files_are_not_packets(tmp_path):
    (tmp_path / "pack.md").write_text("real packet\n", encoding="utf-8")
    (tmp_path / "._pack.md").write_bytes(APPLEDOUBLE)
    (tmp_path / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1" + b"\x00" * 32)
    (tmp_path / "._notes.md").write_text("a real text packet with an odd name\n", encoding="utf-8")

    default = [p.name for p in ro.packet_list(None, str(tmp_path), "*.md")]
    assert "._pack.md" not in default, "the AppleDouble companion was taken as a packet"
    assert default == ["._notes.md", "pack.md"]

    everything = [p.name for p in ro.packet_list(None, str(tmp_path), "*")]
    assert ".DS_Store" not in everything and "._pack.md" not in everything
    assert everything == ["._notes.md", "pack.md"]
