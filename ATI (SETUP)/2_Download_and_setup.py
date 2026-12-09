#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Установщик Android-инструментов для Windows.

Что делает:
  1. Проверяет pip и модуль requests (ставит при необходимости).
  2. Запрашивает права администратора через UAC.
  3. Устанавливает 7-Zip (если не установлен).
  4. Скачивает и распаковывает Platform Tools в C:\\platform-tools.
  5. Скачивает, распаковывает и устанавливает Google USB Driver.
  6. Добавляет в системный PATH:
       • C:\\platform-tools
       • папку python.exe  (если не попала при установке Python)
       • папку Scripts     (pip, и т.д.)

Запуск: двойной клик — скрипт сам запросит права через UAC.
В конце ждёт нажатия Enter, чтобы окно не закрывалось.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import traceback
import winreg
import zipfile
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
#  Настройки
# ─────────────────────────────────────────────────────────────────────────────

SEVEN_ZIP_URL       = "https://github.com/ip7z/7zip/releases/download/26.02/7z2602-x64.exe"
PLATFORM_TOOLS_URL  = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
USB_DRIVER_URL      = "https://dl.google.com/android/repository/usb_driver_r13-windows.zip"

SEVEN_ZIP_EXE       = Path(r"C:\Program Files\7-Zip\7z.exe")
PLATFORM_TOOLS_DIR  = Path(r"C:\platform-tools")
USB_DRIVER_DIR      = Path(r"C:\usb_driver")

TEMP_DIR = Path(os.environ.get("TEMP", r"C:\Temp")) / "android_setup"

REG_ENV = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"

# Реестровые ветки, где Python прописывает своё расположение
_PY_REG_ROOTS = [
    (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, r"SOFTWARE\Python\PythonCore"),
    (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, r"SOFTWARE\Python\PythonCore"),
    (winreg.HKEY_CURRENT_USER,  0,                      r"SOFTWARE\Python\PythonCore"),
]


# ─────────────────────────────────────────────────────────────────────────────
#  Пауза
# ─────────────────────────────────────────────────────────────────────────────

def pause() -> None:
    """Ждёт Enter, чтобы окно не закрывалось при двойном клике."""
    try:
        input("\nНажмите Enter, чтобы закрыть окно...")
    except (EOFError, KeyboardInterrupt):
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  UAC-элевация
# ─────────────────────────────────────────────────────────────────────────────

def is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def elevate_and_exit() -> None:
    """
    Перезапускает скрипт с правами администратора через UAC.
    Текущий (неэлевированный) процесс сразу завершается.
    """
    script = str(Path(sys.argv[0]).resolve())
    args   = subprocess.list2cmdline([script] + sys.argv[1:])

    ret = ctypes.windll.shell32.ShellExecuteW(
        None, "runas", sys.executable, args, None, 1
    )

    if ret <= 32:
        print(f"\n[!] Ошибка при запросе прав администратора (код {ret}).")
        print("    Правый клик на файл → «Запуск от имени администратора».")
        pause()

    sys.exit(0)


# ─────────────────────────────────────────────────────────────────────────────
#  Проверка окружения
# ─────────────────────────────────────────────────────────────────────────────

def check_python() -> bool:
    """Проверяет, что Python 3.8+."""
    if sys.version_info < (3, 8):
        print(f"[!] Нужен Python 3.8+. У тебя {sys.version.split()[0]}.")
        return False
    print(f"[Python] {sys.version.split()[0]} — OK")
    return True


