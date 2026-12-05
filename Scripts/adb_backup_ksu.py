#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_backup_v2.py — резервное копирование данных Android-устройства.

Копирует: медиафайлы (фото, видео, документы), APK приложений,
          образы системных разделов (требует Root).
Платформа: Windows 10/11, Python 3.8+
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

# ── Кодировка консоли Windows ───────────────────────────────────────────────
if os.name == "nt":
    os.system("chcp 65001 > nul")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ─────────────────────────────────────────────────────────────────────────────
#  Константы и пути
# ─────────────────────────────────────────────────────────────────────────────

_DEFAULT_ADB = r"C:\platform-tools\adb.exe"
ADB = _DEFAULT_ADB

BACKUP_ROOT = Path.home() / "Desktop" / "Phone_Backup"

# Медиапапки: название и путь на устройстве
MEDIA_FOLDERS: list[dict] = [
    {"name": "Фото и видео с камеры",   "path": "/sdcard/DCIM"},
    {"name": "Картинки и скриншоты",    "path": "/sdcard/Pictures"},
    {"name": "Видео и фильмы (Movies)", "path": "/sdcard/Movies"},
    {"name": "Прочие видео (Video)",    "path": "/sdcard/Video"},
    {"name": "Загрузки (Download)",     "path": "/sdcard/Download"},
    {"name": "Документы",               "path": "/sdcard/Documents"},
    {"name": "Музыка",                  "path": "/sdcard/Music"},
    {"name": "WhatsApp",                "path": "/sdcard/WhatsApp"},
    {"name": "Telegram",                "path": "/sdcard/Telegram"},
]

SYSTEM_PARTITIONS: list[dict] = [
    {"name": "Загрузчик (boot)", "partition": "boot"},
    {"name": "Вендор/драйверы",  "partition": "vendor"},
    {"name": "Система (system)", "partition": "system"},
    {"name": "Recovery",         "partition": "recovery"},
    {"name": "vbmeta",           "partition": "vbmeta"},
    {"name": "dtbo",             "partition": "dtbo"},
]


# ─────────────────────────────────────────────────────────────────────────────
#  Стиль консоли (как в adb_info_menu.py)
# ─────────────────────────────────────────────────────────────────────────────

_W = 50
_MW = 44


def _clr() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _header(title: str) -> None:
    print()
    print("─" * _W)
    print(f"   {title}")
    print("─" * _W)


def _row(label: str, value: str) -> None:
    print(f"   {label:<26} {value}")


def _sep() -> None:
    print("─" * _W)


def _subsection(title: str) -> None:
    print()
    print(f"   [ {title} ]")
    print("   " + "─" * 44)


def _print_tag(kind: str, msg: str) -> None:
    tags = {
        "ok":   "[OK]",
        "err":  "[ERR]",
        "warn": "[!]",
        "info": "[i]",
        "run":  "[>]",
        "skip": "[-]",
    }
    tag = tags.get(kind, "   ")
    print(f"   {tag:<6} {msg}")


# ─────────────────────────────────────────────────────────────────────────────
#  ADB-утилиты
# ─────────────────────────────────────────────────────────────────────────────

def _detect_adb() -> None:
    global ADB
    if Path(_DEFAULT_ADB).is_file():
        ADB = _DEFAULT_ADB
        return
    try:
        r = subprocess.run(["adb", "version"], capture_output=True, timeout=4)
        if r.returncode == 0:
            ADB = "adb"
            return
    except (OSError, subprocess.SubprocessError):
        pass
    local = Path(sys.argv[0]).parent / "adb.exe"
    if local.is_file():
        ADB = str(local)


_detect_adb()


def _run(cmd: list[str], timeout: float = 10.0, **kw) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout, **kw
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _shell(serial: str, cmd: str, timeout: float = 10.0) -> str:
    r = _run([ADB, "-s", serial, "shell", cmd], timeout=timeout)
    return r.stdout.strip() if r else ""


def adb_available() -> bool:
    if Path(ADB).is_file():
        return True
    r = _run([ADB, "version"], timeout=4)
    return r is not None and r.returncode == 0


