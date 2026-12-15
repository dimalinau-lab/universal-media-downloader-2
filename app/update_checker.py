import os
import re
import sys
import hashlib
import shutil
import logging
import subprocess
import tempfile
import zipfile
import time
from packaging import version
from PyQt6.QtCore import QObject, pyqtSignal, QRunnable, Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel,
    QProgressBar, QTextEdit, QMessageBox, QApplication
)
from qfluentwidgets import (
    PrimaryPushButton, PushButton, FluentIcon, CardWidget
)
from .path_manager import get_base_dir, get_updates_dir, is_dir_writable
from .__version__ import __version__ as APP_VERSION

logger = logging.getLogger(__name__)

GITHUB_REPO_OWNER = "dimalinau-lab"
GITHUB_REPO_NAME = "universal-media-downloader-2"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO_OWNER}/{GITHUB_REPO_NAME}/releases/latest"
PYPI_YTDLP_URL = "https://pypi.org/pypi/yt-dlp/json"
_SHA256_HEX_RE = re.compile(r'^[a-fA-F0-9]{64}$')


def _is_within_directory(base_dir: str, target_path: str) -> bool:
    """Проверяет, что target_path находится строго внутри base_dir (защита от Zip/Tar-Slip)."""
    abs_base = os.path.abspath(base_dir)
    abs_target = os.path.abspath(target_path)
    try:
        return os.path.commonpath([abs_base, abs_target]) == abs_base
    except ValueError:
        return False


def _safe_extract_zip(zf: zipfile.ZipFile, target_dir: str, members: list[str] | None = None):
    """Безопасно извлекает элементы zip-архива в target_dir, блокируя path traversal."""
    names = members if members is not None else zf.namelist()
    for name in names:
        dest_path = os.path.join(target_dir, name)
        if not _is_within_directory(target_dir, dest_path):
            raise ValueError(f"Небезопасный путь в архиве (path traversal): {name}")
    for name in names:
        zf.extract(name, target_dir)


def extract_asset_sha256(asset: dict | None, sha256_sums_text: str = "", filename: str = "") -> str:
    """Извлекает ожидаемый SHA-256 хэш из GitHub asset.digest или текста SHA256SUMS."""
    if isinstance(asset, dict):
        digest = str(asset.get('digest') or '').strip()
        if digest.lower().startswith('sha256:'):
            digest = digest.split(':', 1)[1].strip()
        if _SHA256_HEX_RE.match(digest):
            return digest.lower()
        if not filename:
            filename = str(asset.get('name') or '').strip()

    if sha256_sums_text and filename:
        target_name = os.path.basename(filename).lower()
        for raw_line in sha256_sums_text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 2 and _SHA256_HEX_RE.match(parts[0]):
                listed_name = os.path.basename(parts[-1].lstrip('*')).lower()
                if listed_name == target_name:
                    return parts[0].lower()
    return ""


def verify_file_sha256(file_path: str, expected_sha256: str) -> tuple[bool, str]:
    """Проверяет SHA-256 контрольную сумму скачанного файла."""
    expected = str(expected_sha256 or '').strip().lower()
    if expected.startswith('sha256:'):
        expected = expected.split(':', 1)[1].strip()
    if not expected:
        return True, ""

    if not os.path.isfile(file_path):
        return False, "Файл не найден для проверки контрольной суммы."

    h = hashlib.sha256()
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    actual = h.hexdigest().lower()

    if actual != expected:
        try:
            os.remove(file_path)
        except Exception:
            pass
        return False, f"SHA-256 не совпадает (ожидалось {expected[:12]}..., получено {actual[:12]}...)."
    return True, actual


def is_installer_mode() -> bool:
    """
    Определяет тип развертывания приложения:
    - True: Установленная версия (Inno Setup: есть unins000.exe или папка Program Files только для чтения)
    - False: Портативная версия (Single EXE) или запуск из исходного кода
    """
    base_dir = get_base_dir()
    if os.path.exists(os.path.join(base_dir, "unins000.exe")):
        return True
    if getattr(sys, 'frozen', False) and not is_dir_writable(base_dir):
        return True
    return False


def apply_installer_update(installer_path: str) -> bool:
    """Запускает Inno Setup инсталлятор в тихом режиме с перезапуском приложения."""
    try:
        base_dir = get_base_dir()
        cmd = [
            installer_path,
            "/SILENT",
            "/CLOSEAPPLICATIONS",
            "/NORESTART",
            "/NORESTARTAPPLICATIONS",
            "/UMDUPDATE=1",
            f"/DIR={base_dir}",
        ]
        subprocess.Popen(cmd)
        app = QApplication.instance()
        if app:
            app.quit()
        return True
    except Exception as e:
        logger.error(f"Ошибка запуска инсталлятора: {e}")
        return False