def ensure_pip() -> bool:
    """Проверяет pip и при необходимости ставит через ensurepip."""
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "--version"],
            capture_output=True, text=True,
        )
        if r.returncode == 0:
            print(f"[pip] {r.stdout.strip().split()[1]} — OK")
            return True
    except Exception:
        pass

    print("[pip] не найден. Пробую поставить через ensurepip...")
    r = subprocess.run(
        [sys.executable, "-m", "ensurepip", "--upgrade"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print("[pip] не удалось установить:", r.stderr.strip())
        return False

    print("[pip] установлен.")
    return True


def ensure_requests() -> None:
    """Импортирует requests или ставит через pip."""
    try:
        import requests  # noqa: F401
        print("[requests] уже установлен.")
        return
    except ImportError:
        print("[requests] не найден. Ставлю через pip...")

    r = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--upgrade", "requests"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        print("[requests] ошибка установки:")
        print(r.stdout[-500:])
        print(r.stderr[-500:])
        sys.exit(1)

    print("[requests] установлен.")


# ─────────────────────────────────────────────────────────────────────────────
#  Скачивание и распаковка
# ─────────────────────────────────────────────────────────────────────────────

def download_file(url: str, dest: Path, description: str = "") -> bool:
    """Скачивает файл с прогрессом. Возвращает True при успехе."""
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    label = description or url
    print(f"  Скачиваю {label} ...")

    try:
        with requests.get(url, stream=True, timeout=30) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            done  = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        pct = done * 100 / total
                        print(f"\r    {pct:5.1f}%  {done}/{total} байт", end="")
        print()
        return True
    except Exception as e:
        print(f"\n  [!] Ошибка скачивания: {e}")
        return False


def extract_zip(zip_path: Path, dest_dir: Path) -> bool:
    dest_dir.mkdir(parents=True, exist_ok=True)
    print(f"  Распаковываю в {dest_dir} ...")
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            z.extractall(dest_dir)
        return True
    except Exception as e:
        print(f"  [!] Ошибка распаковки: {e}")
        return False


# ─────────────────────────────────────────────────────────────────────────────
#  7-Zip
# ─────────────────────────────────────────────────────────────────────────────

def install_7zip() -> bool:
    print("\n[7-Zip]")
    if SEVEN_ZIP_EXE.exists():
        print(f"  Уже установлен: {SEVEN_ZIP_EXE}")
        return True

    print("  Не найден. Скачиваю установщик...")
    installer = TEMP_DIR / "7z_setup.exe"
    if not download_file(SEVEN_ZIP_URL, installer, "7-Zip"):
        return False

    print("  Тихая установка (/S) ...")
    try:
        subprocess.run([str(installer), "/S"], capture_output=True)
    except Exception as e:
        print(f"  [!] Ошибка запуска установщика: {e}")
        return False
    finally:
        installer.unlink(missing_ok=True)

    if SEVEN_ZIP_EXE.exists():
        print(f"  Установлен: {SEVEN_ZIP_EXE}")
        return True

    print("  [!] Установка не подтвердилась — проверьте вручную.")
    return False


# ─────────────────────────────────────────────────────────────────────────────
#  Platform Tools
# ─────────────────────────────────────────────────────────────────────────────

def setup_platform_tools() -> bool:
    print("\n[Platform Tools]")
    if (PLATFORM_TOOLS_DIR / "adb.exe").exists():
        print(f"  Уже установлены: {PLATFORM_TOOLS_DIR}")
        return True

    zip_path = TEMP_DIR / "platform-tools.zip"
    if not download_file(PLATFORM_TOOLS_URL, zip_path, "Platform Tools"):
        return False

    tmp = TEMP_DIR / "platform-tools-extract"
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    if not extract_zip(zip_path, tmp):
        return False

    src = tmp / "platform-tools"
    if not src.exists():
        print("  [!] В архиве нет папки platform-tools.")
        return False

    if PLATFORM_TOOLS_DIR.exists():
        shutil.rmtree(PLATFORM_TOOLS_DIR, ignore_errors=True)
    shutil.move(str(src), str(PLATFORM_TOOLS_DIR))

    zip_path.unlink(missing_ok=True)
    shutil.rmtree(tmp, ignore_errors=True)

    print(f"  Установлено: {PLATFORM_TOOLS_DIR}")
    return True


# ─────────────────────────────────────────────────────────────────────────────
#  Google USB Driver
# ─────────────────────────────────────────────────────────────────────────────

def setup_usb_driver() -> bool:
    print("\n[Google USB Driver]")

    inf_files = list(USB_DRIVER_DIR.rglob("*.inf")) if USB_DRIVER_DIR.exists() else []

    if inf_files:
        inf = inf_files[0]
        r   = subprocess.run(
            ["pnputil", "/enum-drivers"],
            capture_output=True, text=True,
            encoding="cp866", errors="replace"
        )
        if inf.name.lower() in (r.stdout or "").lower():
            print(f"  Драйвер уже установлен ({inf.name}).")
            return True
        print(f"  Файлы есть в {USB_DRIVER_DIR}, но драйвер не установлен. Ставлю...")
    else:
        # Скачиваем и распаковываем
        zip_path = TEMP_DIR / "usb_driver.zip"
        if not download_file(USB_DRIVER_URL, zip_path, "Google USB Driver"):
            return False

        if USB_DRIVER_DIR.exists():
            shutil.rmtree(USB_DRIVER_DIR, ignore_errors=True)
        if not extract_zip(zip_path, USB_DRIVER_DIR):
            return False
        zip_path.unlink(missing_ok=True)

        inf_files = list(USB_DRIVER_DIR.rglob("*.inf"))
        if not inf_files:
            print("  [!] INF-файл не найден в архиве.")
            return False
        inf = inf_files[0]

    print(f"  Устанавливаю драйвер через pnputil: {inf.name}")
    r = subprocess.run(
        ["pnputil", "/add-driver", str(inf), "/install"],
        capture_output=True, text=True,
        encoding="cp866", errors="replace"
    )
    if r.returncode == 0:
        print("  Драйвер установлен.")
        return True

    print(f"  [!] pnputil вернул код: {r.returncode}")
    print(f"      stdout: {r.stdout.strip()}")
    print(f"      stderr: {r.stderr.strip()}")
    print("  Можно поставить вручную: правый клик на INF → Установить.")
    return False

# ─────────────────────────────────────────────────────────────────────────────
#  PATH — поиск Python в реестре
# ─────────────────────────────────────────────────────────────────────────────

def find_python_paths() -> list[tuple[str, str]]:
    """
    Ищет все установленные Python через реестр.
    Возвращает список (описание, папка) без дублей и несуществующих папок.
    Включает папку python.exe и папку Scripts.
    """
    seen    : set[str]              = set()
    results : list[tuple[str, str]] = []

    def add(label: str, folder: str) -> None:
        key = folder.rstrip("\\/").lower()
        if key not in seen and Path(folder).is_dir():
            seen.add(key)
            results.append((label, folder))

    for hive, wow, subkey in _PY_REG_ROOTS:
        try:
            with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | wow) as core:
                i = 0
                while True:
                    try:
                        ver = winreg.EnumKey(core, i)
                        i  += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(core, rf"{ver}\InstallPath",
                                            0, winreg.KEY_READ | wow) as ip:
                            install_dir, _ = winreg.QueryValueEx(ip, "")
                            install_dir    = install_dir.strip().rstrip("\\/")
                    except OSError:
                        continue

                    if (Path(install_dir) / "python.exe").is_file():
                        add(f"Python {ver}", install_dir)

                    scripts = Path(install_dir) / "Scripts"
                    if scripts.is_dir():
                        add(f"Python {ver} Scripts", str(scripts))
        except OSError:
            continue

    return results


# ─────────────────────────────────────────────────────────────────────────────
#  PATH — чтение / запись реестра
# ─────────────────────────────────────────────────────────────────────────────

def read_system_path() -> list[str]:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_ENV,
                            0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return [p for p in (value or "").split(";") if p.strip()]
    except OSError as exc:
        raise RuntimeError(f"Не удалось прочитать PATH из реестра: {exc}") from exc


def write_system_path(parts: list[str]) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_ENV,
                            0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ,
                              ";".join(parts))
    except OSError as exc:
        raise RuntimeError(f"Не удалось записать PATH в реестр: {exc}") from exc


