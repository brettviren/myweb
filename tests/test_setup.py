from click.testing import CliRunner

from myweb import setup as setting
from myweb.cli import cli
from myweb.config import Config


def test_sync_units(tmp_path):
    units = setting.sync_systemd(Config(site=tmp_path, sync={"root": "~/keep"}), "*-*-* 03:00", tmp_path)
    assert [u.path.name for u in units] == ["myweb-sync.service", "myweb-sync.timer"]
    service, timer = (u.text for u in units)
    assert "ExecStart=" in service and service.rstrip().endswith("sync --quiet")
    assert "OnCalendar=*-*-* 03:00" in timer and "Persistent=true" in timer and "RandomizedDelaySec" in timer
    assert all(u.text.startswith(setting.MARK) for u in units)
    line = setting.sync_cron_line("17 3 * * *")
    assert line.startswith("17 3 * * * PATH=") and line.endswith(f"{setting.MARK} @sync")


def test_setup_sync_cli(site, tmp_path):
    conf = tmp_path / "c.toml"
    conf.write_text(f'site = "{site}"\n')
    unitdir = tmp_path / "units"
    out = CliRunner().invoke(cli, ["-c", str(conf), "setup", "systemd", "--sync", "--unitdir", str(unitdir)])
    assert out.exit_code == 0 and (unitdir / "myweb-sync.timer").exists(), out.output
    assert "enable --now myweb-sync.timer" in out.output
    out = CliRunner().invoke(cli, ["-c", str(conf), "setup", "git", "--sync"])
    assert out.exit_code == 1 and "not git hooks" in out.output