def build_onedir_updater_script(
    pid: int,
    source_dir: str,
    target_dir: str,
    launch_exe: str,
    launch_args: list[str] | None = None,
) -> str:
    """Генерирует Windows .cmd-скрипт, обновляющий onedir-сборку после выхода текущего процесса."""
    # Percent signs in a batch file are expanded even in quoted Windows paths.
    source_dir, target_dir, launch_exe = (
        path.replace("%", "%%") for path in (source_dir, target_dir, launch_exe)
    )
    args_str = " ".join(f'"{a.replace("%", "%%")}"' for a in (launch_args or []))
    return (
        "@echo off\r\n"
        "chcp 65001 >NUL\r\n"
        "setlocal DisableDelayedExpansion\r\n"
        f'set "PID={int(pid)}"\r\n'
        f'set "SRC={source_dir}"\r\n'
        f'set "DST={target_dir}"\r\n'
        f'set "EXE={launch_exe}"\r\n'
        ":wait_loop\r\n"
        'tasklist /FI "PID eq %PID%" 2>NUL | findstr /R "\\<%PID%\\>" >NUL\r\n'
        "if not errorlevel 1 (\r\n"
        "    timeout /t 1 /nobreak >NUL\r\n"
        "    goto wait_loop\r\n"
        ")\r\n"
        'robocopy "%SRC%" "%DST%" /E /IS /IT /R:5 /W:1 /XD data logs updates downloads browser_profile >NUL\r\n'
        'if errorlevel 8 exit /b 1\r\n'
        'rmdir /S /Q "%SRC%" >NUL 2>&1\r\n'
        f'start "" /D "%DST%" "%EXE%" {args_str}\r\n'
        'del "%~f0"\r\n'
    )


def apply_portable_update(new_file_path: str) -> bool:
    """
    Выполняет обновление для портативной версии:
    1. Если запущено из исходного кода Python (dev-режим): защищает системный python.exe,
       сохраняет файл в папку загрузок/темп и предлагает открыть её.
    2. Если запущено в скомпилированном виде (frozen):
       - Для onedir-сборки (наличие _internal) запускает внешний updater-скрипт после выхода процесса,
         чтобы избежать блокировки загруженных DLL/PYD.
       - Для одиночного EXE выполняет In-place Atomic Swap (exe -> exe.old, new -> exe).
    """
    if not getattr(sys, 'frozen', False):
        logger.info(f"Dev-режим: обновление скачано в {new_file_path}")
        msg = QMessageBox()
        msg.setWindowTitle("Обновление скачано")
        msg.setIcon(QMessageBox.Icon.Information)
        msg.setText(
            f"Файл обновления успешно загружен:\n{new_file_path}\n\n"
            "Поскольку сейчас программа запущена из исходного кода Python (режим разработки), "
            "автоматическая замена системного python.exe отключена для защиты рабочего окружения.\n\n"
            "В скомпилированной версии программа обновится автоматически."
        )
        btn_open = msg.addButton("Открыть папку", QMessageBox.ButtonRole.ActionRole)
        msg.addButton("OK", QMessageBox.ButtonRole.AcceptRole)
        msg.exec()
        if msg.clickedButton() == btn_open:
            folder = os.path.dirname(os.path.abspath(new_file_path))
            os.startfile(folder)
        return True

    old_exe = ""
    staging_dir = None
    try:
        current_exe = sys.executable
        base_dir = os.path.dirname(os.path.abspath(current_exe))
        is_onedir = os.path.isdir(os.path.join(base_dir, '_internal'))

        if new_file_path.lower().endswith('.zip'):
            staging_dir = tempfile.mkdtemp(prefix="umd_update_")
            with zipfile.ZipFile(new_file_path, 'r') as zf:
                _safe_extract_zip(zf, staging_dir)
            # A portable ZIP contains one application executable at the root.
            # Nested executables (FFmpeg, Playwright, etc.) are dependencies.
            new_dir = staging_dir
            extracted_exes = [
                entry.path for entry in os.scandir(new_dir)
                if entry.is_file() and entry.name.lower().endswith('.exe')
                and not entry.name.lower().startswith('unins')
            ]
            if len(extracted_exes) != 1:
                raise ValueError("Expected a single application executable at the ZIP root")
            new_exe = extracted_exes[0]
            internal_src = os.path.join(new_dir, '_internal')
            if is_onedir and not os.path.isdir(internal_src):
                raise ValueError("Portable archive is missing _internal")
            if os.path.isdir(internal_src):
                target_exe_in_stage = os.path.join(new_dir, os.path.basename(current_exe))
                if os.path.normcase(new_exe) != os.path.normcase(target_exe_in_stage):
                    os.replace(new_exe, target_exe_in_stage)
                script_text = build_onedir_updater_script(
                    pid=os.getpid(),
                    source_dir=new_dir,
                    target_dir=base_dir,
                    launch_exe=current_exe,
                    launch_args=sys.argv[1:],
                )
                fd, script_path = tempfile.mkstemp(prefix="umd_updater_", suffix=".cmd")
                with os.fdopen(fd, 'w', encoding='utf-8', newline='') as sf:
                    sf.write(script_text)
                flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                subprocess.Popen(['cmd.exe', '/c', script_path], creationflags=flags)
                app = QApplication.instance()
                if app:
                    app.quit()
                return True
            new_file_path = new_exe
        old_exe = current_exe + ".old"
        if os.path.exists(old_exe):
            try:
                os.remove(old_exe)
            except Exception:
                pass

        os.rename(current_exe, old_exe)
        shutil.move(new_file_path, current_exe)
        subprocess.Popen([current_exe] + sys.argv[1:])
        app = QApplication.instance()
        if app:
            app.quit()
        return True
    except Exception as e:
        if staging_dir:
            shutil.rmtree(staging_dir, ignore_errors=True)
        logger.error(f"Ошибка atomic swap для портативной версии: {e}")
        if old_exe and os.path.exists(old_exe) and not os.path.exists(current_exe):
            try:
                os.rename(old_exe, current_exe)
            except Exception:
                pass
        return False


