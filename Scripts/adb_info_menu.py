#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_info_menu.py — интерактивное меню быстрых shell-команд.

Показывает информацию об устройстве без необходимости знать adb-команды:
батарея, память, процессы, сеть, дисплей, система.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path


# ─────────────────────────────────────────────────────────────────────────────
#  Настройки
# ─────────────────────────────────────────────────────────────────────────────

_DEFAULT_ADB_PATH = r"C:\platform-tools\adb.exe"
ADB = "adb"


def _check_adb():
    global ADB
    try:
        subprocess.run(["adb", "version"], capture_output=True)
    except (subprocess.SubprocessError, OSError):
        if Path(_DEFAULT_ADB_PATH).is_file():
            ADB = _DEFAULT_ADB_PATH
        else:
            ADB = "adb"


_check_adb()

POLL_INTERVAL = 1.5


# ─────────────────────────────────────────────────────────────────────────────
#  Утилиты
# ─────────────────────────────────────────────────────────────────────────────

def clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _run(cmd: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.SubprocessError, OSError):
        return None


def _shell(serial: str, command: str, timeout: float = 8.0) -> str:
    r = _run([ADB, "-s", serial, "shell", command], timeout=timeout)
    return r.stdout.strip() if r else ""


def _tool_available() -> bool:
    if Path(ADB).is_file():
        return True
    try:
        r = subprocess.run([ADB, "version"], capture_output=True)
        return r.returncode == 0
    except Exception:
        return False


# ─────────────────────────────────────────────────────────────────────────────
#  Опрос устройств
# ─────────────────────────────────────────────────────────────────────────────

def _list_devices() -> list[tuple[str, str]]:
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
    return r.stdout.strip() if r and r.returncode == 0 else ""


def _wait_for_device() -> str | None:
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
            time.sleep(POLL_INTERVAL)
        except KeyboardInterrupt:
            return None


# ─────────────────────────────────────────────────────────────────────────────
#  Фоновый монитор
# ─────────────────────────────────────────────────────────────────────────────

class DeviceMonitor:
    def __init__(self, serial: str) -> None:
        self._serial  = serial
        self._lock    = threading.Lock()
        self._state   : str = "device"
        self._stop    = threading.Event()
        self.changed  = threading.Event()
        self._thread  = threading.Thread(
            target=self._loop, daemon=True, name="DeviceMonitor"
        )

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def is_connected(self) -> bool:
        with self._lock:
            return self._state == "device"

    def _loop(self) -> None:
        while not self._stop.is_set():
            devices = {s: st for s, st in _list_devices()}
            new_state = devices.get(self._serial, "disconnected")
            with self._lock:
                if new_state != self._state:
                    self._state = new_state
                    self.changed.set()
            self._stop.wait(POLL_INTERVAL)


# ─────────────────────────────────────────────────────────────────────────────
#  Информационные блоки
# ─────────────────────────────────────────────────────────────────────────────

_W = 50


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


# ── Батарея ──────────────────────────────────────────────────────────────────

def _battery_bar(level: int) -> str:
    filled = round(level / 10)
    bar    = "█" * filled + "░" * (10 - filled)
    return f"[{bar}] {level}%"


