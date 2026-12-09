#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Bootloader Manager — проверка и управление загрузчиком Android.

Работает только с устройствами в fastboot-режиме.
Если устройство в adb — попросит перезагрузить в bootloader.

В конце ждёт нажатия Enter, чтобы окно не закрывалось.
"""

import os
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
POLL_INTERVAL = 1.5


# ─────────────────────────────────────────────────────────────────────────────
#  Утилиты
# ─────────────────────────────────────────────────────────────────────────────

def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _run(cmd: list[str], timeout: float = 6.0) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return None


def _tools_available() -> bool:
    return Path(ADB).is_file() and Path(FASTBOOT).is_file()


# ─────────────────────────────────────────────────────────────────────────────
#  Опрос устройств
# ─────────────────────────────────────────────────────────────────────────────

def _fastboot_devices() -> list[str]:
    r = _run([FASTBOOT, "devices"])
    if not r:
        return []
    result = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if line and "\t" in line:
            result.append(line.split("\t")[0].strip())
    return result


def _adb_devices() -> list[tuple[str, str]]:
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


def _get_fastboot_var(serial: str, var: str) -> str:
    """Читает переменную fastboot getvar. Fastboot пишет в stderr."""
    r = _run([FASTBOOT, "-s", serial, "getvar", var], timeout=5)
    if not r:
        return ""
    for line in (r.stderr + r.stdout).splitlines():
        low = line.lower().strip()
        if low.startswith(f"{var.lower()}:"):
            return line.split(":", 1)[1].strip()
    return ""


def _get_model_fastboot(serial: str) -> str:
    model = _get_fastboot_var(serial, "product")
    return model if model else serial


# ─────────────────────────────────────────────────────────────────────────────
#  Статус загрузчика
# ─────────────────────────────────────────────────────────────────────────────

def _bootloader_status(serial: str) -> str:
    """
    Возвращает: "unlocked" | "locked" | "unknown"
    """
    val = _get_fastboot_var(serial, "unlocked").lower()
    if val == "yes":
        return "unlocked"
    if val == "no":
        return "locked"
    return "unknown"


# ─────────────────────────────────────────────────────────────────────────────
#  Фоновый монитор
# ─────────────────────────────────────────────────────────────────────────────

class DeviceMonitor:
    """
    Следит только за fastboot-устройствами.
    Если устройство в adb — фиксирует это отдельно (чтобы подсказать).
    При изменении — устанавливает событие changed.
    """

    def __init__(self) -> None:
        self._lock   = threading.Lock()
        # (serial, model, bl_status) | None
        self._device : tuple[str, str, str] | None = None
        self._has_adb : bool = False
        self._stop   = threading.Event()
        self.changed = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="DeviceMonitor"
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def get_device(self) -> tuple[str, str, str] | None:
        """Возвращает (serial, model, bl_status) или None."""
        with self._lock:
            return self._device

    def has_adb(self) -> bool:
        """True если устройство есть в adb (но не в fastboot)."""
        with self._lock:
            return self._has_adb

    def force_refresh(self) -> None:
        fb  = _fastboot_devices()
        adb = [s for s, st in _adb_devices()
               if st in ("device", "recovery", "sideload")]

        if fb:
            serial     = fb[0]
            model      = _get_model_fastboot(serial)
            bl         = _bootloader_status(serial)
            new_device  = (serial, model, bl)
            new_has_adb = False
        else:
            new_device  = None
            new_has_adb = bool(adb)

        with self._lock:
            old_device  = self._device
            old_has_adb = self._has_adb
            self._device  = new_device
            self._has_adb = new_has_adb

        if new_device != old_device or new_has_adb != old_has_adb:
            self.changed.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.force_refresh()
            self._stop.wait(POLL_INTERVAL)


# ─────────────────────────────────────────────────────────────────────────────
#  Операции с загрузчиком
# ─────────────────────────────────────────────────────────────────────────────

def _confirm(prompt: str) -> bool:
    """Запрашивает подтверждение y/n. Возвращает True при 'y'."""
    try:
        ans = input(f"\n  {prompt} [y/n]: ").strip().lower()
        return ans == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def op_unlock(serial: str, model: str) -> None:
    print()
    print("  ╔══════════════════════════════════════════════╗")
    print("  ║         ВНИМАНИЕ — РАЗБЛОКИРОВКА             ║")
    print("  ╠══════════════════════════════════════════════╣")
    print("  ║  Разблокировка загрузчика СОТРЁТ все данные  ║")
    print("  ║  с устройства (factory reset).               ║")
    print("  ║                                              ║")
    print("  ║  На некоторых устройствах (vivo, iQOO и др.) ║")
    print("  ║  разблокировка невозможна программно.        ║")
    print("  ╚══════════════════════════════════════════════╝")
    print()

    if not _confirm(f"Разблокировать загрузчик на {model}?"):
        print("\n  Отменено.")
        return

    print("\n  Отправляю команду разблокировки...")
    print("  На экране устройства может появиться запрос — подтвердите кнопками громкости + питанием.")
    print()

    # Основная команда (Android 7+)
    r = _run([FASTBOOT, "-s", serial, "flashing", "unlock"], timeout=30)

    if r and r.returncode == 0:
        print("  [OK] Команда выполнена.")
        print("       Если на экране устройства появился запрос —")
        print("       подтвердите его кнопками Volume Up + Power.")
        return

    # Fallback — старые устройства (Nexus, некоторые MediaTek)
    err = ((r.stderr + r.stdout) if r else "").strip()
    print(f"  [!] flashing unlock не сработал: {err or 'нет ответа'}")
    print("      Пробую устаревшую команду oem unlock...")

    r2 = _run([FASTBOOT, "-s", serial, "oem", "unlock"], timeout=30)
    if r2 and r2.returncode == 0:
        print("  [OK] oem unlock выполнен.")
    else:
        err2 = ((r2.stderr + r2.stdout) if r2 else "").strip()
        print(f"  [!] oem unlock тоже не сработал: {err2 or 'нет ответа'}")
        print()
        print("  Возможные причины:")
        print("    — Устройство не поддерживает разблокировку (vivo, iQOO и др.)")
        print("    — Нужно включить OEM unlock в настройках разработчика")
        print("    — Производитель заблокировал разблокировку на уровне прошивки")


def op_lock(serial: str, model: str) -> None:
    print()
    print("  ╔══════════════════════════════════════════════╗")
    print("  ║           ВНИМАНИЕ — БЛОКИРОВКА              ║")
    print("  ╠══════════════════════════════════════════════╣")
    print("  ║  Блокировка загрузчика также СОТРЁТ данные.  ║")
    print("  ║  Убедитесь, что на устройстве стоит          ║")
    print("  ║  стоковая прошивка — иначе устройство        ║")
    print("  ║  может не загрузиться (bootloop / brick).    ║")
    print("  ╚══════════════════════════════════════════════╝")
    print()

    if not _confirm(f"Заблокировать загрузчик на {model}?"):
        print("\n  Отменено.")
        return

    print("\n  Отправляю команду блокировки...")

    r = _run([FASTBOOT, "-s", serial, "flashing", "lock"], timeout=30)

    if r and r.returncode == 0:
        print("  [OK] Команда выполнена.")
        print("       Если на экране устройства появился запрос —")
        print("       подтвердите его кнопками Volume Up + Power.")
        return

    err = ((r.stderr + r.stdout) if r else "").strip()
    print(f"  [!] flashing lock не сработал: {err or 'нет ответа'}")

    # Fallback
    print("      Пробую устаревшую команду oem lock...")
    r2 = _run([FASTBOOT, "-s", serial, "oem", "lock"], timeout=30)
    if r2 and r2.returncode == 0:
        print("  [OK] oem lock выполнен.")
    else:
        err2 = ((r2.stderr + r2.stdout) if r2 else "").strip()
        print(f"  [!] oem lock тоже не сработал: {err2 or 'нет ответа'}")


def op_fastboot_info(serial: str, model: str) -> None:
    print()
    print(f"  Fastboot Info — {model}  [{serial}]")
    print("  " + "─" * 44)

    # ── Идентификация ─────────────────────────────────────────────────────
    print("  [ Идентификация ]")

    vars_id = [
        ("product",            "Модель (product)        "),
        ("serialno",           "Серийный номер          "),
        ("version-bootloader", "Версия загрузчика       "),
        ("version-baseband",   "Версия модема           "),
        ("hw-revision",        "Ревизия платы           "),
    ]
    for var, label in vars_id:
        val = _get_fastboot_var(serial, var)
        print(f"    {label}: {val if val else '— (не поддерживается)'}")

    print("  " + "─" * 44)

    # ── Безопасность ──────────────────────────────────────────────────────
    print("  [ Безопасность ]")

    unlocked = _get_fastboot_var(serial, "unlocked").lower()
    if unlocked == "yes":
        bl_label = "ДА  (разблокирован)"
    elif unlocked == "no":
        bl_label = "нет  (заблокирован)"
    else:
        bl_label = "— (не поддерживается)"
    print(f"    {'Загрузчик разблокирован':<24}: {bl_label}")

    secure = _get_fastboot_var(serial, "secure").lower()
    if secure == "yes":
        sec_label = "ДА  (Secure Boot активен)"
    elif secure == "no":
        sec_label = "нет"
    else:
        sec_label = "— (не поддерживается)"
    print(f"    {'Secure Boot':<24}: {sec_label}")

    verity = _get_fastboot_var(serial, "verity-mode").lower()
    if verity == "enforcing":
        verity_label = "enforcing  (dm-verity включён)"
    elif verity in ("disabled", "permissive"):
        verity_label = f"{verity}  (dm-verity выключен)"
    elif verity:
        verity_label = verity
    else:
        verity_label = "— (не поддерживается)"
    print(f"    {'dm-verity':<24}: {verity_label}")

    crit = _get_fastboot_var(serial, "device-critical-locked").lower()
    if crit == "yes":
        crit_label = "ДА  (критичные разделы защищены)"
    elif crit == "no":
        crit_label = "нет  (flash критичных разделов разрешён)"
    else:
        crit_label = "— (не поддерживается)"
    print(f"    {'Critical lock':<24}: {crit_label}")

    digest = _get_fastboot_var(serial, "vbmeta-digest")
    print(f"    {'vbmeta digest':<24}: {digest if digest else '— (не поддерживается)'}")

    print("  " + "─" * 44)

    # ── A/B слоты ─────────────────────────────────────────────────────────
    print("  [ Схема разделов / A/B ]")

    slot_count = _get_fastboot_var(serial, "slot-count")
    if slot_count == "2":
        slot_label = "2  (A/B устройство)"
    elif slot_count == "1":
        slot_label = "1  (только один слот)"
    elif slot_count:
        slot_label = slot_count
    else:
        slot_label = "— (нет A/B / не поддерживается)"
    print(f"    {'Количество слотов':<24}: {slot_label}")

    cur_slot = _get_fastboot_var(serial, "current-slot")
    print(f"    {'Текущий слот':<24}: {cur_slot if cur_slot else '— (не поддерживается)'}")

    is_logical = _get_fastboot_var(serial, "is-logical:super").lower()
    if is_logical == "yes":
        logical_label = "ДА  (dynamic partitions)"
    elif is_logical == "no":
        logical_label = "нет"
    else:
        logical_label = "— (не поддерживается)"
    print(f"    {'Динамические разделы':<24}: {logical_label}")

    print("  " + "─" * 44)

    # ── Размеры разделов ──────────────────────────────────────────────────
    print("  [ Размеры ключевых разделов ]")

    def fmt_size(raw: str) -> str:
        """Конвертирует hex-строку размера в МБ/ГБ."""
        if not raw:
            return ""
        try:
            val = int(raw, 16) if raw.startswith("0x") else int(raw)
            if val >= 1024 ** 3:
                return f"{val / 1024 ** 3:.2f} ГБ  ({raw})"
            if val >= 1024 ** 2:
                return f"{val / 1024 ** 2:.0f} МБ  ({raw})"
            if val >= 1024:
                return f"{val / 1024:.0f} КБ  ({raw})"
            return f"{val} Б  ({raw})"
        except ValueError:
            return raw

    partitions = ["boot", "recovery", "super", "system", "vendor", "userdata"]
    any_found = False
    for part in partitions:
        raw = _get_fastboot_var(serial, f"partition-size:{part}")
        if raw:
            any_found = True
            print(f"    {part:<24}: {fmt_size(raw)}")
    if not any_found:
        print("    — (устройство не раскрывает размеры разделов)")

    print("  " + "─" * 44)

    # ── Подсказки ─────────────────────────────────────────────────────────
    print()
    print("  Подсказки:")
    print("    partition-size:boot — важно перед прошивкой Magisk / boot.img")
    print("    slot-count = 2      — A/B: нужно прошивать оба слота")
    print("    dm-verity enforcing — отключите перед патчем /system")
    print("    vbmeta digest       — сравни до/после прошивки для проверки")
    print("  " + "─" * 44)


# ─────────────────────────────────────────────────────────────────────────────
#  Неблокирующий ввод (Windows / Unix)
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
    """
    if show_prompt:
        sys.stdout.write(prompt)
        sys.stdout.flush()

    if os.name == "nt":
        import msvcrt
        start = time.monotonic()
        while True:
            if msvcrt.kbhit():
                ch = msvcrt.getwche()
                if ch in ("\r", "\n"):
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    line = "".join(buf).strip()
                    buf.clear()
                    return line
                if ch == "\x03":
                    raise KeyboardInterrupt
                if ch == "\x08":
                    if buf:
                        buf.pop()
                else:
                    buf.append(ch)
            if time.monotonic() - start >= timeout:
                return None
            time.sleep(0.05)
    else:
        import select
        ready, _, _ = select.select([sys.stdin], [], [], timeout)
        if ready:
            line = sys.stdin.readline().strip()
            buf.clear()
            return line
        return None


