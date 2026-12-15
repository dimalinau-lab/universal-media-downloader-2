"""Offline regressions for Windows updates through 3.5.4."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from PyQt6.QtWidgets import QMessageBox

from app import update_checker as updates
from app.queue_store import is_retryable_download_error
from app.stream_helper import StreamResolverHelper
from app.translation import Translator


def test_installer_does_not_sweep_unrelated_files():
    root = Path(__file__).resolve().parents[1]
    script = (root / "installer.iss").read_text(encoding="utf8")
    assert "[InstallDelete]" not in script
    assert 'DestName: "{#MyLegacyAliasExeName}"' in script
    assert "Check: IsAppUpdate" in script
    assert "WizardSilent" in script and "{param:UMDUPDATE|0}" in script
    assert "os.listdir(base_dir)" not in (root / "main.py").read_text(encoding="utf8")


def test_setup_targets_existing_directory_and_requests_app_restart(monkeypatch):
    folder = r"D:\Windows3.0.UMD"
    popen = Mock()
    qt = Mock()
    monkeypatch.setattr(updates, "get_base_dir", lambda: folder)
    monkeypatch.setattr(updates.subprocess, "Popen", popen)
    monkeypatch.setattr(updates, "QApplication", qt)
    assert updates.apply_installer_update("Setup.exe")
    args, = popen.call_args.args
    assert args[0] == "Setup.exe"
    assert {"/NORESTART", "/NORESTARTAPPLICATIONS", "/SILENT", "/UMDUPDATE=1",
            f"/DIR={folder}"} <= set(args)
    qt.instance.return_value.quit.assert_called_once()
    qt.reset_mock()
    popen.side_effect = OSError("cancelled")
    assert not updates.apply_installer_update("Setup.exe")
    qt.instance.return_value.quit.assert_not_called()


@pytest.mark.parametrize("installed", [False, True])
def test_missing_package_cannot_switch_install_mode(monkeypatch, installed):
    dialog = Mock(is_installer=installed)
    dialog.app_update = {"installer_asset": None if installed else {"name": "Setup.exe"},
                         "portable_asset": {"name": "Portable.zip"} if installed else None}
    warning = Mock()
    monkeypatch.setattr(updates.QMessageBox, "warning", warning)
    updates.ModernUpdateDialog._start_app_download(dialog)
    warning.assert_called_once()
    dialog.thread_pool.start.assert_not_called()


def test_portable_destination_named_setup_and_launch_failure(monkeypatch):
    dialog = Mock(is_installer=False)
    launch = Mock(return_value=False)
    critical = Mock()
    monkeypatch.setattr(updates, "apply_portable_update", launch)
    monkeypatch.setattr(updates, "apply_installer_update", Mock(side_effect=AssertionError))
    monkeypatch.setattr(updates.QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(updates.QMessageBox, "critical", critical)
    path = r"C:\setup files\Windows_UMD_Portable.zip"
    updates.ModernUpdateDialog._on_app_download_completed(dialog, True, path)
    launch.assert_called_once_with(path)
    critical.assert_called_once()
    dialog.accept.assert_not_called()


@pytest.mark.parametrize("members", [
    ["_internal/ffmpeg.exe"], ["one.exe", "two.exe", "_internal/version"],
    ["Windows3.3.UMD.exe"], ["data/portable.dat"],
])
def test_incomplete_portable_archive_preserves_executable(tmp_path, monkeypatch, members):
    exe = tmp_path / "Windows3.3.UMD.exe"
    exe.write_bytes(b"working")
    (tmp_path / "_internal").mkdir()
    archive = tmp_path / "Portable.zip"
    with ZipFile(archive, "w") as z:
        for member in members:
            z.writestr(member, b"placeholder")
    monkeypatch.setattr(updates, "sys", SimpleNamespace(frozen=True, executable=str(exe), argv=[]))
    launch = Mock()
    monkeypatch.setattr(updates.subprocess, "Popen", launch)
    assert not updates.apply_portable_update(str(archive))
    launch.assert_not_called()
    assert exe.read_bytes() == b"working"


def test_copy_failure_prevents_restart_and_preserves_stage():
    script = updates.build_onedir_updater_script(123, "stage", "Папка программы", "UMD.exe")
    assert script.index("chcp 65001") < script.index("Папка программы")
    assert script.index("robocopy") < script.index("if errorlevel 8 exit /b 1") < script.index("rmdir") < script.index("start ")
    assert "browser_profile" in script


@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
@pytest.mark.parametrize("message,key", [
    ("[vk] This clip was deleted and is unavailable.", "error_media_deleted"),
    ("[facebook] 10155529876156509: Cannot parse data;", "error_media_parse"),
])
def test_platform_error_is_localized_and_not_retried(lang, message, key):
    tr = Translator()
    tr.set_language(lang)
    assert not is_retryable_download_error(message)
    assert StreamResolverHelper.format_user_friendly_error(message, tr) == tr.translate(key)
    assert tr.translate(key) != key


def test_github_error_does_not_report_current_version(monkeypatch):
    github = Mock(status_code=503)
    github.raise_for_status.side_effect = RuntimeError("HTTP 503")
    monkeypatch.setattr("requests.get", Mock(side_effect=[github, Mock(status_code=204)]))
    worker = updates.CheckAllUpdatesWorker()
    errors, current = [], Mock()
    worker.signals.check_failed.connect(errors.append)
    worker.signals.no_updates.connect(current)
    worker.run()
    current.assert_not_called()
    assert errors and "HTTP 503" in errors[0]


def test_portable_stages_root_exe_instead_of_media_tool(tmp_path, monkeypatch):
    root = tmp_path / "Приложение 3.5.2"
    (root / "_internal").mkdir(parents=True)
    exe = root / "Legacy.exe"
    exe.write_bytes(b"existing")
    archive = tmp_path / "Portable.zip"
    with ZipFile(archive, "w") as z:
        z.writestr("_internal/bin/ffmpeg.exe", b"tool")
        z.writestr("Windows3.3.UMD.exe", b"new")
        z.writestr("data/portable.dat", b"")
    monkeypatch.setattr(updates, "sys", SimpleNamespace(frozen=True, executable=str(exe), argv=[]))
    monkeypatch.setattr(updates.tempfile, "tempdir", str(tmp_path))
    launch, qt = Mock(), Mock()
    monkeypatch.setattr(updates.subprocess, "Popen", launch)
    monkeypatch.setattr(updates, "QApplication", qt)
    assert updates.apply_portable_update(str(archive))
    stage, = tmp_path.glob("umd_update_*")
    assert (stage / exe.name).read_bytes() == b"new"
    assert exe.read_bytes() == b"existing"
    script = Path(launch.call_args.args[0][-1]).read_bytes()
    assert str(exe).encode("utf8") in script
    assert b"\r\r\n" not in script
    qt.instance.return_value.quit.assert_called_once()


def test_update_digest_mismatch_is_reported_before_install(tmp_path, monkeypatch):
    response = Mock(headers={"content-length": "4"})
    response.iter_content.return_value = [b"test"]
    monkeypatch.setattr("requests.get", Mock(return_value=response))
    monkeypatch.setattr(updates.tempfile, "tempdir", str(tmp_path))
    worker = updates.AppDownloadWorker("https://example.org/Setup.exe", "Setup.exe", "0" * 64)
    results = []
    worker.signals.completed.connect(lambda ok, msg: results.append(ok))
    worker.run()
    assert results == [False] and not (tmp_path / "Setup.exe").exists()


def test_portable_batch_preserves_literal_paths():
    target = r"D:\Приложение %APPDATA% !"
    script = updates.build_onedir_updater_script(123, "stage", target, target + r"\UMD.exe")
    assert "DisableDelayedExpansion" in script
    assert "%%APPDATA%%" in script
    assert 'start "" /D "%DST%" "%EXE%"' in script


@pytest.mark.parametrize("reverse", [False, True])
def test_release_prefers_portable_zip_over_other_assets(monkeypatch, reverse):
    names = ["UMD_Setup.exe", "UMD_Portable.zip", "UMD_Portable.exe", "Setup-notes.txt", "other.zip"]
    assets = [{"name": name, "digest": "sha256:" + "a" * 64} for name in names]
    github = Mock(status_code=200)
    github.json.return_value = {"tag_name": "v99.0", "assets": assets[::-1] if reverse else assets}
    monkeypatch.setattr("requests.get", Mock(side_effect=[github, Mock(status_code=204)]))
    worker = updates.CheckAllUpdatesWorker()
    found = []
    worker.signals.app_update_available.connect(found.append)
    worker.run()
    assert found[0]["installer_asset"]["name"] == "UMD_Setup.exe"
    assert found[0]["portable_asset"]["name"] == "UMD_Portable.zip"