def update_ytdlp_wheel(wheel_url: str, target_dir: str, expected_sha256: str = "") -> tuple[bool, str]:
    """
    Скачивает yt_dlp из GitHub Releases (tar.gz) или PyPI (.whl)
    и распаковывает модуль yt_dlp в изолированную директорию обновлений без pip.
    """
    import requests
    import tarfile
    tmp_archive = ""
    try:
        os.makedirs(target_dir, exist_ok=True)
        fallback_tar_url = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.tar.gz"
        used_fallback = False
        if not wheel_url:
            wheel_url = fallback_tar_url
            used_fallback = True

        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}
        try:
            resp = requests.get(wheel_url, stream=True, timeout=40, headers=headers)
            resp.raise_for_status()
        except Exception:
            if wheel_url != fallback_tar_url:
                wheel_url = fallback_tar_url
                used_fallback = True
                resp = requests.get(wheel_url, stream=True, timeout=40, headers=headers)
                resp.raise_for_status()
            else:
                raise

        is_tar = wheel_url.endswith('.tar.gz') or 'tar.gz' in wheel_url

        with tempfile.NamedTemporaryFile(suffix=".tar.gz" if is_tar else ".whl", delete=False) as tf:
            tmp_archive = tf.name
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    tf.write(chunk)

        if expected_sha256 and not used_fallback:
            ok_hash, hash_msg = verify_file_sha256(tmp_archive, expected_sha256)
            if not ok_hash:
                logger.error(f"Проверка SHA-256 архива yt-dlp провалена: {hash_msg}")
                return False, f"Ошибка целостности пакета yt-dlp: {hash_msg}"

        if is_tar:
            with tarfile.open(tmp_archive, 'r:gz') as tf_obj:
                for member in tf_obj.getmembers():
                    if 'yt_dlp/' in member.name or 'yt_dlp\\' in member.name:
                        idx = member.name.find('yt_dlp')
                        rel_path = member.name[idx:]
                        dest_file = os.path.join(target_dir, rel_path)
                        if not _is_within_directory(target_dir, dest_file):
                            raise ValueError(f"Небезопасный путь в tar-архиве: {member.name}")
                        if member.isdir():
                            os.makedirs(dest_file, exist_ok=True)
                        elif member.isfile():
                            os.makedirs(os.path.dirname(dest_file), exist_ok=True)
                            f_in = tf_obj.extractfile(member)
                            if f_in:
                                with open(dest_file, 'wb') as f_out:
                                    f_out.write(f_in.read())
        else:
            with zipfile.ZipFile(tmp_archive, 'r') as zf:
                members = [
                    m for m in zf.namelist()
                    if m.startswith('yt_dlp/') or m.startswith('yt_dlp\\')
                ]
                _safe_extract_zip(zf, target_dir, members=members)

        if target_dir not in sys.path:
            sys.path.insert(0, target_dir)

        for mod_name in list(sys.modules.keys()):
            if mod_name == 'yt_dlp' or mod_name.startswith('yt_dlp.'):
                del sys.modules[mod_name]

        return True, "Модуль yt-dlp успешно обновлен и готов к работе!"
    except Exception as e:
        logger.error(f"Ошибка распаковки yt-dlp: {e}")
        return False, str(e)
    finally:
        if tmp_archive and os.path.exists(tmp_archive):
            try:
                os.remove(tmp_archive)
            except OSError:
                pass


# ============================================================================
# Сигналы и воркеры
# ============================================================================

class CheckSignals(QObject):
    app_update_available = pyqtSignal(dict)
    ytdlp_update_available = pyqtSignal(dict)
    updates_ready = pyqtSignal()
    no_updates = pyqtSignal()
    check_failed = pyqtSignal(str)