def list_devices() -> list[tuple[str, str]]:
    """Возвращает список (serial, state)."""
    r = _run([ADB, "devices"], timeout=6)
    if not r:
        return []
    result = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2:
            result.append((parts[0], parts[1]))
    return result


def get_device_info(serial: str) -> dict:
    brand = _shell(serial, "getprop ro.product.brand")
    model = _shell(serial, "getprop ro.product.model")
    android = _shell(serial, "getprop ro.build.version.release")
    sdk = _shell(serial, "getprop ro.build.version.sdk")
    serial_no = _shell(serial, "getprop ro.boot.serialno")
    return {
        "brand": brand or "Unknown",
        "model": model or "Phone",
        "android": android or "?",
        "sdk": sdk or "?",
        "serial": serial_no or serial,
    }


def folder_name_safe(brand: str, model: str) -> str:
    raw = f"{brand}_{model}"
    return re.sub(r'[\\/:*?"<>|]', "_", raw).replace(" ", "_")


def check_root(serial: str) -> bool:
    r = _run([ADB, "-s", serial, "shell", "su", "-c", "id"], timeout=5)
    return r is not None and "uid=0" in r.stdout


def path_exists_on_device(serial: str, path: str) -> bool:
    out = _shell(serial, f"[ -e '{path}' ] && echo yes || echo no")
    return out.strip() == "yes"


def fmt_size(b: int) -> str:
    if b >= 1 << 30:
        return f"{b / (1 << 30):.1f} ГБ"
    if b >= 1 << 20:
        return f"{b / (1 << 20):.1f} МБ"
    if b >= 1 << 10:
        return f"{b / (1 << 10):.1f} КБ"
    return f"{b} Б"


def get_installed_apps(serial: str) -> list[str]:
    raw = _shell(serial, "pm list packages -3", timeout=20)
    apps = []
    for line in raw.splitlines():
        if line.startswith("package:"):
            apps.append(line[8:].strip())
    return sorted(apps)


def get_apk_path(serial: str, package: str) -> str:
    raw = _shell(serial, f"pm path {package}", timeout=8)
    m = re.search(r"package:(.+)", raw)
    return m.group(1).strip() if m else ""


def find_partition_block(serial: str, name: str) -> str:
    """Ищет блочный путь раздела, возвращает '' если не найден."""
    candidates = [
        f"/dev/block/by-name/{name}",
        f"/dev/block/bootdevice/by-name/{name}",
        f"/dev/block/platform/*/by-name/{name}",
    ]
    for path in candidates:
        out = _shell(serial, f"su -c 'ls {path} 2>/dev/null'", timeout=6)
        if out and "No such file" not in out and "not found" not in out.lower():
            return out.splitlines()[0].strip()
    return ""


# ─────────────────────────────────────────────────────────────────────────────
#  Спиннер (ASCII — нормально отображается в CMD Windows 10)
# ─────────────────────────────────────────────────────────────────────────────

class Spinner:
    _FRAMES = ["|", "/", "-", "\\"]

    def __init__(self, msg: str) -> None:
        self._msg = msg
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        i = 0
        while not self._stop.is_set():
            frame = self._FRAMES[i % len(self._FRAMES)]
            print(f"\r   {frame}  {self._msg}", end="", flush=True)
            time.sleep(0.12)
            i += 1

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stop.set()
        self._thread.join()
        print("\r" + " " * (len(self._msg) + 10) + "\r", end="")


# ─────────────────────────────────────────────────────────────────────────────
#  Интерактивное меню выбора
# ─────────────────────────────────────────────────────────────────────────────

