#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_logcat.py — цветной просмотр logcat с интерактивной настройкой фильтров.

ADB берётся из C:\\platform-tools\\adb.exe.
Перед запуском показывает меню настройки: уровень, тег, текст, пакет.
Вывод раскрашен по уровню логирования.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
#  Настройки
# ─────────────────────────────────────────────────────────────────────────────

_PT      = Path(r"C:\platform-tools")
ADB      = str(_PT / "adb.exe")
POLL_INTERVAL = 1.0


# ─────────────────────────────────────────────────────────────────────────────
#  Уровни и цвета
# ─────────────────────────────────────────────────────────────────────────────

LEVELS = {"V": 0, "D": 1, "I": 2, "W": 3, "E": 4, "F": 5}

LEVEL_NAMES = {
    "V": "Verbose  — всё подряд",
    "D": "Debug    — отладка",
    "I": "Info     — информация",
    "W": "Warning  — предупреждения",
    "E": "Error    — только ошибки",
    "F": "Fatal    — только критические",
}

# ANSI-цвета для каждого уровня
_RESET  = "\033[0m"
_BOLD   = "\033[1m"
_COLORS = {
    "V": "\033[37m",        # белый (тусклый)
    "D": "\033[36m",        # циан
    "I": "\033[32m",        # зелёный
    "W": "\033[33m",        # жёлтый
    "E": "\033[31m",        # красный
    "F": "\033[1;31m",      # жирный красный
}

# Включаем ANSI на Windows
if os.name == "nt":
    import ctypes
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.SetConsoleMode(kernel32.GetStdHandle(-11), 7)
    except Exception:
        pass


def _colorize(level: str, line: str, highlight_re: re.Pattern | None = None) -> str:
    color = _COLORS.get(level, "")
    if not color:
        return line
    if highlight_re:
        # Подсвечиваем найденный текст внутри строки жирным белым
        line = highlight_re.sub(
            lambda m: f"\033[1;97m{m.group()}{_RESET}{color}", line
        )
    return f"{color}{line}{_RESET}"


# ─────────────────────────────────────────────────────────────────────────────
#  Разбор строки logcat
# ─────────────────────────────────────────────────────────────────────────────

LOG_RE = re.compile(
    r"^\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d{3}\s+"
    r"(?P<pid>\d+)\s+\d+\s+"
    r"(?P<level>[VDIWEFS])\s+"
    r"(?P<tag>.+?)\s*:\s?"
    r"(?P<msg>.*)$"
)


# ─────────────────────────────────────────────────────────────────────────────
#  Утилиты adb
# ─────────────────────────────────────────────────────────────────────────────

def _run(cmd: list[str], timeout: float = 6.0) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return None


def _tool_available() -> bool:
    return Path(ADB).is_file()


def _list_devices() -> list[tuple[str, str]]:
    """Возвращает список (serial, state) всех устройств."""
    r = _run([ADB, "devices"])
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


def _get_model(serial: str) -> str:
    r = _run([ADB, "-s", serial, "shell", "getprop", "ro.product.model"], timeout=4)
    if r and r.returncode == 0:
        return r.stdout.strip()
    return ""


def _wait_for_device(poll: float = POLL_INTERVAL) -> str | None:
    """
    Ждёт подключения устройства.
    Если устройств несколько — предлагает выбрать.
    Возвращает серийник или None при Ctrl+C.
    """
    print()
    print("  Подключите телефон и разрешите отладку по USB.")
    last_msg = ""
    while True:
        devices = [(s, st) for s, st in _list_devices() if st == "device"]

        if len(devices) == 1:
            serial = devices[0][0]
            model  = _get_model(serial)
            label  = f"{model}  [{serial}]" if model else serial
            print(f"\r  Устройство: {label}          ")
            return serial

        if len(devices) > 1:
            print()
            print("  Найдено несколько устройств:")
            for i, (s, _) in enumerate(devices, 1):
                model = _get_model(s)
                label = f"{model}  [{s}]" if model else s
                print(f"    {i}  —  {label}")
            print()
            while True:
                try:
                    raw = input("  Выберите номер устройства: ").strip()
                except (EOFError, KeyboardInterrupt):
                    return None
                if raw.isdigit() and 1 <= int(raw) <= len(devices):
                    return devices[int(raw) - 1][0]
                print("  Введите номер из списка.")

        msg = "  Ожидание устройства...  (Ctrl+C — прервать поиск)"
        if msg != last_msg:
            print(f"\r{msg}", end="", flush=True)
            last_msg = msg

        try:
            time.sleep(poll)
        except KeyboardInterrupt:
            return None


def _resolve_pids(serial: str, package: str) -> set[int]:
    """Ищет PID-ы пакета через ps -A (надёжнее чем pidof)."""
    r = _run([ADB, "-s", serial, "shell", "ps", "-A"], timeout=8)
    if not r:
        return set()
    pids = set()
    for line in r.stdout.splitlines():
        if package in line:
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                pids.add(int(parts[1]))
    return pids


