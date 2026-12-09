#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_app_manager.py — Установка APK и удаление приложений (Деблоатер).

Платформа: Windows 10/11, Python 3.8+
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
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

_W = 50
_MW = 44


# ─────────────────────────────────────────────────────────────────────────────
#  Интерфейсные утилиты (Твой фирменный стиль)
# ─────────────────────────────────────────────────────────────────────────────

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


def _run(cmd: list[str], timeout: float = 15.0, **kw) -> Optional[subprocess.CompletedProcess]:
    try:
        return subprocess.run(
            cmd, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout, **kw
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _shell(serial: str, cmd: str, timeout: float = 15.0) -> str:
    r = _run([ADB, "-s", serial, "shell", cmd], timeout=timeout)
    return r.stdout.strip() if r else ""


def list_devices() -> list[tuple[str, str]]:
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


def get_device_model(serial: str) -> str:
    brand = _shell(serial, "getprop ro.product.brand")
    model = _shell(serial, "getprop ro.product.model")
    if brand and model:
        return f"{brand} {model}"
    return _shell(serial, "getprop ro.product.model") or "Неизвестное устройство"


def screen_device_wait() -> Optional[str]:
    _clr()
    print("─" * _MW)
    print("   Подключение устройства")
    print("─" * _MW)

    while True:
        devs = [(s, st) for s, st in list_devices() if st == "device"]

        if len(devs) == 1:
            return devs[0][0]

        if len(devs) > 1:
            print(f"   Найдено {len(devs)} устройств. Выберите:")
            print("─" * _MW)
            for i, (s, _) in enumerate(devs, 1):
                model = get_device_model(s)
                print(f"   {i}  —  {model}  [{s}]")
            print("─" * _MW)
            try:
                raw = input("   Номер устройства: ").strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if raw.isdigit() and 1 <= int(raw) <= len(devs):
                return devs[int(raw) - 1][0]
            continue

        print("   Ожидание устройства...  (Ctrl+C — прервать поиск)")
        try:
            time.sleep(1.5)
        except KeyboardInterrupt:
            return None
        _clr()
        print("─" * _MW)
        print("   Подключение устройства")
        print("─" * _MW)


# ─────────────────────────────────────────────────────────────────────────────
#  Меню множественного выбора (Универсальное)
# ─────────────────────────────────────────────────────────────────────────────

def selection_menu(items: list, title: str, name_fn=None) -> list:
    if name_fn is None:
        name_fn = lambda x: str(x)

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
        print("   [A]    выбрать всё          [N]    снять всё")
        print("   [Enter / 0]  подтвердить выбор")
        print("─" * _MW)

        start = page * PAGE
        end = min(start + PAGE, len(items))
        total_pages = max(1, (len(items) + PAGE - 1) // PAGE)

        for idx in range(start, end):
            item = items[idx]
            chk = "[+]" if selected[idx] else "[ ]"
            print(f"   {idx + 1:>3}. {chk}  {name_fn(item)}")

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
#  Логика: Установка APK
# ─────────────────────────────────────────────────────────────────────────────

def screen_install_apk(serial: str) -> None:
    _clr()
    _header("Пакетная установка APK")
    print("   Вы можете:")
    print("   1. Перетащить один или несколько файлов .apk в это окно.")
    print("   2. Ввести путь к папке, где лежат ваши .apk.")
    print("   3. Ввести '0' для возврата в меню.")
    _sep()
    
    try:
        raw_input = input("\n   Перетащите файлы или укажите путь: ").strip()
    except (EOFError, KeyboardInterrupt):
        return

    if raw_input in ("", "0"):
        return

    # Разбираем кавычки Windows при перетаскивании файлов/папок
    paths = [p.strip('" ') for p in re.findall(r'"[^"]+"|[^\s"]+', raw_input) if p.strip('" ')]
    
    found_apks: list[Path] = []
    
    for p in paths:
        path_obj = Path(p)
        if path_obj.is_file() and path_obj.suffix.lower() == ".apk":
            found_apks.append(path_obj)
        elif path_obj.is_dir():
            # Если это папка, собираем все .apk внутри неё
            found_apks.extend(list(path_obj.glob("*.apk")))

    if not found_apks:
        _print_tag("err", "Файлы .apk не обнаружены. Попробуйте еще раз.")
        time.sleep(2)
        return

    # Новая логика: фильтруем список через интерактивное меню выбора
    chosen_apks = selection_menu(
        found_apks, 
        "Выбор APK для установки", 
        name_fn=lambda p: p.name
    )

    if not chosen_apks:
        _print_tag("info", "Установка отменена. Ни один файл не выбран.")
        time.sleep(1.5)
        return

    _clr()
    _header("План установки")
    print(f"   Выбрано для установки: {len(chosen_apks)} шт.")
    _sep()

    try:
        confirm = input("\n   Начать установку? [Enter = Да, N = Отмена]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return

    if confirm in ("n", "т"):
        return

    _clr()
    _header("Процесс установки")
    
    for i, apk in enumerate(chosen_apks, 1):
        print(f"\n   [{i}/{len(chosen_apks)}] Установка: {apk.name}")
        with Spinner("Выполняется adb install..."):
            r = _run([ADB, "-s", serial, "install", "-r", str(apk)], timeout=90)
            
        if r and "Success" in r.stdout:
            _print_tag("ok", "Успешно установлено!")
        else:
            err_msg = r.stderr.strip() or r.stdout.strip() if r else "Таймаут или ошибка процесса"
            _print_tag("err", f"Ошибка установки. Причина:\n          {err_msg}")
            
    _sep()
    try:
        input("\n   Нажмите Enter для возврата в меню...")
    except (EOFError, KeyboardInterrupt):
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  Логика: Удаление / Деблоатер
# ─────────────────────────────────────────────────────────────────────────────

def screen_uninstall_packages(serial: str) -> None:
    _clr()
    _header("Менеджер удаления приложений")
    print("   1  —  Сторонние приложения (установленные вами)")
    print("   2  —  Системные приложения (заводской софт / Бэкап / Мусор)")
    print("   0  —  Назад")
    _sep()
    
    try:
        choice = input("\n   Выбор режима: ").strip()
    except (EOFError, KeyboardInterrupt):
        return

    if choice == "1":
        cmd_flag = "-3"
        mode_title = "Сторонние приложения"
    elif choice == "2":
        cmd_flag = "-s"
        mode_title = "Системные приложения"
    else:
        return

    with Spinner("Получение списка пакетов с телефона..."):
        raw_packages = _shell(serial, f"pm list packages {cmd_flag}")
        
    if not raw_packages:
        _print_tag("warn", "Приложения не найдены.")
        time.sleep(1.5)
        return

    all_pkgs = []
    for line in raw_packages.splitlines():
        if line.startswith("package:"):
            all_pkgs.append(line[8:].strip())
    all_pkgs.sort()

    chosen_pkgs = selection_menu(all_pkgs, f"Удаление: {mode_title}")

    if not chosen_pkgs:
        _print_tag("info", "Ничего не выбрано.")
        time.sleep(1.5)
        return

    _clr()
    _header("План удаления приложений")
    print(f"   Выбрано пакетов для удаления: {len(chosen_pkgs)} шт.")
    _sep()
    if choice == "2":
        _print_tag("warn", "ВНИМАНИЕ: Удаление важных системных процессов")
        print("          может привести к сбоям или перезагрузке!")
        _sep()

    try:
        confirm = input("\n   Вы уверены, что хотите удалить эти приложения? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return

    if confirm not in ("y", "д", "yes"):
        _print_tag("info", "Отменено пользователем.")
        time.sleep(1.5)
        return

    _clr()
    _header("Процесс удаления")

    for i, pkg in enumerate(chosen_pkgs, 1):
        print(f"\n   [{i}/{len(chosen_pkgs)}] Удаление: {pkg}")
        
        with Spinner("Выполняется pm uninstall..."):
            if choice == "1":
                r = _run([ADB, "-s", serial, "uninstall", pkg])
            else:
                r = _run([ADB, "-s", serial, "shell", f"pm uninstall -k --user 0 {pkg}"])

        if r and "Success" in r.stdout:
            _print_tag("ok", "Удалено успешно.")
        else:
            err_msg = r.stderr.strip() or r.stdout.strip() if r else "Ошибка выполнения"
            _print_tag("err", f"Не удалось удалить: {err_msg}")

    _sep()
    try:
        input("\n   Нажмите Enter для возврата в меню...")
    except (EOFError, KeyboardInterrupt):
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  Главное меню
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    _clr()
    _header("ADB App Manager v1.1")
    
    serial = screen_device_wait()
    if not serial:
        print("\n   Выход.")
        return 0

    while True:
        _clr()
        model = get_device_model(serial)
        
        print("─" * _MW)
        print("   ADB App Manager — Управление приложениями")
        print("─" * _MW)
        print(f"   Устройство : {model}")
        print(f"   ADB Serial : {serial}")
        print("─" * _MW)
        print("   1  —  Пакетная установка APK (Выбор из папки)")
        print("   2  —  Удаление приложений / Деблоатер")
        print("   0  —  Выход")
        print("─" * _MW)

        try:
            choice = input("   Выбор: ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if choice == "0":
            break
        elif choice == "1":
            screen_install_apk(serial)
        elif choice == "2":
            screen_uninstall_packages(serial)

    print("\n   Работа завершена.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n   Прервано пользователем.")
        sys.exit(0)