def selection_menu(items: list, title: str, name_fn=None) -> list:
    """
    Универсальное меню множественного выбора.
    name_fn(item) -> str  — отображаемое имя
    Возвращает список выбранных элементов.
    """
    if name_fn is None:
        name_fn = lambda x: x if isinstance(x, str) else x.get("name", str(x))

    selected = [False] * len(items)
    PAGE = 18
    page = 0

    while True:
        _clr()
        print("─" * _MW)
        print(f"   {title}")
        print("─" * _MW)
        print("   Управление:")
        print("   [1-N]  переключить пункт")
        print("   [A]    выбрать всё")
        print("   [N]    снять всё")
        print("   [Enter / 0]  подтвердить и продолжить")
        print("─" * _MW)

        start = page * PAGE
        end = min(start + PAGE, len(items))
        total_pages = max(1, (len(items) + PAGE - 1) // PAGE)

        for idx in range(start, end):
            item = items[idx]
            name = name_fn(item)
            chk = "[+]" if selected[idx] else "[ ]"
            print(f"   {idx + 1:>3}. {chk}  {name}")

        print("─" * _MW)
        chosen_count = sum(selected)
        pager = f"   Страница {page + 1}/{total_pages}" if total_pages > 1 else ""
        print(f"   Выбрано: {chosen_count} из {len(items)}{pager}")
        if total_pages > 1:
            print("   [<] предыдущая страница    [>] следующая страница")
        print("─" * _MW)

        try:
            raw = input("   Команда: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return []

        if raw in ("", "0"):
            break
        elif raw in ("a", "ф"):
            selected = [True] * len(items)
        elif raw in ("n", "т"):
            selected = [False] * len(items)
        elif raw in ("<", "prev") and page > 0:
            page -= 1
        elif raw in (">", "next") and page < total_pages - 1:
            page += 1
        else:
            parsed = _parse_range(raw, len(items))
            if parsed:
                for i in parsed:
                    selected[i] = not selected[i]

    return [items[i] for i, v in enumerate(selected) if v]


def _parse_range(raw: str, max_n: int) -> list[int]:
    """Парсит '1', '1,3', '2-5', '1,3-6,8' → список 0-based индексов."""
    indices = []
    for part in raw.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            indices.extend(range(max(1, a) - 1, min(b, max_n)))
        elif part.isdigit():
            n = int(part) - 1
            if 0 <= n < max_n:
                indices.append(n)
    return indices


# ─────────────────────────────────────────────────────────────────────────────
#  Экраны / шаги
# ─────────────────────────────────────────────────────────────────────────────

def screen_warning() -> None:
    _clr()
    _header("Важно перед запуском")
    _subsection("Обычные файлы (фото, видео, документы)")
    print("   Включите отладку по USB в настройках телефона")
    print("   Разрешите доступ к файлам на экране телефона")
    _subsection("Образы системных разделов (boot/system/vendor)")
    print("   Требуются Root-права (Magisk / SuperSU)")
    print("   Либо загрузка в TWRP Recovery")
    print("   Без Root раздел пропускается автоматически")
    _subsection("Копирование")
    print("   Видео копируются полностью через adb pull.")
    print("   Папки .thumbnails (превью) автоматически исключаются.")
    _sep()
    try:
        input("\n   Нажмите Enter для продолжения...")
    except (EOFError, KeyboardInterrupt):
        pass


def screen_device_wait() -> Optional[str]:
    """Ожидает устройство, возвращает serial или None."""
    _clr()
    print("─" * _MW)
    print("   Подключение устройства")
    print("─" * _MW)

    while True:
        devs = [(s, st) for s, st in list_devices() if st == "device"]

        if len(devs) == 1:
            print(f"   Устройство найдено: {devs[0][0]}")
            print("─" * _MW)
            return devs[0][0]

        if len(devs) > 1:
            print(f"   Найдено {len(devs)} устройств. Выберите:")
            print("─" * _MW)
            for i, (s, _) in enumerate(devs, 1):
                info = get_device_info(s)
                print(f"   {i}  —  {info['brand']} {info['model']}  [{s}]")
            print("─" * _MW)
            try:
                raw = input("   Номер устройства: ").strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if raw.isdigit() and 1 <= int(raw) <= len(devs):
                return devs[int(raw) - 1][0]
            continue

        print("   Ожидание устройства...  (Ctrl+C для выхода)")
        try:
            time.sleep(1.5)
        except KeyboardInterrupt:
            return None
        _clr()
        print("─" * _MW)
        print("   Подключение устройства")
        print("─" * _MW)


def screen_summary(serial: str, info: dict, has_root: bool) -> None:
    _clr()
    _header("Информация об устройстве")
    _row("Модель:", f"{info['brand']} {info['model']}")
    _row("Android:", f"{info['android']}  (SDK {info['sdk']})")
    _row("Serial:", info["serial"])
    _row("ADB serial:", serial)
    _row("Root:", "доступен" if has_root else "недоступен")
    _sep()
    print()


def screen_final(results: list[tuple[str, str]]) -> None:
    """results: список (название, статус)."""
    _clr()
    _header("Резервное копирование завершено")
    for name, status in results:
        _row(name + ":", status)
    _sep()


# ─────────────────────────────────────────────────────────────────────────────
#  Копирование файлов
# ─────────────────────────────────────────────────────────────────────────────

def pull_folder(serial: str, remote: str, local_dir: Path) -> tuple[int, int]:
    """
    Копирует папку с устройства.
    Возвращает (скопировано файлов, ошибок).
    Исключает .thumbnails и .Trash.
    """
    local_dir.mkdir(parents=True, exist_ok=True)

    list_cmd = (
        f"find '{remote}' -type f "
        r"! -path '*/.thumbnails/*' "
        r"! -path '*/thumbnails/*' "
        r"! -path '*/.Trash/*' "
        r"! -name '.nomedia' "
        r"2>/dev/null"
    )
    raw = _shell(serial, list_cmd, timeout=60)
    if not raw:
        return 0, 0

    files = [f.strip() for f in raw.splitlines() if f.strip()]
    if not files:
        return 0, 0

    ok_count = 0
    err_count = 0
    total = len(files)

    for i, remote_file in enumerate(files, 1):
        rel = remote_file[len(remote):].lstrip("/")
        local_file = local_dir / rel
        local_file.parent.mkdir(parents=True, exist_ok=True)

        pct = i / total * 100
        bar = _progress_bar(i, total, width=20)
        name = Path(remote_file).name
        if len(name) > 30:
            name = name[:27] + "..."
        print(
            f"\r   {bar} {pct:5.1f}%  [{i}/{total}]  {name:<33}",
            end="",
            flush=True,
        )

        r = _run(
            [ADB, "-s", serial, "pull", "-a", remote_file, str(local_file)],
            timeout=120,
        )
        if r and r.returncode == 0:
            ok_count += 1
        else:
            err_count += 1

    print()
    return ok_count, err_count


def _progress_bar(cur: int, total: int, width: int = 20) -> str:
    if total <= 0:
        return "[" + "?" * width + "]"
    ratio = cur / total
    filled = round(ratio * width)
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}]"