class DownloadSignals(QObject):
    progress = pyqtSignal(int, int, float)  # downloaded, total, speed_kbps
    completed = pyqtSignal(bool, str)       # success, file_path_or_msg


class CheckAllUpdatesWorker(QRunnable):
    """Фоновый воркер одновременной проверки обновлений UMD и yt-dlp."""
    def __init__(self):
        super().__init__()
        self.signals = CheckSignals()

    def run(self):
        app_update = None
        ytdlp_update = None
        has_error = False
        error_msg = ""

        # 1. Проверка обновлений приложения на GitHub Releases
        try:
            import requests
            headers = {
                'Accept': 'application/vnd.github+json',
                'User-Agent': f'UniversalMediaDownloader/{APP_VERSION}'
            }
            resp = requests.get(GITHUB_API_URL, headers=headers, timeout=12)
            resp.raise_for_status()
            if resp.status_code == 200:
                data = resp.json()
                tag = data.get('tag_name', '').lstrip('v')
                if tag and version.parse(tag) > version.parse(APP_VERSION):
                    assets = data.get('assets', [])
                    installer_asset = None
                    portable_asset = None
                    sums_asset = None

                    for asset in assets:
                        name = asset.get('name', '').lower()
                        if name.endswith('.exe') and ('setup' in name or 'installer' in name):
                            installer_asset = asset
                        elif name.endswith('.zip') and 'portable' in name:
                            portable_asset = asset
                        elif name.endswith('.exe') and 'portable' in name and not portable_asset:
                            portable_asset = asset
                        elif 'sha256' in name and name.endswith('.txt'):
                            sums_asset = asset

                    sums_text = ""
                    needs_sums = any(
                        a and not extract_asset_sha256(a)
                        for a in (installer_asset, portable_asset)
                    )
                    if needs_sums and sums_asset and sums_asset.get('browser_download_url'):
                        try:
                            s_resp = requests.get(sums_asset['browser_download_url'], timeout=8)
                            if s_resp.status_code == 200:
                                sums_text = s_resp.text
                        except Exception as sum_err:
                            logger.debug(f"Не удалось скачать SHA256SUMS: {sum_err}")

                    for a in (installer_asset, portable_asset):
                        if isinstance(a, dict):
                            a['expected_sha256'] = extract_asset_sha256(a, sums_text, a.get('name', ''))

                    app_update = {
                        'latest_version': tag,
                        'current_version': APP_VERSION,
                        'release_name': data.get('name') or f"Релиз v{tag}",
                        'changelog': data.get('body') or "Описание изменений отсутствует.",
                        'published_at': data.get('published_at', '')[:10],
                        'html_url': data.get('html_url', ''),
                        'installer_asset': installer_asset,
                        'portable_asset': portable_asset,
                    }
        except Exception as e:
            logger.warning(f"Ошибка проверки GitHub релиза: {e}")
            has_error = True
            error_msg = f"GitHub: {e}"

        # 2. Проверка ядра yt-dlp на PyPI
        try:
            import yt_dlp
            current_ytdlp = getattr(getattr(yt_dlp, 'version', None), '__version__', 'unknown')
            import requests
            resp = requests.get(PYPI_YTDLP_URL, timeout=10, headers={'User-Agent': f'UMD/{APP_VERSION}'})
            if resp.status_code == 200:
                pypi_data = resp.json()
                latest_ytdlp = pypi_data.get('info', {}).get('version', '')
                if latest_ytdlp and current_ytdlp != 'unknown' and version.parse(latest_ytdlp) > version.parse(current_ytdlp):
                    wheel_url = None
                    wheel_sha256 = ""
                    for url_info in pypi_data.get('urls', []):
                        fn = url_info.get('filename', '')
                        if fn.endswith('py3-none-any.whl') or url_info.get('packagetype') == 'bdist_wheel':
                            wheel_url = url_info.get('url')
                            wheel_sha256 = str((url_info.get('digests') or {}).get('sha256') or '').strip()
                            break

                    ytdlp_update = {
                        'current_version': current_ytdlp,
                        'latest_version': latest_ytdlp,
                        'wheel_url': wheel_url or "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.tar.gz",
                        'wheel_sha256': wheel_sha256,
                    }
        except Exception as e:
            logger.warning(f"Ошибка проверки yt-dlp на PyPI: {e}")
            if not has_error:
                error_msg = f"yt-dlp: {e}"
            has_error = True

        # Отправка результатов
        if app_update:
            self.signals.app_update_available.emit(app_update)
        if ytdlp_update:
            self.signals.ytdlp_update_available.emit(ytdlp_update)
        if app_update or ytdlp_update:
            self.signals.updates_ready.emit()
        else:
            if has_error:
                self.signals.check_failed.emit(error_msg)
            else:
                self.signals.no_updates.emit()