# ─────────────────────────────────────────────────────────────────────────────
#  Меню
# ─────────────────────────────────────────────────────────────────────────────

_W = 42

_BL_STATUS_LABEL = {
    "unlocked": "РАЗБЛОКИРОВАН ✓",
    "locked":   "Заблокирован",
    "unknown":  "Неизвестно",
}

_BL_STATUS_HINT = {
    "unlocked": " (custom recovery, root доступны)",
    "locked":   " (только стоковые прошивки)",
    "unknown":  "",
}


def _draw_menu(monitor: DeviceMonitor) -> None:
    device = monitor.get_device()

    print("─" * _W)
    print("   Bootloader Manager")
    print("─" * _W)

    if device:
        serial, model, bl = device
        bl_label = _BL_STATUS_LABEL.get(bl, bl)
        bl_hint  = _BL_STATUS_HINT.get(bl, "")
        print(f"   Устройство : {model}  [{serial}]")
        print(f"   Загрузчик  : {bl_label}{bl_hint}")
    elif monitor.has_adb():
        print("   Устройство в adb — переведите в Bootloader:")
        print("   adb reboot bootloader")
    else:
        print("   Устройство не найдено.")
        print("   Переведите устройство в Bootloader / fastboot.")

    print("─" * _W)

    if device:
        _, _, bl = device
        if bl == "unlocked":
            print("   1  —  Разблокировать загрузчик  [уже разблокирован]")
        else:
            print("   1  —  Разблокировать загрузчик")
        if bl == "locked":
            print("   2  —  Заблокировать загрузчик   [уже заблокирован]")
        else:
            print("   2  —  Заблокировать загрузчик")
        print("   3  —  Fastboot Info")
    else:
        print("   1  —  Разблокировать загрузчик [нет устройства]")
        print("   2  —  Заблокировать загрузчик  [нет устройства]")
        print("   3  —  Fastboot Info             [нет устройства]")

    print("   0  —  Выход")
    print("─" * _W)


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