def show_battery(serial: str) -> None:
    _header("Батарея")
    raw = _shell(serial, "dumpsys battery")
    if not raw:
        print("   Не удалось получить данные.")
        return

    def _get(key: str) -> str:
        m = re.search(rf"{key}:\s*(.+)", raw, re.IGNORECASE)
        return m.group(1).strip() if m else "—"

    level_str = _get("level")
    try:
        level = int(level_str)
        bar   = _battery_bar(level)
    except ValueError:
        bar = level_str

    status_map = {"1": "Неизвестно", "2": "Заряжается", "3": "Разряжается",
                  "4": "Не заряжается", "5": "Заряжен"}
    health_map = {"1": "Неизвестно", "2": "Хорошее", "3": "Перегрев",
                  "4": "Мёртвый", "5": "Хорошее", "6": "Неизвестная ошибка",
                  "7": "Холодный"}

    status = status_map.get(_get("status"), _get("status"))
    health = health_map.get(_get("health"), _get("health"))
    temp_raw = _get("temperature")
    try:
        temp = f"{int(temp_raw) / 10:.1f} °C"
    except ValueError:
        temp = temp_raw

    plugged_map = {"0": "нет", "1": "AC", "2": "USB", "4": "Беспроводная зарядка"}
    plugged = plugged_map.get(_get("plugged"), _get("plugged"))

    _row("Уровень заряда:", bar)
    _row("Статус:", status)
    _row("Подключено к зарядке:", plugged)
    _row("Температура батареи:", temp)
    _row("Состояние батареи:", health)
    _row("Напряжение:", f"{_get('voltage')} мВ")
    _row("Технология:", _get("technology"))
    _sep()


# ─────────────────────────────────────────────────────────────────────────────
#  Память — вспомогательные функции
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_bytes(n: int) -> str:
    """Форматирует байты в читаемый вид."""
    if n >= 1 << 30:
        return f"{n / (1 << 30):.1f} ГБ"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} МБ"
    if n >= 1 << 10:
        return f"{n / (1 << 10):.1f} КБ"
    return f"{n} Б"


def _fmt_kb(kb: int) -> str:
    """Форматирует килобайты в читаемый вид."""
    return _fmt_bytes(kb * 1024)


def _bar(used: int, total: int, width: int = 20) -> str:
    """Рисует ASCII-бар заполненности."""
    if total <= 0:
        return "[" + "?" * width + "]"
    ratio = max(0.0, min(1.0, used / total))
    filled = round(ratio * width)
    pct = round(ratio * 100)
    return f"[{'█' * filled}{'░' * (width - filled)}] {pct}%"


# ── Парсер df ────────────────────────────────────────────────────────────────

def _parse_df_output(raw: str) -> list[dict]:
    """
    Парсит вывод `df` с Android-устройств.

    Поддерживает три формата:
      1) toybox/Android 6+  (с заголовком, размеры в байтах или K/M/G-суффиксах)
         Filesystem      Size  Used  Avail Use% Mounted on
         /dev/block/...  55G   20G   35G   37%  /data

      2) BusyBox           (с заголовком, поля в 1K-блоках)
         Filesystem           1K-blocks  Used Available Use% Mounted on
         /dev/block/...        55555555  20000  35555555  37% /data

      3) Без заголовка     (старый toybox, значения в K/M/G или байтах)
         /dev/block/... 55G 20G 35G 37% /data
    """
    results: list[dict] = []

    def _to_bytes(s: str) -> int | None:
        """Конвертирует строку типа '20G', '512M', '1024K', '123456' в байты."""
        s = s.strip()
        if not s or s in ("-", "—", "N/A"):
            return None
        mul = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
        if s[-1].upper() in mul:
            try:
                return int(float(s[:-1]) * mul[s[-1].upper()])
            except ValueError:
                return None
        try:
            val = int(s)
            # Эвристика: если число слишком маленькое для байт (< 1000),
            # но больше нуля — скорее всего это блоки по 512 или 1K-блоки;
            # при отсутствии заголовка считаем их байтами как есть.
            return val
        except ValueError:
            return None

    lines = [l.rstrip() for l in raw.splitlines() if l.strip()]
    if not lines:
        return results

    # Определяем наличие заголовка
    has_header = bool(re.match(r"(?i)filesystem", lines[0]))
    data_lines = lines[1:] if has_header else lines

    # Определяем тип заголовка: 1K-блоки или нет
    is_1k = has_header and bool(re.search(r"1[Kk]", lines[0]))

    seen: set[tuple] = set()

    for line in data_lines:
        # Склеиваем многострочные записи (df иногда переносит длинный Filesystem)
        parts = line.split()

        # Форматы:
        #   [fs, size, used, avail, use%, mount]   — 6 колонок
        #   [fs, size, used, avail, use%]           — 5 колонок (без mount)
        if len(parts) < 5:
            continue

        # use% может быть в разных позициях — ищем по маске NN%
        pct_idx = None
        for i, p in enumerate(parts):
            if re.match(r"\d+%$", p):
                pct_idx = i
                break

        if pct_idx is None or pct_idx < 3:
            continue

        fs    = parts[0]
        mount = parts[pct_idx + 1] if pct_idx + 1 < len(parts) else ""

        raw_size  = parts[pct_idx - 3]
        raw_used  = parts[pct_idx - 2]
        raw_avail = parts[pct_idx - 1]
        pct_str   = parts[pct_idx].rstrip("%")

        size_b  = _to_bytes(raw_size)
        used_b  = _to_bytes(raw_used)
        avail_b = _to_bytes(raw_avail)

        # Если заголовок говорит "1K-blocks", конвертируем из KB → bytes
        if is_1k:
            if size_b  is not None: size_b  *= 1024
            if used_b  is not None: used_b  *= 1024
            if avail_b is not None: avail_b *= 1024

        # Дедупликация по (size, used) — симлинки /sdcard → /data/media
        dedup_key = (size_b, used_b)
        if dedup_key in seen and size_b is not None:
            continue
        seen.add(dedup_key)

        try:
            pct_val = int(pct_str)
        except ValueError:
            pct_val = 0

        results.append({
            "fs":    fs,
            "mount": mount,
            "size":  size_b,
            "used":  used_b,
            "avail": avail_b,
            "pct":   pct_val,
        })

    return results


