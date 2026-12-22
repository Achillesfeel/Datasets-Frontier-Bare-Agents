"""Offline test for X013: platform profiles the kernel writes that the saver table did not know."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("calibrate", Path(__file__).with_name("calibrate.py"))
cal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cal)


def _sysfs(base, name, profile, choices):
    root = base / name
    acpi = root / "firmware" / "acpi"
    acpi.mkdir(parents=True)
    (acpi / "platform_profile").write_text(profile + "\n", encoding="ascii")
    if choices:
        (acpi / "platform_profile_choices").write_text(choices + "\n", encoding="ascii")
    return root


def test_x013_kernel_profiles_quiet_and_balanced_performance(tmp_path):
    # Firmware with no low-power choice: Power Saver is written as "quiet".
    root = _sysfs(tmp_path, "a", "quiet", "quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is True
    # The same through an explicit profile path.
    own = root / "firmware" / "acpi" / "platform_profile"
    assert cal.linux_power(tmp_path / "nowhere", profile_file=own)["battery_saver"] is True
    # balanced-performance is a measured "not saver", not an unknown.
    root = _sysfs(tmp_path, "b", "balanced-performance", "low-power balanced balanced-performance performance")
    assert cal.linux_power(root)["battery_saver"] is False
    # Where low-power exists, quiet is not the saver setting: it stays unknown.
    root = _sysfs(tmp_path, "c", "quiet", "low-power quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is None
    # Without a readable choices file, quiet stays unknown too.
    root = _sysfs(tmp_path, "d", "quiet", "")
    assert cal.linux_power(root)["battery_saver"] is None
    # Known values are unchanged.
    root = _sysfs(tmp_path, "e", "low-power", "low-power balanced performance")
    assert cal.linux_power(root)["battery_saver"] is True
    root = _sysfs(tmp_path, "f", "balanced", "quiet balanced performance")
    assert cal.linux_power(root)["battery_saver"] is False