class AppDownloadWorker(QRunnable):
    """Потоковый загрузчик бинарника приложения с расчетом скорости и проверкой SHA-256."""
    def __init__(self, download_url: str, target_filename: str, expected_sha256: str = ""):
        super().__init__()
        self.download_url = download_url
        self.target_filename = target_filename
        self.expected_sha256 = expected_sha256
        self.signals = DownloadSignals()

    def run(self):
        import requests
        try:
            dest_dir = tempfile.gettempdir()
            dest_path = os.path.join(dest_dir, self.target_filename)

            resp = requests.get(self.download_url, stream=True, timeout=60, headers={'User-Agent': 'UMD-DownloadWorker'})
            resp.raise_for_status()

            total_size = int(resp.headers.get('content-length', 0))
            downloaded = 0
            start_time = time.time()
            last_emit = 0

            with open(dest_path, 'wb') as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    f.write(chunk)
                    downloaded += len(chunk)

                    now = time.time()
                    if now - last_emit > 0.15:
                        elapsed = max(now - start_time, 0.001)
                        speed_kbps = (downloaded / 1024.0) / elapsed
                        self.signals.progress.emit(downloaded, total_size, speed_kbps)
                        last_emit = now

            if self.expected_sha256:
                ok, check_msg = verify_file_sha256(dest_path, self.expected_sha256)
                if not ok:
                    logger.error(f"Проверка целостности обновления провалена: {check_msg}")
                    try:
                        if os.path.exists(dest_path):
                            os.remove(dest_path)
                    except OSError:
                        pass
                    self.signals.completed.emit(False, f"Ошибка проверки целостности файла:\n{check_msg}")
                    return
            else:
                logger.warning("SHA-256 контрольная сумма недоступна для загруженного обновления; проверка целостности пропущена.")

            self.signals.progress.emit(total_size, total_size, 0)
            self.signals.completed.emit(True, dest_path)
        except Exception as e:
            logger.error(f"Ошибка загрузки обновления: {e}")
            self.signals.completed.emit(False, str(e))


class YtDlpUpdateWorker(QRunnable):
    """Фоновое обновление pure-python ядра yt-dlp."""
    def __init__(self, wheel_url: str, expected_sha256: str = ""):
        super().__init__()
        self.wheel_url = wheel_url
        self.expected_sha256 = expected_sha256
        self.signals = DownloadSignals()

    def run(self):
        target_dir = get_updates_dir()
        success, msg = update_ytdlp_wheel(self.wheel_url, target_dir, expected_sha256=self.expected_sha256)
        self.signals.completed.emit(success, msg)


# ============================================================================
# Современный диалог обновления (Fluent UI)
# ============================================================================