# ── Метки разделов ───────────────────────────────────────────────────────────

_MOUNT_LABELS: list[tuple[str, str]] = [
    ("/data",            "Внутренняя память"),
    ("/storage/emulated","Медиа (emulated)"),
    ("/sdcard",          "Медиа (sdcard)"),
    ("/mnt/sdcard",      "Медиа (sdcard)"),
    ("/storage/sd",      "SD-карта"),
    ("/mnt/media_rw/sd", "SD-карта"),
    ("/system",          "Системный раздел"),
    ("/cache",           "Кеш-раздел"),
    ("/vendor",          "Vendor"),
    ("/product",         "Product"),
    ("/odm",             "ODM"),
]


def _mount_label(mount: str) -> str:
    for prefix, label in _MOUNT_LABELS:
        if mount.startswith(prefix):
            return label
    return mount or "Раздел"


# ── Фолбэк: dumpsys diskstats ────────────────────────────────────────────────

def _diskstats_fallback(serial: str) -> list[dict]:
    """
    Читает dumpsys diskstats — работает на всех Android 4.4+.
    Возвращает список словарей в том же формате что _parse_df_output.
    """
    raw = _shell(serial, "dumpsys diskstats", timeout=10)
    results = []
    if not raw:
        return results

    # Строки вида:
    #   Data-Free: 35000000K / 55000000K or whatever
    #   Cache-Free: ...
    #   System-Free: ...
    # или более новый формат:
    #   Package cache: 12345 bytes
    #   Data-Free: 35,000,000K / 55,000,000K
    for line in raw.splitlines():
        line = line.strip()
        m = re.match(
            r"(Data|Cache|System)-Free:\s*([\d,]+)K\s*/\s*([\d,]+)K",
            line, re.IGNORECASE,
        )
        if m:
            label_key = m.group(1).lower()
            avail_kb  = int(m.group(2).replace(",", ""))
            total_kb  = int(m.group(3).replace(",", ""))
            used_kb   = total_kb - avail_kb
            label_map = {
                "data":   "/data",
                "cache":  "/cache",
                "system": "/system",
            }
            results.append({
                "fs":    "diskstats",
                "mount": label_map.get(label_key, label_key),
                "size":  total_kb * 1024,
                "used":  used_kb  * 1024,
                "avail": avail_kb * 1024,
                "pct":   round(used_kb / total_kb * 100) if total_kb else 0,
            })

    return results


# ── Главная функция блока памяти ─────────────────────────────────────────────