# ─────────────────────────────────────────────────────────────────────────────
#  Копирование APK
# ─────────────────────────────────────────────────────────────────────────────

def backup_apks(serial: str, packages: list[str], dest: Path) -> tuple[int, int]:
    """Скачивает APK выбранных приложений. Возвращает (ok, err)."""
    dest.mkdir(parents=True, exist_ok=True)
    ok = err = 0
    total = len(packages)

    for i, pkg in enumerate(packages, 1):
        pct = i / total * 100
        bar = _progress_bar(i, total, width=20)
        short_pkg = pkg if len(pkg) <= 35 else "..." + pkg[-32:]
        print(f"\r   {bar} {pct:5.1f}%  {short_pkg:<38}", end="", flush=True)

        apk_path = get_apk_path(serial, pkg)
        if not apk_path:
            err += 1
            continue

        local_apk = dest / f"{pkg}.apk"
        r = _run(
            [ADB, "-s", serial, "pull", apk_path, str(local_apk)],
            timeout=60,
        )
        if r and r.returncode == 0:
            ok += 1
        else:
            err += 1

    print()
    return ok, err


# ─────────────────────────────────────────────────────────────────────────────
#  Дамп системных разделов
# ─────────────────────────────────────────────────────────────────────────────

def dump_partition(serial: str, partition: str, dest: Path) -> bool:
    """
    Снимает образ раздела через dd и тянет на ПК.
    Возвращает True при успехе.
    """
    block = find_partition_block(serial, partition)
    if not block:
        _print_tag("err", f"Раздел '{partition}' не найден в /dev/block/")
        return False

    remote_tmp = f"/sdcard/{partition}.img"
    local_img = dest / f"{partition}.img"
    dest.mkdir(parents=True, exist_ok=True)

    _print_tag("run", f"dd {block} -> {remote_tmp} ...")
    r = _run(
        [ADB, "-s", serial, "shell",
         f"su -c 'dd if={block} of={remote_tmp} bs=4096 2>/dev/null && echo OK'"],
        timeout=300,
    )
    if not r or "OK" not in r.stdout:
        err_txt = (r.stderr if r else "").strip()[:80]
        _print_tag("err", f"dd завершился с ошибкой: {err_txt}")
        return False

    _print_tag("run", f"Загрузка {partition}.img на ПК...")
    r2 = _run(
        [ADB, "-s", serial, "pull", remote_tmp, str(local_img)],
        timeout=600,
    )

    _shell(serial, f"rm -f '{remote_tmp}'")

    if r2 and r2.returncode == 0:
        size = local_img.stat().st_size if local_img.exists() else 0
        _print_tag("ok", f"{partition}.img  ({fmt_size(size)})")
        return True

    _print_tag("err", f"Не удалось скачать {partition}.img")
    return False