class ModernUpdateDialog(QDialog):
    """Диалог уведомления и управления автообновлением приложения и ядра yt-dlp."""
    def __init__(self, parent, translator, app_update: dict | None, ytdlp_update: dict | None, thread_pool):
        super().__init__(parent)
        self.translator = translator
        self.app_update = app_update
        self.ytdlp_update = ytdlp_update
        self.thread_pool = thread_pool
        self.is_installer = is_installer_mode()

        is_dark = True
        if parent and hasattr(parent, 'settings') and parent.settings:
            is_dark = parent.settings.value('theme', 'dark') == 'dark'

        self.bg_color = "#202020" if is_dark else "#f9f9f9"
        self.card_bg = "#2b2b2b" if is_dark else "#ffffff"
        self.card_border = "#3d3d3d" if is_dark else "#e5e5e5"
        self.text_primary = "#ffffff" if is_dark else "#1a1a1a"
        self.text_secondary = "#a0a0a0" if is_dark else "#666666"
        self.changelog_bg = "#242424" if is_dark else "#f3f3f3"
        self.changelog_border = "#383838" if is_dark else "#dcdcdc"
        self.changelog_text = "#e0e0e0" if is_dark else "#222222"

        self.setWindowTitle("Обновление Universal Media Downloader")
        self.setMinimumWidth(620)
        self.setModal(True)
        self.setStyleSheet(f"""
            QDialog {{ background-color: {self.bg_color}; }}
        """)

        self._init_ui()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.setContentsMargins(24, 24, 24, 24)

        header = QLabel("Доступны обновления", self)
        header.setStyleSheet(f"color: {self.text_primary}; font-size: 20px; font-weight: 600; font-family: 'Segoe UI', sans-serif;")
        layout.addWidget(header)

        # Карточка обновления приложения
        if self.app_update:
            app_card = CardWidget(self)
            app_card.setStyleSheet(f"""
                CardWidget {{
                    background-color: {self.card_bg};
                    border: 1px solid {self.card_border};
                    border-radius: 8px;
                }}
            """)
            card_layout = QVBoxLayout(app_card)
            card_layout.setContentsMargins(16, 16, 16, 16)
            card_layout.setSpacing(10)

            title_row = QHBoxLayout()
            title_lbl = QLabel(f"UMD v{self.app_update['latest_version']}", app_card)
            title_lbl.setStyleSheet(f"color: {self.text_primary}; font-weight: 600; font-size: 16px; font-family: 'Segoe UI', sans-serif;")
            cur_lbl = QLabel(f"(Текущая: v{self.app_update['current_version']})", app_card)
            cur_lbl.setStyleSheet(f"color: {self.text_secondary}; font-size: 13px; font-family: 'Segoe UI', sans-serif;")
            title_row.addWidget(title_lbl)
            title_row.addWidget(cur_lbl)
            title_row.addStretch()
            card_layout.addLayout(title_row)

            # Описание изменений (Changelog)
            changelog_lbl = QLabel("Что нового в этом выпуске:", app_card)
            changelog_lbl.setStyleSheet(f"color: {self.text_primary}; font-size: 13px; font-weight: 500;")
            card_layout.addWidget(changelog_lbl)

            changelog_edit = QTextEdit(app_card)
            changelog_edit.setReadOnly(True)
            changelog_edit.setMaximumHeight(130)
            changelog_edit.setPlainText(self.app_update['changelog'])
            changelog_edit.setStyleSheet(f"""
                QTextEdit {{
                    background-color: {self.changelog_bg};
                    color: {self.changelog_text};
                    border: 1px solid {self.changelog_border};
                    border-radius: 6px;
                    padding: 8px;
                    font-size: 13px;
                    font-family: 'Segoe UI', sans-serif;
                }}
            """)
            card_layout.addWidget(changelog_edit)

            # Кнопка обновления приложения
            btn_row = QHBoxLayout()
            mode_text = "Обновить приложение"
            self.btn_update_app = PrimaryPushButton(mode_text, app_card)
            self.btn_update_app.setIcon(FluentIcon.DOWNLOAD)
            self.btn_update_app.clicked.connect(self._start_app_download)
            btn_row.addWidget(self.btn_update_app)
            btn_row.addStretch()
            card_layout.addLayout(btn_row)

            layout.addWidget(app_card)

        # Карточка обновления ядра yt-dlp
        if self.ytdlp_update and self.ytdlp_update.get('wheel_url'):
            ytdlp_card = CardWidget(self)
            ytdlp_card.setStyleSheet(f"""
                CardWidget {{
                    background-color: {self.card_bg};
                    border: 1px solid {self.card_border};
                    border-radius: 8px;
                }}
            """)
            y_layout = QVBoxLayout(ytdlp_card)
            y_layout.setContentsMargins(16, 16, 16, 16)
            y_layout.setSpacing(8)

            y_title_row = QHBoxLayout()
            y_title = QLabel("Движок парсера YouTube (yt-dlp)", ytdlp_card)
            y_title.setStyleSheet(f"color: {self.text_primary}; font-weight: 600; font-size: 16px; font-family: 'Segoe UI', sans-serif;")
            y_badge = QLabel(f"v{self.ytdlp_update['current_version']} → v{self.ytdlp_update['latest_version']}", ytdlp_card)
            y_badge.setStyleSheet("color: #0078d4; font-size: 13px; font-weight: 600; font-family: 'Segoe UI', sans-serif;")
            y_title_row.addWidget(y_title)
            y_title_row.addWidget(y_badge)
            y_title_row.addStretch()
            y_layout.addLayout(y_title_row)

            y_desc = QLabel(
                "Автономное обновление библиотеки парсинга без перезаписи основного приложения. "
                "Рекомендуется при сбоях или изменении алгоритмов YouTube.",
                ytdlp_card
            )
            y_desc.setStyleSheet(f"color: {self.text_secondary}; font-size: 13px; font-family: 'Segoe UI', sans-serif;")
            y_desc.setWordWrap(True)
            y_layout.addWidget(y_desc)

            self.btn_update_ytdlp = PushButton("Обновить только yt-dlp", ytdlp_card)
            self.btn_update_ytdlp.setIcon(FluentIcon.SYNC)
            self.btn_update_ytdlp.clicked.connect(self._start_ytdlp_update)
            y_layout.addWidget(self.btn_update_ytdlp, alignment=Qt.AlignmentFlag.AlignLeft)

            layout.addWidget(ytdlp_card)

        # Прогресс-бар загрузки
        self.progress_container = CardWidget(self)
        self.progress_container.setStyleSheet(f"""
            CardWidget {{
                background-color: {self.card_bg};
                border: 1px solid {self.card_border};
                border-radius: 8px;
            }}
        """)
        p_layout = QVBoxLayout(self.progress_container)
        p_layout.setContentsMargins(16, 12, 16, 12)
        self.progress_label = QLabel("Скачивание обновления...", self.progress_container)
        self.progress_label.setStyleSheet(f"color: {self.text_primary}; font-size: 13px; font-weight: 500;")
        self.progress_bar = QProgressBar(self.progress_container)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                border: 1px solid {self.card_border};
                border-radius: 4px;
                background-color: {self.card_bg};
                text-align: center;
                color: {self.text_primary};
                height: 20px;
            }}
            QProgressBar::chunk {{
                background-color: #0078d4;
                border-radius: 3px;
            }}
        """)
        p_layout.addWidget(self.progress_label)
        p_layout.addWidget(self.progress_bar)
        self.progress_container.setVisible(False)
        layout.addWidget(self.progress_container)

        # Нижняя панель действий
        bottom_row = QHBoxLayout()
        bottom_row.addStretch()

        self.btn_remind_later = PushButton("Напомнить позже", self)
        self.btn_remind_later.clicked.connect(self.reject)
        bottom_row.addWidget(self.btn_remind_later)

        layout.addLayout(bottom_row)

    def _start_app_download(self):
        """Запуск скачивания обновления программы."""
        if not self.app_update:
            return

        asset = self.app_update['installer_asset'] if self.is_installer else self.app_update['portable_asset']

        if not asset:
            QMessageBox.warning(self, "Ошибка", "В релизе на GitHub не найден подходящий исполняемый файл.")
            return

        download_url = asset['browser_download_url']
        filename = asset['name']
        expected_sha256 = asset.get('expected_sha256') or extract_asset_sha256(asset)

        self.btn_update_app.setEnabled(False)
        if hasattr(self, 'btn_update_ytdlp'):
            self.btn_update_ytdlp.setEnabled(False)
        self.progress_container.setVisible(True)

        worker = AppDownloadWorker(download_url, filename, expected_sha256=expected_sha256)
        worker.signals.progress.connect(self._on_download_progress)
        worker.signals.completed.connect(self._on_app_download_completed)
        self.thread_pool.start(worker)

    def _on_download_progress(self, downloaded: int, total: int, speed_kbps: float):
        if total > 0:
            percent = int((downloaded / total) * 100)
            self.progress_bar.setValue(percent)
            mb_down = downloaded / (1024 * 1024)
            mb_tot = total / (1024 * 1024)
            self.progress_label.setText(
                f"Загрузка: {mb_down:.1f} МБ из {mb_tot:.1f} МБ ({percent}%), {speed_kbps:.0f} КБ/с"
            )
        else:
            mb_down = downloaded / (1024 * 1024)
            self.progress_label.setText(f"Загрузка: {mb_down:.1f} МБ, {speed_kbps:.0f} КБ/с")

    def _on_app_download_completed(self, success: bool, result_path_or_msg: str):
        self.progress_container.setVisible(False)
        self.btn_update_app.setEnabled(True)
        if hasattr(self, 'btn_update_ytdlp'):
            self.btn_update_ytdlp.setEnabled(True)

        if not success:
            QMessageBox.critical(self, "Ошибка загрузки", f"Не удалось загрузить обновление:\n{result_path_or_msg}")
            return

        downloaded_file = result_path_or_msg
        if self.is_installer:
            # Запуск инсталлятора
            res = QMessageBox.question(
                self, "Готово к установке",
                "Инсталлятор успешно загружен. Закрыть программу и запустить обновление сейчас?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if res == QMessageBox.StandardButton.Yes:
                if apply_installer_update(downloaded_file):
                    self.accept()
                else:
                    QMessageBox.critical(self, "Ошибка обновления", "Не удалось запустить обновление. Приложение осталось открытым.")
        else:
            # Запуск atomic swap для portable
            res = QMessageBox.question(
                self, "Готово к обновлению",
                "Новая версия загружена. Перезапустить приложение для применения изменений?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if res == QMessageBox.StandardButton.Yes:
                if apply_portable_update(downloaded_file):
                    self.accept()
                else:
                    QMessageBox.critical(self, "Ошибка обновления", "Не удалось запустить обновление. Приложение осталось открытым.")

    def _start_ytdlp_update(self):
        """Запуск автономного обновления ядра yt-dlp."""
        if not self.ytdlp_update or not self.ytdlp_update.get('wheel_url'):
            return

        self.btn_update_ytdlp.setEnabled(False)
        self.progress_container.setVisible(True)
        self.progress_label.setText("Скачивание и распаковка пакета yt-dlp...")
        self.progress_bar.setRange(0, 0)  # Indeterminate

        worker = YtDlpUpdateWorker(
            self.ytdlp_update['wheel_url'],
            expected_sha256=self.ytdlp_update.get('wheel_sha256', ''),
        )
        worker.signals.completed.connect(self._on_ytdlp_completed)
        self.thread_pool.start(worker)

    def _on_ytdlp_completed(self, success: bool, message: str):
        self.progress_container.setVisible(False)
        self.btn_update_ytdlp.setEnabled(True)

        if success:
            QMessageBox.information(
                self, "Успех",
                f"Ядро yt-dlp успешно обновлено до версии {self.ytdlp_update['latest_version']}!\n\n"
                "Новая версия готова к использованию."
            )
            self.accept()
        else:
            QMessageBox.critical(self, "Ошибка обновления yt-dlp", f"Не удалось обновить yt-dlp:\n{message}")


# ============================================================================
# Главный контроллер UpdateChecker
# ============================================================================

class UpdateChecker(QObject):
    """
    Унифицированный менеджер автообновлений:
    - Проверка релизов программы на GitHub Releases
    - Автономное обновление ядра yt-dlp через PyPI wheel
    - Поддержка Inno Setup установщика и Portable In-place Atomic Swap
    - Проверка наличия Deno
    """
    def __init__(self, parent, translator, settings, thread_pool):
        super().__init__(parent)
        self.parent = parent
        self.translator = translator
        self.settings = settings
        self.thread_pool = thread_pool
        self._silent = False

        self._pending_app_update = None
        self._pending_ytdlp_update = None

    def check_for_updates(self, silent: bool = False):
        """Запускает фоновую проверку обновлений приложения и yt-dlp."""
        if getattr(self, '_is_checking', False):
            logger.info("Проверка обновлений уже выполняется, повторный вызов пропущен.")
            return
        self._is_checking = True
        self._silent = silent
        self._pending_app_update = None
        self._pending_ytdlp_update = None

        worker = CheckAllUpdatesWorker()
        worker.signals.app_update_available.connect(self._on_app_update_available)
        worker.signals.ytdlp_update_available.connect(self._on_ytdlp_update_available)
        worker.signals.updates_ready.connect(self._show_update_dialog_if_ready)
        worker.signals.no_updates.connect(self._on_no_updates)
        worker.signals.check_failed.connect(self._on_check_failed)
        self.thread_pool.start(worker)

    def _on_app_update_available(self, update_info: dict):
        self._pending_app_update = update_info

    def _on_ytdlp_update_available(self, update_info: dict):
        self._pending_ytdlp_update = update_info

    def _show_update_dialog_if_ready(self):
        self._is_checking = False
        # Если тихий режим и версия была пропущена пользователем
        if self._silent and self._pending_app_update:
            skipped = self.settings.value('skipped_app_version', '')
            if skipped == self._pending_app_update['latest_version']:
                logger.info(f"Пропуск уведомления о версии {skipped} (пользователь нажал 'Пропустить')")
                return

        dlg = ModernUpdateDialog(
            parent=self.parent,
            translator=self.translator,
            app_update=self._pending_app_update,
            ytdlp_update=self._pending_ytdlp_update,
            thread_pool=self.thread_pool
        )
        dlg.exec()

    def _on_no_updates(self):
        self._is_checking = False
        if not self._silent:
            QMessageBox.information(
                self.parent,
                "Обновлений нет",
                f"У вас установлена самая актуальная версия {APP_VERSION}.\n"
                "Компоненты программы и движок yt-dlp не требуют обновления."
            )

    def _on_check_failed(self, error: str):
        self._is_checking = False
        if not self._silent:
            logger.warning(f"Ошибка проверки обновлений: {error}")
            QMessageBox.warning(
                self.parent,
                "Проверка обновлений",
                f"Не удалось подключиться к серверу обновлений:\n{error}\n\n"
                "Проверьте сетевое подключение."
            )

    # ------------------------------------------------------------------------
    # Проверка Deno (сохранена совместимость с main_window.py)
    # ------------------------------------------------------------------------
    def check_deno_installed(self):
        """Проверяет, установлен ли Deno в системе."""
        try:
            deno_path = shutil.which('deno')
            if not deno_path:
                user_deno = os.path.expanduser('~/.deno/bin/deno.exe' if os.name == 'nt' else '~/.deno/bin/deno')
                if os.path.exists(user_deno):
                    deno_path = user_deno
            if deno_path:
                flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
                result = subprocess.run(
                    [deno_path, '--version'],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    creationflags=flags,
                    encoding='utf-8',
                    errors='replace'
                )
                if result.returncode == 0:
                    for line in result.stdout.split('\n'):
                        if line.startswith('deno'):
                            return line.split()[1]
            return None
        except Exception as e:
            logger.debug(f"Deno check failed: {e}")
            return None

    def show_deno_warning(self):
        """Выводит предупреждение при отсутствии Deno."""
        if os.environ.get('QT_QPA_PLATFORM') == 'offscreen':
            return False

        deno_version = self.check_deno_installed()
        if deno_version is None:
            msg = QMessageBox(self.parent)
            msg.setWindowTitle(self.translator.translate('deno_required', 'Требуется Deno'))
            msg.setText(
                self.translator.translate(
                    'deno_not_found_message',
                    'Среда выполнения Deno JavaScript не найдена в системе.\n\n'
                    'Загрузка с некоторых ресурсов YouTube может работать нестабильно.\n\n'
                    'Установить Deno: https://deno.com\n'
                    'Windows (PowerShell):\nirm https://deno.land/install.ps1 | iex'
                )
            )
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.exec()
            return False
        return True
