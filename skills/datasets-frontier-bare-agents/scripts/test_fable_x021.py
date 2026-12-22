from pathlib import Path

import run_chain


def test_x021_put_without_write_text_newline(tmp_path, monkeypatch):
    # Python 3.9's Path.write_text takes no newline=; stand in its signature for the modern one.
    def write_text_39(self, data, encoding=None, errors=None):
        with self.open("w", encoding=encoding, errors=errors) as f:
            return f.write(data)

    monkeypatch.setattr(Path, "write_text", write_text_39)
    p = tmp_path / "sub" / "x.md"
    run_chain.put(p, "a\nb\n")
    assert p.read_bytes() == b"a\nb\n"