# ─────────────────────────────────────────────────────────────────────────────
#  Интерактивное меню фильтров
# ─────────────────────────────────────────────────────────────────────────────

def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _ask(prompt: str, default: str = "") -> str:
    """Ввод с подсказкой и дефолтом."""
    hint = f" [{default}]" if default else " [пусто — пропустить]"
    try:
        val = input(f"  {prompt}{hint}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return val if val else default


def _choose_level() -> str:
    """Интерактивный выбор минимального уровня лога."""
    print()
    print("  Минимальный уровень логирования:")
    print("  " + "─" * 38)
    keys = list(LEVELS.keys())
    for i, k in enumerate(keys, 1):
        print(f"    {i}  —  {k}  {LEVEL_NAMES[k]}")
    print("  " + "─" * 38)
    while True:
        try:
            raw = input("  Выберите уровень [по умолчанию — V (всё)]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return "V"
        if raw == "":
            return "V"
        if raw.upper() in LEVELS:
            return raw.upper()
        if raw.isdigit() and 1 <= int(raw) <= len(keys):
            return keys[int(raw) - 1]
        print("  Введите номер (1–6) или букву уровня (V/D/I/W/E/F).")


def configure_filters(serial: str) -> dict:
    """
    Показывает интерактивное меню настройки фильтров.
    Возвращает словарь с параметрами.
    """
    _W = 44

    while True:
        clear_screen()

        model = _get_model(serial)
        label = f"{model}  [{serial}]" if model else serial

        print("─" * _W)
        print("   Настройка фильтров logcat")
        print("─" * _W)
        print(f"   Устройство: {label}")
        print("─" * _W)
        print()
        print("  Что ты хочешь смотреть?")
        print()
        print("  1  —  Всё подряд (без фильтров)")
        print("  2  —  Только ошибки и предупреждения (W+)")
        print("  3  —  Только ошибки (E+)")
        print("  4  —  По приложению / пакету")
        print("  5  —  По тегу (например: ActivityManager, Bluetooth)")
        print("  6  —  По тексту в сообщении")
        print("  7  —  Настроить всё вручную")
        print()
        print("─" * _W)

        try:
            choice = input("  Выбор: ").strip()
        except (EOFError, KeyboardInterrupt):
            return {}

        # Быстрые пресеты
        if choice == "1":
            return {"level": "V", "tags": [], "msg_re": None,
                    "package": "", "pids": set(), "clear": False, "output": ""}

        if choice == "2":
            return {"level": "W", "tags": [], "msg_re": None,
                    "package": "", "pids": set(), "clear": False, "output": ""}

        if choice == "3":
            return {"level": "E", "tags": [], "msg_re": None,
                    "package": "", "pids": set(), "clear": False, "output": ""}

        if choice == "4":
            print()
            pkg = _ask("Имя пакета (например com.google.chrome)")
            if not pkg:
                continue
            level = _choose_level()
            return {"level": level, "tags": [], "msg_re": None,
                    "package": pkg, "pids": set(), "clear": False, "output": ""}

        if choice == "5":
            print()
            print("  Введите теги через запятую.")
            print("  Примеры: ActivityManager, Bluetooth, WiFi, dalvikvm")
            raw = _ask("Теги")
            if not raw:
                continue
            tags = [t.strip() for t in raw.split(",") if t.strip()]
            level = _choose_level()
            return {"level": level, "tags": tags, "msg_re": None,
                    "package": "", "pids": set(), "clear": False, "output": ""}

        if choice == "6":
            print()
            print("  Введите текст или regex для поиска в сообщениях.")
            print("  Примеры: crash, Exception, battery, NullPointer")
            raw = _ask("Текст / regex")
            if not raw:
                continue
            level = _choose_level()
            return {"level": level, "tags": [], "msg_re": raw,
                    "package": "", "pids": set(), "clear": False, "output": ""}

        if choice == "7":
            # Ручная настройка
            print()
            level = _choose_level()

            print()
            print("  Теги (через запятую, пусто — все):")
            print("  Примеры: ActivityManager, Bluetooth, WiFi")
            raw_tags = _ask("Теги")
            tags = [t.strip() for t in raw_tags.split(",") if t.strip()] if raw_tags else []

            print()
            print("  Текст / regex для поиска в сообщениях (пусто — все):")
            msg_raw = _ask("Текст / regex")
            msg_re = msg_raw if msg_raw else None

            print()
            print("  Имя пакета для фильтрации по PID (пусто — без фильтра):")
            pkg = _ask("Пакет")

            print()
            print("  Очистить буфер перед чтением?")
            clr_raw = _ask("Очистить буфер (y/n)", "n").lower()
            clr = clr_raw == "y"

            print()
            print("  Сохранить лог в файл? (пусто — не сохранять)")
            out = _ask("Путь к файлу")

            return {"level": level, "tags": tags, "msg_re": msg_re,
                    "package": pkg, "pids": set(), "clear": clr, "output": out}

        print("  Введите число от 1 до 7.")
        time.sleep(0.8)


# ─────────────────────────────────────────────────────────────────────────────
#  Запуск logcat
# ─────────────────────────────────────────────────────────────────────────────

def _print_header(serial: str, filters: dict) -> None:
    """Печатает сводку активных фильтров перед стартом."""
    _W = 52
    model = _get_model(serial)
    label = f"{model}  [{serial}]" if model else serial

    print()
    print("─" * _W)
    print("   Logcat запущен")
    print("─" * _W)
    print(f"   Устройство : {label}")
    print(f"   Уровень    : {filters['level']}  ({LEVEL_NAMES.get(filters['level'], '')})")

    if filters["tags"]:
        print(f"   Теги       : {', '.join(filters['tags'])}")
    if filters["msg_re"]:
        print(f"   Поиск      : {filters['msg_re']}")
    if filters["package"]:
        print(f"   Пакет      : {filters['package']}")
        if filters["pids"]:
            print(f"   PID-ы      : {', '.join(str(p) for p in filters['pids'])}")
    if filters["output"]:
        print(f"   Файл       : {filters['output']}")
    if filters["clear"]:
        print("   Буфер      : очищен перед стартом")

    print("─" * _W)
    print("   Ctrl+C — остановить")
    print("─" * _W)
    print()


def run_logcat(serial: str, filters: dict) -> int:
    adb = [ADB, "-s", serial]

    if filters.get("clear"):
        subprocess.run(adb + ["logcat", "-c"], check=False)
        print("  [OK] Буфер очищен.")

    # Разрешаем PID-ы пакета
    if filters.get("package"):
        pids = _resolve_pids(serial, filters["package"])
        if pids:
            filters["pids"] = pids
            print(f"  [OK] Найдены PID-ы пакета {filters['package']}: {pids}")
        else:
            print(f"  [!] PID-ы пакета {filters['package']} не найдены.")
            print("      Лог будет без фильтра по PID.")

    _print_header(serial, filters)

    # Компилируем фильтры
    min_level  = LEVELS.get(filters["level"], 0)
    tag_res    = [re.compile(t, re.IGNORECASE) for t in filters.get("tags", [])]
    msg_re     = re.compile(filters["msg_re"], re.IGNORECASE) if filters.get("msg_re") else None
    pids       = filters.get("pids", set())
    out_path   = filters.get("output", "")

    cmd = adb + ["logcat", "-v", "threadtime"]
    out_file = open(out_path, "w", encoding="utf-8") if out_path else None

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )

    line_count  = 0
    shown_count = 0

    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            line_count += 1

            # Разбираем строку
            m = LOG_RE.match(line)

            if not m:
                # Служебные строки logcat — выводим серым
                print(f"\033[90m{line}{_RESET}", flush=True)
                if out_file:
                    out_file.write(line + "\n")
                continue

            level = m.group("level")
            pid   = int(m.group("pid"))
            tag   = m.group("tag")

            # ── Фильтры ──
            if LEVELS.get(level, 0) < min_level:
                continue
            if pids and pid not in pids:
                continue
            if tag_res and not any(r.search(tag) for r in tag_res):
                continue
            if msg_re and not msg_re.search(m.group("msg")):
                continue

            shown_count += 1
            colored = _colorize(level, line, msg_re)
            print(colored, flush=True)

            if out_file:
                out_file.write(line + "\n")

    except KeyboardInterrupt:
        print()
        print(f"\033[90m  Остановлено. Показано {shown_count} строк из {line_count}.{_RESET}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if out_file:
            out_file.close()
            print(f"  Лог сохранён: {out_path}")

    return 0


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    if not _tool_available():
        print(f"  adb не найден: {ADB}")
        print("  Сначала запустите скрипт установки platform-tools.")
        try:
            input("\n  Нажмите Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
        return 1

    clear_screen()
    print("─" * 44)
    print("   ADB Logcat")
    print("─" * 44)

    serial = _wait_for_device()
    if serial is None:
        print("\n  Выход.")
        return 0

    while True:
        filters = configure_filters(serial)
        if not filters:
            print("\n  Выход.")
            return 0

        clear_screen()
        run_logcat(serial, filters)

        # После остановки — предложить перезапустить или выйти
        print()
        print("─" * 44)
        print("   1  —  Настроить фильтры заново")
        print("   2  —  Запустить с теми же фильтрами")
        print("   0  —  Выход")
        print("─" * 44)
        try:
            again = input("  Выбор: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n  Выход.")
            return 0

        if again == "1":
            continue
        if again == "2":
            clear_screen()
            run_logcat(serial, filters)
            continue
        print("\n  Выход.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
