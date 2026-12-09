#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_tweak_master.py — Настройка скрытых параметров Android без Root.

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
#  Интерфейсные утилиты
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
#  Логика: Меню твиков
# ─────────────────────────────────────────────────────────────────────────────

def tweak_animations(serial: str) -> None:
    _clr()
    _header("Скорость анимации интерфейса")
    
    # Читаем текущие значения шкал анимации
    with Spinner("Чтение настроек..."):
        win = _shell(serial, "settings get global window_animation_scale")
        trans = _shell(serial, "settings get global transition_animation_scale")
        anim = _shell(serial, "settings get global animator_duration_scale")

    _row("Анимация окон:", win or "1.0 (По умолчанию)")
    _row("Анимация переходов:", trans or "1.0 (По умолчанию)")
    _row("Длительность эффектов:", anim or "1.0 (По умолчанию)")
    _sep()
    print("   1  —  Ускорить в 2 раза (Рекомендуется: 0.5)")
    print("   2  —  Мгновенный интерфейс (Анимация выкл: 0)")
    print("   3  —  Вернуть заводские настройки (1.0)")
    print("   0  —  Назад")
    _sep()

    choice = input("\n   Выбор: ").strip()
    if choice == "1":
        val = "0.5"
    elif choice == "2":
        val = "0"
    elif choice == "3":
        val = "1.0"
    else:
        return

    with Spinner("Применение твика..."):
        _shell(serial, f"settings put global window_animation_scale {val}")
        _shell(serial, f"settings put global transition_animation_scale {val}")
        _shell(serial, f"settings put global animator_duration_scale {val}")
    _print_tag("ok", f"Скорость анимаций изменена на {val}!")
    time.sleep(1.5)


def tweak_clock_seconds(serial: str) -> None:
    _clr()
    _header("Секунды в часах статус-бара")
    
    with Spinner("Чтение настроек..."):
        current = _shell(serial, "settings get secure clock_seconds")

    status = "Включены" if current == "1" else "Выключены (По умолчанию)"
    _row("Текущий статус:", status)
    _sep()
    print("   1  —  Включить отображение секунд")
    print("   2  —  Выключить отображение секунд")
    print("   0  —  Назад")
    _sep()

    choice = input("\n   Выбор: ").strip()
    if choice == "1":
        val = "1"
    elif choice == "2":
        val = "0"
    else:
        return

    with Spinner("Применение..."):
        _shell(serial, f"settings put secure clock_seconds {val}")
    _print_tag("ok", "Настройка успешно обновлена!")
    time.sleep(1.5)


def tweak_force_fps(serial: str) -> None:
    _clr()
    _header("Принудительная герцовка экрана (FPS)")
    print("   Помогает убрать просадки FPS и активировать максимальную")
    print("   частоту экрана (90/120/144 Гц) во всех приложениях.")
    print("   Внимание: Работает на Xiaomi, OnePlus, Realme, Pixel.")
    print("   Возможно работает и на других устройствах, проверяйте.")
    _sep()
    print("   1  —  Активировать максимальную плавность (Force Max)")
    print("   2  —  Вернуть автоматический режим системы")
    print("   0  —  Назад")
    _sep()

    choice = input("\n   Выбор: ").strip()
    if choice == "1":
        with Spinner("Применение пиковых настроек..."):
            # Универсальные ключи для разных OEM-прошивок
            _shell(serial, "settings put system peak_refresh_rate 120.0")
            _shell(serial, "settings put system min_refresh_rate 120.0")
            _shell(serial, "settings put secure refresh_rate_mode 2")
        _print_tag("ok", "Запрос на высокую плавность отправлен!")
    elif choice == "2":
        with Spinner("Сброс частоты..."):
            _shell(serial, "settings delete system peak_refresh_rate")
            _shell(serial, "settings delete system min_refresh_rate")
            _shell(serial, "settings put secure refresh_rate_mode 0")
        _print_tag("ok", "Режим частоты экрана сброшен на авто.")
    else:
        return
    time.sleep(1.5)


def tweak_status_bar_icons(serial: str) -> None:
    _clr()
    _header("Скрытие значков в статус-баре")
    print("   Позволяет убрать надоедливые или ненужные иконки.")
    print("   Введите через запятую имена значков, которые хотите СКРЫТЬ,")
    print("   например: volte,nfc,bluetooth,alarm_clock")
    print("   Или введите 'clear' для возврата всех значков.")
    print("   '0' — Назад")
    _sep()
    
    with Spinner("Чтение текущих скрытых значков..."):
        current = _shell(serial, "settings get secure icon_blacklist")
    
    _row("Сейчас скрыты:", current or "(нет значков, всё видно)")
    _sep()

    raw_input = input("\n   Список значков или команда: ").strip().lower()
    if raw_input in ("", "0"):
        return
        
    if raw_input == "clear":
        with Spinner("Сброс..."):
            _shell(serial, "settings delete secure icon_blacklist")
        _print_tag("ok", "Все значки статус-бара снова видны!")
    else:
        # Убираем пробелы, если пользователь их случайно вставил
        val = raw_input.replace(" ", "")
        with Spinner("Скрытие значков..."):
            _shell(serial, f"settings put secure icon_blacklist {val}")
        _print_tag("ok", "Настройки статус-бара изменены!")
    time.sleep(2)


# ─────────────────────────────────────────────────────────────────────────────
#  Главная точка входа
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    _clr()
    _header("ADB Tweak Master v1.0")
    
    # Ожидание устройства
    serial = screen_device_wait()
    if not serial:
        print("\n   Выход.")
        return 0

    while True:
        _clr()
        model = get_device_model(serial)
        
        print("─" * _MW)
        print("   ADB Tweak Master — Твики без Root прав")
        print("─" * _MW)
        print(f"   Устройство : {model}")
        print(f"   ADB Serial : {serial}")
        print("─" * _MW)
        print("   1  —  Скорость анимации интерфейса (Ускорение)")
        print("   2  —  Секунды в часах статус-бара")
        print("   3  —  Принудительная герцовка экрана (Max FPS)")
        print("   4  —  Скрытие значков в статус-баре (icon_blacklist)")
        print("   0  —  Выход")
        print("─" * _MW)

        try:
            choice = input("   Выбор: ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if choice == "0":
            break
        elif choice == "1":
            tweak_animations(serial)
        elif choice == "2":
            tweak_clock_seconds(serial)
        elif choice == "3":
            tweak_force_fps(serial)
        elif choice == "4":
            tweak_status_bar_icons(serial)

    print("\n   Работа завершена.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n\n   Прервано пользователем.")
        sys.exit(0)