def show_memory(serial: str) -> None:
    _header("Память")

    # ══════════════════════════════════════════════
    #  RAM — /proc/meminfo (надёжнее всего)
    # ══════════════════════════════════════════════
    _subsection("RAM")

    raw_mem = _shell(serial, "cat /proc/meminfo")
    if raw_mem:
        def _memval(key: str) -> int | None:
            m = re.search(rf"^{key}:\s+(\d+)\s*kB", raw_mem, re.MULTILINE | re.IGNORECASE)
            return int(m.group(1)) * 1024 if m else None

        total_b = _memval("MemTotal")
        avail_b = _memval("MemAvailable")
        free_b  = _memval("MemFree")
        buf_b   = _memval("Buffers")
        cache_b = _memval("Cached")
        swap_total_b = _memval("SwapTotal")
        swap_free_b  = _memval("SwapFree")

        if total_b:
            used_b = total_b - (avail_b or free_b or 0)
            _row("Всего RAM:",     _fmt_bytes(total_b))
            _row("Используется:",  f"{_fmt_bytes(used_b)}  {_bar(used_b, total_b)}")
            if avail_b is not None:
                _row("Доступно:",  _fmt_bytes(avail_b))
            if free_b is not None:
                _row("Свободно:",  _fmt_bytes(free_b))
            if buf_b is not None:
                _row("Буферы:",    _fmt_bytes(buf_b))
            if cache_b is not None:
                _row("Кеш:",       _fmt_bytes(cache_b))

            # Swap (если есть)
            if swap_total_b and swap_total_b > 0:
                print()
                print("   [ Swap ]")
                print("   " + "─" * 44)
                swap_used_b = swap_total_b - (swap_free_b or 0)
                _row("Всего Swap:",    _fmt_bytes(swap_total_b))
                _row("Используется:",  f"{_fmt_bytes(swap_used_b)}  {_bar(swap_used_b, swap_total_b)}")
                _row("Свободно:",      _fmt_bytes(swap_free_b or 0))
        else:
            print("   Не удалось получить данные RAM.")
    else:
        print("   Не удалось получить данные RAM.")

    # ══════════════════════════════════════════════
    #  Хранилище
    # ══════════════════════════════════════════════
    _subsection("Хранилище")

    storage_rows: list[dict] = []

    # ── Попытка 1: df без флагов (Android toybox, выдаёт суффиксы K/M/G) ──
    raw_df = _shell(serial, "df /data /sdcard 2>/dev/null", timeout=10)
    if raw_df:
        storage_rows = _parse_df_output(raw_df)

    # ── Попытка 2: df -h (human-readable, тоже toybox) ──
    if not storage_rows:
        raw_df = _shell(serial, "df -h /data /sdcard 2>/dev/null", timeout=10)
        if raw_df:
            storage_rows = _parse_df_output(raw_df)

    # ── Попытка 3: df -k (BusyBox / старый Android, килобайты) ──
    if not storage_rows:
        raw_df = _shell(serial, "df -k /data /sdcard 2>/dev/null", timeout=10)
        if raw_df:
            storage_rows = _parse_df_output(raw_df)

    # ── Попытка 4: df без пути — весь df и фильтруем нужные mount-точки ──
    if not storage_rows:
        raw_df = _shell(serial, "df 2>/dev/null", timeout=12)
        if raw_df:
            all_rows = _parse_df_output(raw_df)
            # Берём только «интересные» разделы
            _WANT = ("/data", "/storage", "/sdcard", "/mnt/sdcard",
                     "/system", "/cache", "/vendor")
            storage_rows = [
                r for r in all_rows
                if any(r["mount"].startswith(w) for w in _WANT)
            ]

    # ── Попытка 5: dumpsys diskstats (фолбэк на любом Android) ──
    if not storage_rows:
        storage_rows = _diskstats_fallback(serial)

    if storage_rows:
        for row in storage_rows:
            label   = _mount_label(row["mount"])
            size_b  = row["size"]
            used_b  = row["used"]
            avail_b = row["avail"]
            pct     = row["pct"]

            if size_b and used_b is not None:
                bar = _bar(used_b, size_b)
                _row(
                    f"{label}:",
                    f"{_fmt_bytes(used_b)} / {_fmt_bytes(size_b)}  {bar}"
                )
                if avail_b is not None:
                    _row("  Свободно:", _fmt_bytes(avail_b))
            elif size_b:
                _row(f"{label}:", f"Всего {_fmt_bytes(size_b)}")
            else:
                _row(f"{label}:", "—")
    else:
        print("   Не удалось получить данные о хранилище.")
        print("   (устройство может не поддерживать df/diskstats)")

    _sep()