def broadcast_change() -> None:
    """Уведомляет Explorer и открытые CMD/PowerShell об изменении PATH."""
    try:
        ctypes.windll.user32.SendMessageTimeoutW(
            0xFFFF, 0x001A, 0, "Environment", 0x0002, 5000, None
        )
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  PATH — основная логика добавления
# ─────────────────────────────────────────────────────────────────────────────

def setup_path() -> bool:
    """
    Добавляет в системный PATH platform-tools и папки Python (если нужно).
    Возвращает True при успехе.
    """
    print("\n[Системный PATH]")

    # Кандидаты: platform-tools + Python из реестра
    candidates: list[tuple[str, str]] = [
        ("Platform Tools (adb/fastboot)", str(PLATFORM_TOOLS_DIR))
    ]

    print("  Поиск установленных версий Python в реестре...")
    py_paths = find_python_paths()
    if py_paths:
        candidates.extend(py_paths)
        print(f"  Найдено записей Python: {len(py_paths)}")
    else:
        print("  [!] Python не найден в реестре — PATH для Python не будет добавлен.")

    # Читаем текущий PATH
    try:
        parts = read_system_path()
    except RuntimeError as exc:
        print(f"  [!] {exc}")
        return False

    norm_parts = {p.rstrip("\\/").lower() for p in parts}

    to_add  : list[tuple[str, str]] = []
    already : list[tuple[str, str]] = []

    for label, folder in candidates:
        if folder.rstrip("\\/").lower() in norm_parts:
            already.append((label, folder))
        else:
            to_add.append((label, folder))

    # Таблица
    col = 42
    print()
    print("  " + "-" * 60)
    print(f"  {'Путь':<{col}} {'Статус'}")
    print("  " + "-" * 60)
    for _, folder in already:
        short = folder if len(folder) <= col else "..." + folder[-(col - 3):]
        print(f"  {short:<{col}} уже в PATH")
    for _, folder in to_add:
        short = folder if len(folder) <= col else "..." + folder[-(col - 3):]
        print(f"  {short:<{col}} будет добавлен")
    print("  " + "-" * 60)

    if not to_add:
        print("\n  Все нужные пути уже есть в PATH — ничего не изменено.")
        return True

    for _, folder in to_add:
        parts.append(folder)

    try:
        write_system_path(parts)
    except RuntimeError as exc:
        print(f"\n  [!] {exc}")
        return False

    broadcast_change()

    print(f"\n  Добавлено записей: {len(to_add)}")
    for _, folder in to_add:
        print(f"    + {folder}")

    return True


