#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Меню перезагрузки Android-устройства.
Поддерживает adb (device / recovery / sideload) и fastboot.

Состояние устройства обновляется в фоне каждую секунду —
меню перерисовывается автоматически при изменении статуса.
"""

import os
import select
import subprocess
import sys
import threading
import time
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
#  Настройки
# ─────────────────────────────────────────────────────────────────────────────

_PT           = Path(r"C:\platform-tools")
ADB           = str(_PT / "adb.exe")
FASTBOOT      = str(_PT / "fastboot.exe")
POLL_INTERVAL = 1.0   # интервал опроса устройств (сек)


# ─────────────────────────────────────────────────────────────────────────────
#  Утилиты
# ─────────────────────────────────────────────────────────────────────────────

def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _run(cmd: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess | None:
    """Запускает команду, возвращает результат или None при ошибке."""
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (subprocess.SubprocessError, OSError):
        return None


def _tools_available() -> tuple[bool, bool]:
    """Проверяет наличие adb.exe и fastboot.exe. Возвращает (adb_ok, fb_ok)."""
    return Path(ADB).is_file(), Path(FASTBOOT).is_file()


# ─────────────────────────────────────────────────────────────────────────────
#  Опрос устройств
# ─────────────────────────────────────────────────────────────────────────────

def _adb_devices() -> list[tuple[str, str]]:
    """Возвращает список (serial, state) из `adb devices`."""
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


def _fastboot_devices() -> list[str]:
    """Возвращает список серийников из `fastboot devices`."""
    r = _run([FASTBOOT, "devices"])
    if not r:
        return []
    result = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if line:
            result.append(line.split()[0])
    return result


def _get_model(serial: str, state: str) -> str:
    """
    Получает модель устройства.
    В adb-режиме — через getprop, в fastboot — через getvar product.
    Возвращает строку модели или "" если не удалось.
    """
    if state in ("device", "recovery", "sideload"):
        r = _run([ADB, "-s", serial, "shell", "getprop", "ro.product.model"], timeout=4)
        if r and r.returncode == 0:
            return r.stdout.strip()

    elif state == "fastboot":
        r = _run([FASTBOOT, "-s", serial, "getvar", "product"], timeout=4)
        if r:
            # fastboot пишет в stderr: "product: <value>"
            for line in (r.stderr + r.stdout).splitlines():
                if line.lower().startswith("product:"):
                    return line.split(":", 1)[1].strip()

    return ""


# Приоритеты adb-состояний
_ADB_PRIORITY = {"device": 3, "recovery": 2, "sideload": 1}


def detect_mode() -> tuple[str, str, str, str]:
    """
    Определяет режим первого найденного устройства.
    Возвращает (mode, serial, state, model):
      mode   — "adb" | "fastboot" | "none"
      serial — серийный номер или ""
      state  — "device" | "recovery" | "sideload" | "fastboot" | "unauthorized" | ""
      model  — название модели или ""
    """
    best = None
    for serial, state in _adb_devices():
        prio = _ADB_PRIORITY.get(state, 0)
        if prio > 0:
            if best is None or prio > best[0]:
                best = (prio, serial, state)

    if best:
        _, serial, state = best
        model = _get_model(serial, state)
        return "adb", serial, state, model

    # Unauthorized — отдельно
    for serial, state in _adb_devices():
        if state == "unauthorized":
            return "adb", serial, "unauthorized", ""

    fb = _fastboot_devices()
    if fb:
        serial = fb[0]
        model  = _get_model(serial, "fastboot")
        return "fastboot", serial, "fastboot", model

    return "none", "", "", ""


# ─────────────────────────────────────────────────────────────────────────────
#  Фоновый монитор
# ─────────────────────────────────────────────────────────────────────────────

class DeviceMonitor:
    """
    Раз в POLL_INTERVAL секунд опрашивает adb/fastboot и кэширует состояние.
    При изменении состояния устанавливает событие changed для перерисовки меню.
    Потокобезопасен. Доступ через .get().
    """

    def __init__(self) -> None:
        self._lock    = threading.Lock()
        self._state   : tuple[str, str, str, str] = ("none", "", "", "")
        self._stop    = threading.Event()
        self.changed  = threading.Event()   # сигнал главному потоку
        self._thread  = threading.Thread(
            target=self._loop, daemon=True, name="DeviceMonitor"
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def get(self) -> tuple[str, str, str, str]:
        with self._lock:
            return self._state

    def force_refresh(self) -> None:
        """Немедленно обновить состояние без ожидания тика."""
        new = detect_mode()
        with self._lock:
            old = self._state
            self._state = new
        # Сигналим только при реальном изменении (mode/serial/state)
        if new[:3] != old[:3]:
            self.changed.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.force_refresh()
            self._stop.wait(POLL_INTERVAL)


# ─────────────────────────────────────────────────────────────────────────────
#  Перезагрузка
# ─────────────────────────────────────────────────────────────────────────────

_REBOOT_CMDS: dict[tuple[str, str], list[str]] = {
    ("adb",      "bootloader"): [ADB,      "{serial}", "reboot", "bootloader"],
    ("adb",      "recovery"):   [ADB,      "{serial}", "reboot", "recovery"],
    ("adb",      "system"):     [ADB,      "{serial}", "reboot"],
    ("fastboot", "recovery"):   [FASTBOOT, "{serial}", "reboot", "recovery"],
    ("fastboot", "system"):     [FASTBOOT, "{serial}", "reboot"],
}


def reboot(target: str, monitor: DeviceMonitor) -> None:
    """target: "bootloader" | "recovery" | "system" """
    monitor.force_refresh()
    mode, serial, state, model = monitor.get()

    print()

    if mode == "none":
        print("  Устройство не найдено ни в adb, ни в fastboot.")
        print("  Проверьте кабель, драйверы и что USB-отладка включена.")
        return

    if state == "unauthorized":
        print("  Устройство подключено, но не авторизовано.")
        print("  На телефоне появился запрос — нажмите «Разрешить».")
        return

    # Уже там?
    already = (
        (mode == "adb"      and state == target) or
        (mode == "fastboot" and target == "bootloader")
    )
    if already:
        labels = {
            "bootloader": "fastboot / bootloader",
            "recovery":   "recovery",
            "system":     "system",
        }
        print(f"  Устройство уже в режиме: {labels.get(target, target)}.")
        return

    key = (mode, target)
    if key not in _REBOOT_CMDS:
        print(f"  Переход «{mode} → {target}» не поддерживается.")
        return

    # Строим команду: {serial} → -s <serial>
    cmd: list[str] = []
    for part in _REBOOT_CMDS[key]:
        if part == "{serial}":
            cmd += ["-s", serial]
        else:
            cmd.append(part)

    dev_label = f"{model} ({serial})" if model else serial
    print(f"  Устройство: {dev_label}")
    print(f"  Режим:      {mode}  →  {target}")
    print(f"  Команда:    {' '.join(cmd)}")
    print()

    r = _run(cmd, timeout=10)
    if r is None:
        print("  Ошибка: не удалось запустить команду.")
    elif r.returncode == 0:
        print("  Команда отправлена успешно.")
        # Даём устройству уйти в перезагрузку, потом обновляем статус
        time.sleep(2.0)
        monitor.force_refresh()
    else:
        err = (r.stderr or r.stdout or "нет ответа").strip()
        print(f"  Ошибка (код {r.returncode}): {err}")


# ─────────────────────────────────────────────────────────────────────────────
#  Отрисовка меню
# ─────────────────────────────────────────────────────────────────────────────

_STATE_LABELS = {
    "device":       "system       (adb)",
    "recovery":     "recovery     (adb)",
    "sideload":     "sideload     (adb)",
    "unauthorized": "НЕ АВТОРИЗОВАНО  (adb)",
    "fastboot":     "bootloader   (fastboot)",
    "":             "—",
}

_MENU_ITEMS = [
    ("1", "→ bootloader  (fastboot mode)"),
    ("2", "→ recovery"),
    ("3", "→ system       (обычная загрузка)"),
    ("0", "   выход"),
]

_W = 40   # ширина рамки


def _draw_menu(monitor: DeviceMonitor) -> None:
    mode, serial, state, model = monitor.get()

    print("─" * _W)
    print("   Перезагрузка устройства")
    print("─" * _W)

    if mode == "none":
        print("  Устройство: ожидание подключения...")
    else:
        dev_label = f"{model}  [{serial}]" if model else serial
        print(f"  Устройство: {dev_label}")
        print(f"  Режим:      {_STATE_LABELS.get(state, state)}")

    print("─" * _W)
    for key, desc in _MENU_ITEMS:
        print(f"   {key}  {desc}")
    print("─" * _W)


# ─────────────────────────────────────────────────────────────────────────────
#  Неблокирующий ввод (Windows)
# ─────────────────────────────────────────────────────────────────────────────

def _read_input_with_timeout(
    prompt: str,
    timeout: float,
    buf: list[str],
    show_prompt: bool = True,
) -> str | None:
    """
    Ждёт ввода не дольше timeout секунд, сохраняя набранный текст между вызовами.
    Возвращает строку после Enter или None при таймауте.

    prompt выводится только при show_prompt=True, чтобы не дублировать его
    на каждом тике опроса устройства.

    На Windows используем msvcrt, на Unix — select.
    """
    if show_prompt:
        sys.stdout.write(prompt)
        sys.stdout.flush()

    if os.name == "nt":
        import msvcrt
        start = time.monotonic()
        while True:
            if msvcrt.kbhit():
                ch = msvcrt.getwche()   # эхо символа
                if ch in ("\r", "\n"):
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    line = "".join(buf).strip()
                    buf.clear()
                    return line
                if ch == "\x03":        # Ctrl+C
                    raise KeyboardInterrupt
                if ch == "\x08":        # Backspace
                    if buf:
                        buf.pop()
                else:
                    buf.append(ch)
            if time.monotonic() - start >= timeout:
                return None
            time.sleep(0.05)
    else:
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if ready:
            line = sys.stdin.readline().strip()
            buf.clear()
            return line
        return None


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    # Проверка наличия инструментов
    adb_ok, fb_ok = _tools_available()
    if not adb_ok or not fb_ok:
        missing = [p for ok, p in [(adb_ok, ADB), (fb_ok, FASTBOOT)] if not ok]
        print("Не найдены файлы:")
        for m in missing:
            print(f"  {m}")
        print("Сначала запустите скрипт установки platform-tools.")
        try:
            input("\nНажмите Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
        return 1

    monitor = DeviceMonitor()
    monitor.start()

    # Ждём первого опроса
    time.sleep(POLL_INTERVAL * 0.9)

    actions = {"1": "bootloader", "2": "recovery", "3": "system"}
    input_buf: list[str] = []
    prompt_shown = False
    need_draw = True

    try:
        while True:
            if need_draw:
                clear_screen()
                monitor.changed.clear()
                _draw_menu(monitor)
                need_draw = False
                prompt_shown = False

            # Ждём ввода; меню перерисовываем только при изменении состояния
            choice = _read_input_with_timeout(
                "  Выбор: ",
                timeout=POLL_INTERVAL,
                buf=input_buf,
                show_prompt=not prompt_shown,
            )
            prompt_shown = True

            if choice is None:
                if monitor.changed.is_set():
                    input_buf.clear()
                    need_draw = True
                continue

            prompt_shown = False
            need_draw = True

            # — — — обработка выбора — — —

            if choice == "0":
                print("\n  Выход.")
                return 0

            if choice in actions:
                clear_screen()
                reboot(actions[choice], monitor)
                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    print("\n  Выход.")
                    return 0
            elif choice == "":
                # просто Enter — перерисовать
                continue
            else:
                clear_screen()
                print(f"  Неизвестная команда: «{choice}».")
                print("  Введите 1, 2, 3 или 0.")
                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    print("\n  Выход.")
                    return 0

    except KeyboardInterrupt:
        print("\n  Выход.")
        return 0

    finally:
        monitor.stop()


if __name__ == "__main__":
    sys.exit(main())