# ── Система ──────────────────────────────────────────────────────────────────

def show_system(serial: str) -> None:
    _header("Система")

    props = {
        "ro.product.model":        "Модель",
        "ro.product.brand":        "Бренд",
        "ro.product.device":       "Устройство (codename)",
        "ro.build.version.release":"Android",
        "ro.build.version.sdk":    "SDK",
        "ro.build.id":             "Build ID",
        "ro.build.version.security_patch": "Патч безопасности",
        "ro.product.cpu.abi":      "Архитектура",
        "ro.hardware":             "Железо",
        "ro.boot.serialno":        "Серийник",
    }

    raw = _shell(serial, "getprop")
    for prop, label in props.items():
        m = re.search(rf"\[{re.escape(prop)}\]:\s*\[(.+?)\]", raw)
        val = m.group(1) if m else "—"
        _row(f"{label}:", val)

    uptime_raw = _shell(serial, "cat /proc/uptime")
    if uptime_raw:
        try:
            secs  = float(uptime_raw.split()[0])
            hours = int(secs // 3600)
            mins  = int((secs % 3600) // 60)
            _row("Uptime:", f"{hours} ч  {mins} мин")
        except (ValueError, IndexError):
            pass

    _sep()


# ── Процессы ─────────────────────────────────────────────────────────────────

def show_processes(serial: str) -> None:
    _header("Топ процессов по CPU")
    raw = _shell(serial, "top -b -n 1 -m 15 2>/dev/null || top -n 1 -m 15", timeout=12)
    if not raw:
        print("   Не удалось получить данные.")
        _sep()
        return

    lines = raw.splitlines()
    header_idx = next((i for i, l in enumerate(lines)
                       if "PID" in l and "CMD" in l), None)
    if header_idx is not None:
        print(f"   {'PID':<8} {'CPU%':<7} {'MEM%':<7} {'Процесс'}")
        print("   " + "─" * 44)
        for line in lines[header_idx + 1: header_idx + 16]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) >= 9:
                pid  = parts[0]
                cpu  = parts[8] if len(parts) > 8 else "?"
                mem  = parts[9] if len(parts) > 9 else "?"
                name = parts[-1]
                print(f"   {pid:<8} {cpu:<7} {mem:<7} {name}")
    else:
        for line in lines[:20]:
            print(f"   {line}")
    _sep()


# ── Сеть ─────────────────────────────────────────────────────────────────────

def show_network(serial: str) -> None:
    _header("Сеть")

    wifi_raw = _shell(serial, "dumpsys wifi | grep -E 'mWifiInfo|SSID|freq|rssi|linkSpeed'")
    if wifi_raw:
        print()
        print("   [ Wi-Fi ]")
        print("   " + "─" * 44)
        ssid  = re.search(r'SSID:\s*(.+?)(?:,|$)', wifi_raw)
        freq  = re.search(r'freq=(\d+)', wifi_raw)
        rssi  = re.search(r'rssi=(-?\d+)', wifi_raw)
        speed = re.search(r'linkSpeed=(\d+)', wifi_raw)
        _row("SSID:", ssid.group(1).strip() if ssid else "—")
        if freq:
            ghz = "5 ГГц" if int(freq.group(1)) > 4000 else "2.4 ГГц"
            _row("Частота:", f"{freq.group(1)} МГц  ({ghz})")
        _row("Сигнал (RSSI):", f"{rssi.group(1)} dBm" if rssi else "—")
        _row("Скорость линка:", f"{speed.group(1)} Мбит/с" if speed else "—")

    ip_raw = _shell(serial, "ip addr show")
    if ip_raw:
        print()
        print("   [ IP-адреса ]")
        print("   " + "─" * 44)
        for m in re.finditer(r"inet\s+([\d.]+)/\d+.*?(?:wlan\d|eth\d|rmnet\S*)", ip_raw, re.DOTALL):
            iface_m = re.search(r"(wlan\d|eth\d|rmnet\S*)", m.group(0))
            iface   = iface_m.group(1) if iface_m else "?"
            _row(f"{iface}:", m.group(1))

    dns1 = _shell(serial, "getprop net.dns1")
    dns2 = _shell(serial, "getprop net.dns2")
    if dns1 or dns2:
        print()
        print("   [ DNS ]")
        print("   " + "─" * 44)
        if dns1:
            _row("DNS 1:", dns1)
        if dns2:
            _row("DNS 2:", dns2)

    _sep()


# ── Дисплей ──────────────────────────────────────────────────────────────────

def show_display(serial: str) -> None:
    _header("Дисплей")

    wm = _shell(serial, "wm size && wm density")
    if wm:
        print()
        print("   [ Разрешение ]")
        print("   " + "─" * 44)
        for line in wm.splitlines():
            line = line.strip()
            if "Physical size" in line:
                _row("Разрешение (физ.):", line.split(":")[-1].strip())
            elif "Override size" in line:
                _row("Разрешение (override):", line.split(":")[-1].strip())
            elif "Physical density" in line:
                _row("Плотность (физ.):", line.split(":")[-1].strip() + " dpi")
            elif "Override density" in line:
                _row("Плотность (override):", line.split(":")[-1].strip() + " dpi")

    print()
    print("   [ Частота обновления ]")
    print("   " + "─" * 44)

    fps_found = False

    fps_raw = _shell(serial, "dumpsys display | grep -iE 'refreshRate|mRefreshRate|fps'")
    if fps_raw:
        m = re.search(r"(?:mRefreshRate|refreshRate)[=:\s]+([\d.]+)", fps_raw, re.IGNORECASE)
        if m:
            hz = float(m.group(1))
            _row("Текущая частота:", f"{hz:.0f} Гц")
            fps_found = True

        modes = re.findall(r"fps=([\d.]+)", fps_raw)
        if not modes:
            modes = re.findall(r"refreshRate=([\d.]+)", fps_raw)
        unique = sorted(set(round(float(f)) for f in modes), reverse=True)
        if len(unique) > 1:
            _row("Поддерживаемые:", "  ".join(f"{hz} Гц" for hz in unique))

    if not fps_found:
        sf_raw = _shell(serial, "dumpsys SurfaceFlinger | grep -iE 'fps|refresh'")
        if sf_raw:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:fps|Hz)", sf_raw, re.IGNORECASE)
            if m:
                hz = float(m.group(1))
                _row("Текущая частота:", f"{hz:.0f} Гц")
                fps_found = True

    if not fps_found:
        _row("Частота обновления:", "— (не удалось определить)")

    print()
    print("   [ Яркость ]")
    print("   " + "─" * 44)

    brightness      = _shell(serial, "settings get system screen_brightness")
    brightness_mode = _shell(serial, "settings get system screen_brightness_mode")
    if brightness:
        try:
            pct = round(int(brightness) / 255 * 100)
            _row("Яркость:", f"{brightness}/255  ({pct}%)")
        except ValueError:
            _row("Яркость:", brightness)
    if brightness_mode:
        mode_label = "Авто" if brightness_mode == "1" else "Ручная"
        _row("Режим яркости:", mode_label)

    _sep()


