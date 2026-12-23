from conftest import fake_editor
from myweb import editor
from myweb.config import Config


def test_command_precedence(tmp_path):
    cfg = Config(site=tmp_path)
    assert editor.command(cfg, {}) == ["vi"]
    assert editor.command(cfg, {"VISUAL": "code -w"}) == ["code", "-w"]
    assert editor.command(cfg, {"VISUAL": "code -w", "EDITOR": "nano"}) == ["nano"]
    cfg.editor = ["emacsclient", "-c"]
    assert editor.command(cfg, {"EDITOR": "nano"}) == ["emacsclient", "-c"]
    assert editor.is_emacsclient(cfg.editor) and not editor.is_emacsclient(["nano"])


def test_open_live_runs_plain_editor(tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    cfg = Config(site=tmp_path, editor=[fake_editor(tmp_path, f'echo "$1" > {seen}')])
    target = tmp_path / "a.org"
    target.write_text("x")
    assert editor.open_live(cfg, target) == (False, "")
    assert seen.read_text().strip() == str(target)