# ─────────────────────────────────────────────────────────────────────────────
#  Главный поток
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    # ── 0. Предупреждение ───────────────────────────────────────────────────
    screen_warning()

    # ── 1. Проверка ADB ─────────────────────────────────────────────────────
    _clr()
    _header("Проверка ADB")

    if not adb_available():
        print("   ADB не найден.")
        print("   Положите adb.exe рядом со скриптом")
        print(f"   или установите Platform Tools: {_DEFAULT_ADB}")
        _sep()
        try:
            input("\n   Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
        return 1

    _row("ADB:", ADB)
    _sep()
    time.sleep(0.6)

    # ── 2. Ожидание устройства ──────────────────────────────────────────────
    serial = screen_device_wait()
    if serial is None:
        print("\n   Выход.")
        return 0

    # ── 3. Информация об устройстве ─────────────────────────────────────────
    with Spinner("Получение информации об устройстве..."):
        info = get_device_info(serial)
        has_root = check_root(serial)

    screen_summary(serial, info, has_root)

    safe_name = folder_name_safe(info["brand"], info["model"])
    ts = datetime.now().strftime("%d-%m-%Y_%H-%M")
    backup_dir = BACKUP_ROOT / f"[{safe_name}]_[{ts}]"

    _print_tag("info", "Бэкап будет сохранён в:")
    print(f"          {backup_dir}")
    print()
    try:
        input("   Нажмите Enter для выбора данных...")
    except (EOFError, KeyboardInterrupt):
        print("\n   Выход.")
        return 0

    # ── 4. Выбор медиапапок ─────────────────────────────────────────────────
    _clr()
    _header("Проверка папок на устройстве")
    print("   Проверка наличия папок...")
    _sep()

    existing_folders = []
    for folder in MEDIA_FOLDERS:
        if path_exists_on_device(serial, folder["path"]):
            existing_folders.append(folder)

    chosen_folders = []
    if existing_folders:
        chosen_folders = selection_menu(
            existing_folders,
            "Выбор медиапапок",
            name_fn=lambda f: f["name"],
        )
    else:
        _print_tag("warn", "Медиапапки на устройстве не найдены.")
        time.sleep(1.5)

    # ── 5. Выбор приложений ─────────────────────────────────────────────────
    chosen_apps: list[str] = []

    _clr()
    _header("Резервная копия APK")
    print("   Копировать APK сторонних приложений?")
    print()
    print("   [Y]  Да — выбрать приложения")
    print("   [N]  Нет — пропустить")
    _sep()

    try:
        apk_ans = input("\n   Ответ [Y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        apk_ans = "n"

    if apk_ans in ("y", "н", "д", "yes"):
        with Spinner("Загрузка списка приложений..."):
            all_apps = get_installed_apps(serial)
        if all_apps:
            chosen_apps = selection_menu(
                all_apps,
                "Выбор приложений (APK)",
                name_fn=lambda x: x,
            )
        else:
            _print_tag("warn", "Сторонние приложения не найдены.")
            time.sleep(1.5)

    # ── 6. Системные разделы ────────────────────────────────────────────────
    chosen_partitions: list[dict] = []

    if has_root:
        chosen_partitions = selection_menu(
            SYSTEM_PARTITIONS,
            "Разделы системы (.img)",
            name_fn=lambda p: p["name"],
        )
    else:
        _clr()
        _header("Системные разделы")
        print("   Root не обнаружен — этот шаг пропускается.")
        print("   Образы boot.img, system.img и др. требуют")
        print("   Root-прав или TWRP Recovery.")
        _sep()
        time.sleep(2)

    # ── 7. Подтверждение ────────────────────────────────────────────────────
    _clr()
    _header("План резервного копирования")
    _row("Устройство:", f"{info['brand']} {info['model']}")
    _row("Папка:", str(backup_dir))
    _sep()

    if chosen_folders:
        _subsection("Медиапапки")
        for f in chosen_folders:
            print(f"   - {f['name']}")
    else:
        print("   Медиапапки: пропускается")

    if chosen_apps:
        _subsection("APK приложений")
        print(f"   {len(chosen_apps)} шт.")
    else:
        print("   APK: пропускается")

    if chosen_partitions:
        _subsection("Системные разделы")
        for p in chosen_partitions:
            print(f"   - {p['name']}")
    else:
        print("   Системные разделы: пропускается")

    _sep()
    print()

    try:
        go = input("   Начать копирование? [Enter = Да, N = Отмена]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        go = "n"

    if go in ("n", "т"):
        print("\n   Отменено.")
        return 0

    # ── 8. Выполнение ───────────────────────────────────────────────────────
    backup_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[str, str]] = []

    print()

    # 8a. Медиафайлы
    if chosen_folders:
        _header("Копирование медиафайлов")
        files_dir = backup_dir / "Files"

        for folder in chosen_folders:
            print()
            _print_tag("run", folder["name"])

            remote = folder["path"]
            local = files_dir / Path(remote).name

            ok, err = pull_folder(serial, remote, local)

            if ok > 0:
                extra = f", ошибок: {err}" if err else ""
                status = f"OK, {ok} файл(ов){extra}"
                results.append((folder["name"], f"OK {ok} файл(ов)"))
                _print_tag("ok", f"{folder['name']}  {status}")
            elif err > 0:
                results.append((folder["name"], "ошибки"))
                _print_tag("err", f"{folder['name']}  ошибки ({err})")
            else:
                results.append((folder["name"], "пусто"))
                _print_tag("warn", f"{folder['name']}  пусто или недоступно")

        print()
    else:
        results.append(("Медиафайлы", "пропущено"))

    # 8b. APK
    if chosen_apps:
        _header("Копирование APK")
        apk_dir = backup_dir / "APK"
        print()
        ok, err = backup_apks(serial, chosen_apps, apk_dir)
        extra = f", ошибок: {err}" if err else ""
        status = f"OK {ok}/{len(chosen_apps)}{extra}"
        _print_tag("ok" if ok > 0 else "err", f"APK скопировано: {ok}/{len(chosen_apps)}")
        results.append(("APK приложений", status))
        print()
    else:
        results.append(("APK приложений", "пропущено"))

    # 8c. Системные разделы
    if chosen_partitions and has_root:
        _header("Дамп системных разделов")
        img_dir = backup_dir / "System_Images"
        print()
        part_ok = 0
        for part in chosen_partitions:
            if dump_partition(serial, part["partition"], img_dir):
                part_ok += 1
        status = f"OK {part_ok}/{len(chosen_partitions)}"
        results.append(("Системные разделы", status))
        print()
    else:
        results.append(("Системные разделы", "пропущено"))

    # ── 9. Финальный отчёт ──────────────────────────────────────────────────
    screen_final(results)

    _print_tag("info", f"Файлы сохранены в: {backup_dir}")
    print()
    return 0


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        print("\n\n   Прервано пользователем.")
        code = 0
    except Exception as exc:
        print(f"\n   Критическая ошибка: {exc}")
        import traceback
        traceback.print_exc()
        code = 1
    finally:
        print()
        try:
            input("   Нажмите Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
        sys.exit(code)