# ── Установленные пакеты ──────────────────────────────────────────────────────

def show_packages(serial: str) -> None:
    _header("Установленные пакеты")

    print()
    print("  Что показать?")
    print("  1  —  Все сторонние приложения")
    print("  2  —  Системные приложения")
    print("  3  —  Поиск по имени пакета")
    print()

    try:
        choice = input("  Выбор: ").strip()
    except (EOFError, KeyboardInterrupt):
        return

    if choice == "1":
        raw   = _shell(serial, "pm list packages -3", timeout=15)
        title = "Сторонние приложения"
    elif choice == "2":
        raw   = _shell(serial, "pm list packages -s", timeout=15)
        title = "Системные приложения"
    elif choice == "3":
        try:
            query = input("  Введите часть имени пакета: ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        raw   = _shell(serial, f"pm list packages | grep -i {query}", timeout=15)
        title = f"Пакеты с «{query}»"
    else:
        return

    if not raw:
        print("   Ничего не найдено.")
        _sep()
        return

    packages = []
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("package:"):
            packages.append(line[8:])

    print()
    print(f"   {title}  ({len(packages)} шт.):")
    print("   " + "─" * 44)
    for pkg in sorted(packages):
        print(f"   {pkg}")
    _sep()


# ─────────────────────────────────────────────────────────────────────────────
#  Главное меню
# ─────────────────────────────────────────────────────────────────────────────

_MENU_ITEMS = [
    ("1", "Батарея"),
    ("2", "Память (RAM + хранилище)"),
    ("3", "Система (версия, железо, uptime)"),
    ("4", "Процессы (топ по CPU)"),
    ("5", "Сеть (Wi-Fi, IP, DNS)"),
    ("6", "Дисплей (разрешение, частота, яркость)"),
    ("7", "Установленные пакеты"),
    ("0", "Выход"),
]

_ACTIONS = {
    "1": show_battery,
    "2": show_memory,
    "3": show_system,
    "4": show_processes,
    "5": show_network,
    "6": show_display,
    "7": show_packages,
}

_MW = 44


def _draw_menu(serial: str, model: str) -> None:
    label = f"{model}  [{serial}]" if model else serial
    print("─" * _MW)
    print("   ADB Info Menu")
    print("─" * _MW)
    print(f"   Устройство: {label}")
    print("─" * _MW)
    for key, desc in _MENU_ITEMS:
        print(f"   {key}  —  {desc}")
    print("─" * _MW)


# ─────────────────────────────────────────────────────────────────────────────
#  Точка входа
# ─────────────────────────────────────────────────────────────────────────────

def main() -> int:
    if not _tool_available():
        print(f"  adb не найден.")
        print(f"  Проверьте наличие {ADB} или добавьте adb в PATH.")
        try:
            input("\n  Нажмите Enter для выхода...")
        except (EOFError, KeyboardInterrupt):
            pass
        return 1

    clear_screen()
    print("─" * _MW)
    print("   ADB Info Menu")
    print("─" * _MW)

    serial = _wait_for_device()
    if serial is None:
        print("\n  Выход.")
        return 0

    model   = _get_model(serial)
    monitor = DeviceMonitor(serial)
    monitor.start()

    try:
        while True:
            monitor.changed.clear()
            clear_screen()
            _draw_menu(serial, model)

            try:
                choice = input("  Выбор: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\n  Выход.")
                return 0

            if choice == "0":
                print("\n  Выход.")
                return 0

            if not monitor.is_connected():
                clear_screen()
                print("\n  Устройство отключено.")
                try:
                    input("  Нажмите Enter для выхода...")
                except (EOFError, KeyboardInterrupt):
                    pass
                return 0

            action = _ACTIONS.get(choice)
            if action:
                clear_screen()
                action(serial)
                try:
                    input("\n  Нажмите Enter, чтобы вернуться в меню...")
                except (EOFError, KeyboardInterrupt):
                    print("\n  Выход.")
                    return 0
            elif choice == "":
                continue
            else:
                clear_screen()
                print(f"\n  Неизвестная команда: «{choice}».")
                print("  Введите число от 0 до 7.")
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