# ─────────────────────────────────────────────────────────────────────────────
#  main
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    print("=" * 58)
    print("  Установка Android-инструментов")
    print("=" * 58)
    print()

    # ── Шаг 1: проверка окружения (до элевации, чтобы видеть вывод) ──────────
    if not check_python():
        return 1
    if not ensure_pip():
        return 1
    ensure_requests()
    print()

    # ── Шаг 2: запрос прав администратора ────────────────────────────────────
    if not is_admin():
        print("Требуются права администратора.")
        print("Сейчас появится окно UAC — нажмите «Да»...")
        print()
        elevate_and_exit()  # не возвращается

    TEMP_DIR.mkdir(parents=True, exist_ok=True)

    # ── Шаги 3–5: установка компонентов ──────────────────────────────────────
    results: dict[str, bool] = {
        "7-Zip":          install_7zip(),
        "Platform Tools": setup_platform_tools(),
        "USB Driver":     setup_usb_driver(),
        "PATH":           setup_path(),
    }

    # ── Шаг 6: итог ──────────────────────────────────────────────────────────
    print("\n" + "=" * 58)
    print("  Итог")
    print("=" * 58)
    for name, ok in results.items():
        status = "OK    " if ok else "ОШИБКА"
        print(f"  [{status}]  {name}")

    if all(results.values()):
        print()
        print("Всё готово! Откройте новое окно CMD или PowerShell и проверьте:")
        print("    adb version")
        print("    python --version")
        return 0
    else:
        print()
        print("Некоторые шаги не удались — смотрите сообщения выше.")
        return 1


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

def run() -> int:
    try:
        return main()
    except SystemExit:
        raise
    except Exception:
        print("\n[!] Непредвиденная ошибка:")
        traceback.print_exc()
        return 1
    finally:
        pause()


if __name__ == "__main__":
    try:
        sys.exit(run())
    except SystemExit as e:
        sys.exit(e.code if isinstance(e.code, int) else 0)