def pause() -> None:
    try:
        input("\n  Нажмите Enter, чтобы закрыть окно...")
    except (EOFError, KeyboardInterrupt):
        pass


def main() -> int:
    if not _tools_available():
        missing = [p for p in [ADB, FASTBOOT] if not Path(p).is_file()]
        print("Не найдены файлы:")
        for m in missing:
            print(f"  {m}")
        print("Сначала запустите скрипт установки platform-tools.")
        pause()
        return 1

    monitor = DeviceMonitor()
    monitor.start()

    # Ждём первого опроса
    time.sleep(POLL_INTERVAL * 0.9)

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

            # — — — обработка — — —

            if choice == "0":
                print("\n  Выход.")
                return 0

            device = monitor.get_device()

            if choice in ("1", "2", "3") and not device:
                clear_screen()
                if monitor.has_adb():
                    print("\n  Устройство в adb-режиме.")
                    print("  Переведите его в Bootloader командой:")
                    print("    adb reboot bootloader")
                else:
                    print("\n  Устройство не найдено.")
                    print("  Переведите устройство в Bootloader / fastboot.")
                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    return 0
                continue

            if device:
                serial, model, bl = device

                if choice == "1":
                    clear_screen()
                    op_unlock(serial, model)
                    time.sleep(1.5)
                    monitor.force_refresh()

                elif choice == "2":
                    clear_screen()
                    op_lock(serial, model)
                    time.sleep(1.5)
                    monitor.force_refresh()

                elif choice == "3":
                    clear_screen()
                    op_fastboot_info(serial, model)

                else:
                    clear_screen()
                    print(f"\n  Неизвестная команда: «{choice}».")
                    print("  Введите 1, 2, 3 или 0.")

                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    return 0

            elif choice not in ("",):
                clear_screen()
                print(f"\n  Неизвестная команда: «{choice}».")
                print("  Введите 1, 2, 3, 4 или 0.")
                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    return 0

    except KeyboardInterrupt:
        print("\n  Выход.")
        return 0

    finally:
        monitor.stop()


if __name__ == "__main__":
    sys.exit(main())
