#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
adb_root.py — копирование (дамп) разделов Android-устройства.

Работает через:
  • Root: Magisk / KernelSU / APatch / SuperSU (su)
  • Custom Recovery: TWRP / OrangeFox (adb shell уже root)
  • adb root (debug-сборки)

Создаёт сырые образы разделов (.img), отчёт dump_info.txt / dump_info.json.
Чтение разделов не изменяет устройство.

Платформа: Windows 10/11, Python 3.8+
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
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

DUMP_ROOT = Path.home() / "Desktop" / "Phone_Dumps"
CHUNK = 1 << 20  # 1 МБ

# Какие разделы отмечать в меню по умолчанию (небольшие и важные).
_PRESELECT = {
    "boot", "init_boot", "recovery", "vendor_boot",
    "vbmeta", "vbmeta_system", "vbmeta_vendor", "dtbo",
}

# Разделы, для которых имеет смысл подсказка fastboot flash.
_FLASHABLE = {
    "boot", "init_boot", "recovery", "vendor_boot",
    "vbmeta", "vbmeta_system", "vbmeta_vendor", "dtbo",
    "modem", "super",
}

# Пакеты менеджеров root-прав (для подсказок, когда root ещё не выдан).
_MANAGER_PACKAGES = [
    ("me.weishu.kernelsu", "KernelSU"),
    ("com.rifsxd.ksunext", "KernelSU Next"),
    ("com.sukisu.ultra", "SukiSU Ultra"),
    ("me.bmax.apatch", "APatch"),
    ("com.topjohnwu.magisk", "Magisk"),
    ("io.github.vvb2060.magisk", "Magisk Alpha"),
    ("io.github.huskydg.magisk", "Magisk Kitsune"),
    ("eu.chainfire.supersu", "SuperSU"),
]


# ─────────────────────────────────────────────────────────────────────────────
#  Стиль консоли (как в adb_backup.py / adb_info_menu.py)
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


def _progress_bar(cur: int, total: int, width: int = 18) -> str:
    if total <= 0:
        return "[" + "?" * width + "]"
    filled = min(width, max(0, round(cur / total * width)))
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def fmt_size(b: Optional[int]) -> str:
    if b is None:
        return "?"
    if b == 0:
        return "0 Б"
    if b >= 1 << 30:
        return f"{b / (1 << 30):.1f} ГБ"
    if b >= 1 << 20:
        return f"{b / (1 << 20):.1f} МБ"
    if b >= 1 << 10:
        return f"{b / (1 << 10):.1f} КБ"
    return f"{b} Б"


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


def _run(cmd: list, timeout: float = 10.0, **kw) -> Optional[subprocess.CompletedProcess]:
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
    return (r.stdout or "").strip() if r else ""


def adb_available() -> bool:
    if Path(ADB).is_file():
        return True
    r = _run([ADB, "version"], timeout=4)
    return r is not None and r.returncode == 0


def list_devices() -> list:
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


def _parse_getprop(raw: str) -> dict:
    props = {}
    for line in raw.splitlines():
        m = re.match(r"\[([^\]]+)\]: \[(.*)\]", line.strip())
        if m:
            props[m.group(1)] = m.group(2)
    return props


def get_device_info(serial: str) -> dict:
    props = _parse_getprop(_shell(serial, "getprop", timeout=20))
    slot = props.get("ro.boot.slot_suffix", "")
    if not slot and props.get("ro.boot.slot"):
        slot = "_" + props["ro.boot.slot"]
    return {
        "brand": props.get("ro.product.brand") or props.get("ro.product.manufacturer") or "Unknown",
        "model": props.get("ro.product.model") or props.get("ro.product.device") or "Phone",
        "device": props.get("ro.product.device", ""),
        "android": props.get("ro.build.version.release", "?"),
        "sdk": props.get("ro.build.version.sdk", "?"),
        "serial": props.get("ro.boot.serialno") or props.get("ro.serialno") or serial,
        "slot": slot,
        "build_type": props.get("ro.build.type", ""),
        "twrp": props.get("ro.twrp.version", "") or props.get("ro.orangefox.version", ""),
        "boot_mode": props.get("ro.boot.mode", ""),
        "props": props,
    }


def _safe_name(raw: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", raw).replace(" ", "_").strip("_") or "device"


def strip_slot(name: str) -> str:
    m = re.match(r"^(.*)_([ab])$", name)
    return m.group(1) if m else name


# ─────────────────────────────────────────────────────────────────────────────
#  Root: обнаружение и обёртка команд
# ─────────────────────────────────────────────────────────────────────────────

# Кандидаты su. Формат {q} подставляет команду уже в кавычках для shell.
_ROOT_CANDIDATES = [
    ("su -c", "su -c {q}"),
    ("su 0", "su 0 sh -c {q}"),
    ("su -0", "su -0 sh -c {q}"),
    ("/system/bin/su -c", "/system/bin/su -c {q}"),
    ("/system/xbin/su -c", "/system/xbin/su -c {q}"),
    ("/sbin/su -c", "/sbin/su -c {q}"),
    ("/data/adb/ksu/bin/su -c", "/data/adb/ksu/bin/su -c {q}"),
    ("/data/adb/ap/bin/su -c", "/data/adb/ap/bin/su -c {q}"),
    ("magisk su", "magisk su -c {q}"),
    ("/data/adb/magisk/magisk64 su", "/data/adb/magisk/magisk64 su -c {q}"),
    ("ksud su", "ksud su -c {q}"),
    ("/data/adb/ksu/bin/ksud su", "/data/adb/ksu/bin/ksud su -c {q}"),
]


@dataclass
class RootCtx:
    mode: str = "none"       # "direct" (adb shell уже root) | "su"
    label: str = ""          # как получен root
    fmt: str = ""            # шаблон обёртки для su
    manager: str = "Root"
    manager_version: str = ""
    is_recovery: bool = False

    def wrap(self, cmd: str) -> str:
        if self.mode == "direct":
            return cmd
        return self.fmt.format(q=shlex.quote(cmd))


def _is_root_output(out: str) -> bool:
    for line in out.splitlines():
        s = line.strip()
        if s == "0" or s.startswith("uid=0("):
            return True
    return False


def _is_direct_root(serial: str) -> bool:
    out = _shell(serial, "id -u", timeout=8).strip()
    if out == "0" or out.startswith("uid=0("):
        return True
    out = _shell(serial, "id", timeout=8)
    return "uid=0(" in out


def detect_root(serial: str) -> Optional[RootCtx]:
    """Пробует прямой root и несколько вариантов su. Возвращает RootCtx или None."""
    if _is_direct_root(serial):
        return RootCtx(mode="direct", label="root shell (adbd/recovery)")

    for label, fmt in _ROOT_CANDIDATES:
        out = _shell(serial, fmt.format(q=shlex.quote("id -u")), timeout=15)
        if _is_root_output(out):
            return RootCtx(mode="su", label=label, fmt=fmt)
    return None


def root_shell(ctx: RootCtx, serial: str, cmd: str, timeout: float = 10.0) -> str:
    r = _run([ADB, "-s", serial, "shell", ctx.wrap(cmd)], timeout=timeout)
    return (r.stdout or "").strip() if r else ""


def detect_manager_package(serial: str) -> list:
    """Ищет установленные менеджеры root-прав без root (через pm list packages)."""
    raw = _shell(serial, "pm list packages 2>/dev/null", timeout=20)
    found = []
    for pkg, label in _MANAGER_PACKAGES:
        if ("package:" + pkg) in raw:
            found.append(label)
    return found


def detect_recovery(serial: str, info: dict, ctx: RootCtx) -> bool:
    if info.get("twrp") or info.get("boot_mode") == "recovery":
        return True
    if ctx.mode == "direct":
        out = root_shell(
            ctx, serial,
            "{ [ -e /sbin/recovery ] || [ -e /system/bin/recovery ]; } && echo yes",
            timeout=8,
        )
        if "yes" in out:
            return True
    return False


def detect_manager(ctx: RootCtx, serial: str, info: dict, packages: list) -> tuple:
    """Возвращает (название менеджера, версия)."""
    if ctx.is_recovery:
        return "Custom Recovery", info.get("twrp", "")

    probes = {
        "/data/adb/ksu": "KernelSU",
        "/data/adb/magisk": "Magisk",
        "/data/adb/ap": "APatch",
        "/system/xbin/daemonsu": "SuperSU",
    }
    found = root_shell(
        ctx, serial,
        'for p in /data/adb/ksu /data/adb/magisk /data/adb/ap '
        '/system/xbin/daemonsu; do [ -d "$p" ] && echo "$p"; done',
        timeout=10,
    )
    manager = ""
    for line in found.splitlines():
        path = line.strip()
        if path in probes:
            manager = probes[path]
            break
    if not manager and packages:
        manager = packages[0]
    if not manager:
        manager = "Root shell" if ctx.mode == "direct" else "su"

    version = ""
    if manager.startswith("Magisk"):
        out = root_shell(
            ctx, serial,
            "magisk -V 2>/dev/null || /data/adb/magisk/magisk64 -V 2>/dev/null",
            timeout=10,
        )
    elif "KernelSU" in manager or "SukiSU" in manager:
        out = root_shell(
            ctx, serial,
            "ksud -V 2>/dev/null || /data/adb/ksu/bin/ksud -V 2>/dev/null",
            timeout=10,
        )
    elif manager.startswith("APatch"):
        out = root_shell(ctx, serial, "apd -V 2>/dev/null", timeout=10)
    else:
        out = ""
    if out:
        version = out.splitlines()[0].strip()[:60]
        if "not found" in version.lower() or "inaccessible" in version.lower():
            version = ""
    return manager, version


def try_adb_root(serial: str) -> bool:
    """Пробует перезапустить adbd с root (только debug/userdebug-сборки)."""
    _run([ADB, "-s", serial, "root"], timeout=20)
    time.sleep(1.5)
    _run([ADB, "-s", serial, "wait-for-device"], timeout=20)
    time.sleep(0.5)
    return _is_direct_root(serial)


# ─────────────────────────────────────────────────────────────────────────────
#  Таблица разделов
# ─────────────────────────────────────────────────────────────────────────────

_LIST_PARTITIONS_CMD = (
    'for d in /dev/block/by-name /dev/block/bootdevice/by-name '
    '/dev/block/platform/*/by-name /dev/block/platform/*/*/by-name; do '
    '[ -d "$d" ] || continue; '
    'for f in "$d"/*; do [ -e "$f" ] || continue; '
    'n=${f##*/}; '
    't=$(readlink -f "$f" 2>/dev/null); [ -n "$t" ] || t="$f"; '
    's=$(blockdev --getsize64 "$f" 2>/dev/null); k=""; '
    'if [ -z "$s" ]; then b=${t##*/}; '
    'if [ -r "/sys/class/block/$b/size" ]; then '
    'k=$(cat "/sys/class/block/$b/size" 2>/dev/null); fi; fi; '
    'echo "BN|$n|$s|$k|$f|$t"; done; done; '
    'for f in /dev/block/mapper/*; do [ -e "$f" ] || continue; '
    'n=${f##*/}; case "$n" in userdata|data) continue;; esac; '
    't=$(readlink -f "$f" 2>/dev/null); [ -n "$t" ] || t="$f"; '
    's=$(blockdev --getsize64 "$f" 2>/dev/null); k=""; '
    'if [ -z "$s" ]; then b=${t##*/}; '
    'if [ -r "/sys/class/block/$b/size" ]; then '
    'k=$(cat "/sys/class/block/$b/size" 2>/dev/null); fi; fi; '
    'echo "DM|$n|$s|$k|$f|$t"; done'
)


@dataclass
class Partition:
    name: str
    path: str
    target: str
    size: Optional[int]
    group: str  # "BN" (by-name), "DM" (device-mapper), "CR" (вручную)

    @property
    def io_path(self) -> str:
        return self.target or self.path


def _to_size(size_s: str, sectors_s: str) -> Optional[int]:
    if size_s.isdigit():
        n = int(size_s)
        if n > 0:
            return n
    if sectors_s.isdigit():
        n = int(sectors_s) * 512
        if n > 0:
            return n
    return None


def list_partitions(ctx: RootCtx, serial: str) -> list:
    out = root_shell(ctx, serial, _LIST_PARTITIONS_CMD, timeout=90)
    parts = []
    seen = set()
    for line in out.splitlines():
        fields = line.strip().split("|")
        if len(fields) < 6:
            continue
        kind, name, size_s, sectors_s, path, target = fields[:6]
        name = name.strip()
        if not name:
            continue
        key = target or path
        if key in seen:
            continue
        seen.add(key)
        parts.append(Partition(
            name=name,
            path=path,
            target=target,
            size=_to_size(size_s, sectors_s),
            group=kind if kind in ("BN", "DM") else "BN",
        ))

    order = ["boot", "init_boot", "recovery", "vendor_boot",
             "vbmeta", "vbmeta_system", "vbmeta_vendor", "dtbo", "super"]

    def sort_key(p: Partition):
        base = strip_slot(p.name)
        idx = order.index(base) if base in order else len(order)
        return (0 if p.group == "BN" else 1, idx, p.name.lower())

    parts.sort(key=sort_key)
    return parts


def list_proc_partitions(ctx: RootCtx, serial: str) -> list:
    """Резервный список из /proc/partitions: имена вида mmcblk0p1/sda12."""
    out = root_shell(ctx, serial, "cat /proc/partitions 2>/dev/null", timeout=15)
    parts = []
    for line in out.splitlines():
        fields = line.split()
        if len(fields) < 4 or not fields[1].isdigit() or not fields[2].isdigit():
            continue
        name = fields[3]
        if re.match(r"^(sd[a-z]|mmcblk\d+|nvme\d+n\d+|loop\d+)$", name):
            continue
        size = int(fields[2]) * 1024
        if size <= 0:
            continue
        parts.append(Partition(
            name=name,
            path=f"/dev/block/{name}",
            target=f"/dev/block/{name}",
            size=size,
            group="RAW",
        ))
    parts.sort(key=lambda p: p.name)
    return parts


def measure_path(ctx: RootCtx, serial: str, path: str) -> Optional[Partition]:
    """Проверяет произвольный путь и пытается определить его размер."""
    q = shlex.quote(path)
    exists = root_shell(ctx, serial, f"[ -e {q} ] && echo yes", timeout=8)
    if "yes" not in exists:
        return None

    target = root_shell(ctx, serial, f"readlink -f {q} 2>/dev/null", timeout=8) or path
    size = None
    out = root_shell(ctx, serial, f"blockdev --getsize64 {q} 2>/dev/null", timeout=10)
    if out.strip().isdigit() and int(out.strip()) > 0:
        size = int(out.strip())

    if size is None:
        base = target.rsplit("/", 1)[-1]
        sectors = root_shell(ctx, serial, f"cat /sys/class/block/{shlex.quote(base)}/size 2>/dev/null", timeout=8)
        if sectors.strip().isdigit():
            size = int(sectors.strip()) * 512
    if size is None:
        out = root_shell(ctx, serial, f"stat -Lc %s {q} 2>/dev/null", timeout=8)
        if out.strip().isdigit() and int(out.strip()) > 0:
            size = int(out.strip())

    if "/by-name/" in path:
        name = path.rsplit("/", 1)[-1]
    else:
        name = target.rsplit("/", 1)[-1] or "custom"
    return Partition(name=name, path=path, target=target, size=size, group="CR")


def _measure_device_size(ctx: RootCtx, serial: str, path: str) -> Optional[int]:
    q = shlex.quote(path)
    out = root_shell(ctx, serial, f"blockdev --getsize64 {q} 2>/dev/null", timeout=10)
    if out.strip().isdigit() and int(out.strip()) > 0:
        return int(out.strip())
    target = root_shell(ctx, serial, f"readlink -f {q} 2>/dev/null", timeout=8) or path
    base = target.rsplit("/", 1)[-1]
    sectors = root_shell(ctx, serial, f"cat /sys/class/block/{shlex.quote(base)}/size 2>/dev/null", timeout=8)
    if sectors.strip().isdigit():
        return int(sectors.strip()) * 512
    return None


# ─────────────────────────────────────────────────────────────────────────────
#  Меню выбора разделов
# ─────────────────────────────────────────────────────────────────────────────

def _parse_range(raw: str, max_n: int) -> list:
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


def _is_recommended(p: Partition, slot: str) -> bool:
    if p.group == "CR":
        return True
    base = strip_slot(p.name)
    if base not in _PRESELECT:
        return False
    if p.name == base:
        return True
    if slot and p.name == base + slot:
        return True
    if not slot:
        return True
    return False


def partition_menu(items: list, slot: str, ctx: RootCtx, serial: str) -> list:
    selected = [_is_recommended(p, slot) for p in items]
    page = 0
    PAGE = 15
    notice = ""

    while True:
        _clr()
        print("─" * _MW)
        print("   Выбор разделов для дампа")
        print("─" * _MW)
        print("   [1-N] переключить   [A] всё   [N] пусто")
        print("   [R] рекомендуемые   [P] путь вручную")
        print("   [Enter / 0] подтвердить и продолжить")
        print("─" * _MW)
        if notice:
            print(f"   {notice}")
            print("─" * _MW)

        total_pages = max(1, (len(items) + PAGE - 1) // PAGE)
        page = max(0, min(page, total_pages - 1))
        start = page * PAGE
        end = min(start + PAGE, len(items))

        if not items:
            print()
            print("   Список пуст.")
            print("   Нажмите P и укажите путь к разделу вручную,")
            print("   например /dev/block/by-name/boot")
            print()
        else:
            for idx in range(start, end):
                p = items[idx]
                chk = "[+]" if selected[idx] else "[ ]"
                grp = {"BN": "by-name", "DM": "dynamic", "RAW": "raw", "CR": "custom"}.get(p.group, p.group)
                print(f"   {idx + 1:>3}. {chk}  {p.name[:24]:<24} {fmt_size(p.size):>9}  {grp}")

        print("─" * _MW)
        chosen = [p for i, p in enumerate(items) if selected[i]]
        total = sum(p.size for p in chosen if p.size)
        pager = f"   Страница {page + 1}/{total_pages}" if total_pages > 1 else ""
        print(f"   Выбрано: {len(chosen)} из {len(items)}  (~{fmt_size(total)}){pager}")
        if total_pages > 1:
            print("   [<] предыдущая страница    [>] следующая страница")
        print("─" * _MW)

        try:
            raw = input("   Команда: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return []
        notice = ""

        if raw in ("", "0"):
            break
        elif raw in ("a", "ф"):
            selected = [True] * len(items)
        elif raw in ("n", "т"):
            selected = [False] * len(items)
        elif raw in ("r", "к"):
            selected = [_is_recommended(p, slot) for p in items]
            notice = "Отмечены рекомендуемые разделы."
        elif raw in ("<", "prev") and page > 0:
            page -= 1
        elif raw in (">", "next") and page < total_pages - 1:
            page += 1
        elif raw in ("p", "з"):
            try:
                path = input("   Путь к разделу: ").strip().strip('"')
            except (EOFError, KeyboardInterrupt):
                continue
            if not path.startswith("/"):
                notice = "Путь должен начинаться с /  (например /dev/block/by-name/boot)"
                continue
            part = measure_path(ctx, serial, path)
            if part is None:
                notice = f"Путь не найден: {path}"
                continue
            base_name = part.name
            n = 2
            while any(p.name == part.name for p in items):
                part.name = f"{base_name}_{n}"
                n += 1
            items.append(part)
            selected.append(True)
            page = (len(items) - 1) // PAGE
            notice = f"Добавлено: {part.name}  ({fmt_size(part.size)})"
        else:
            parsed = _parse_range(raw, len(items))
            if parsed:
                for i in parsed:
                    selected[i] = not selected[i]
            else:
                notice = "Неизвестная команда."

    return [items[i] for i, v in enumerate(selected) if v]


# ─────────────────────────────────────────────────────────────────────────────
#  Экраны
# ─────────────────────────────────────────────────────────────────────────────

def screen_warning() -> None:
    _clr()
    _header("Копирование разделов Android")
    _subsection("Что делает скрипт")
    print("   Читает разделы (/dev/block/...) и сохраняет их")
    print("   на ПК в виде сырых образов .img.")
    print("   Устройство не изменяется — только чтение.")
    _subsection("Что нужно")
    print("   Root: Magisk / KernelSU / APatch / SuperSU")
    print("   или Custom Recovery (TWRP / OrangeFox).")
    print("   В recovery доступ к adb уже с root-правами.")
    _subsection("Важно")
    print("   • Нужно столько свободного места, сколько")
    print("     суммарно занимают выбранные разделы.")
    print("   • super может быть больше 8 ГБ.")
    print("   • Не прошивайте образы от другой модели/прошивки.")
    _sep()
    try:
        input("\n   Нажмите Enter для продолжения...")
    except (EOFError, KeyboardInterrupt):
        pass


def screen_device_wait() -> Optional[str]:
    _clr()
    print("─" * _MW)
    print("   Подключение устройства")
    print("─" * _MW)

    while True:
        devs = [(s, st) for s, st in list_devices() if st in ("device", "recovery")]

        if len(devs) == 1:
            print(f"   Устройство найдено: {devs[0][0]}  ({devs[0][1]})")
            print("─" * _MW)
            return devs[0][0]

        if len(devs) > 1:
            print(f"   Найдено {len(devs)} устройств. Выберите:")
            print("─" * _MW)
            for i, (s, st) in enumerate(devs, 1):
                print(f"   {i}  —  [{s}]  ({st})")
            print("─" * _MW)
            try:
                raw = input("   Номер устройства: ").strip()
            except (EOFError, KeyboardInterrupt):
                return None
            if raw.isdigit() and 1 <= int(raw) <= len(devs):
                return devs[int(raw) - 1][0]
            continue

        unauthorized = [s for s, st in list_devices() if st == "unauthorized"]
        if unauthorized:
            print("   Устройство ждёт разрешения отладки.")
            print("   Подтвердите доступ на экране телефона.")
            print("   Ctrl+C — прервать поиск.")
        else:
            print("   Ожидание устройства...  (Ctrl+C — прервать поиск)")
        try:
            time.sleep(1.5)
        except KeyboardInterrupt:
            return None
        _clr()
        print("─" * _MW)
        print("   Подключение устройства")
        print("─" * _MW)


def screen_summary(serial: str, info: dict, ctx: RootCtx) -> None:
    _clr()
    _header("Устройство и доступ")
    _row("Модель:", f"{info['brand']} {info['model']}")
    _row("Android:", f"{info['android']}  (SDK {info['sdk']})")
    _row("Serial:", info["serial"])
    _row("ADB serial:", serial)
    _row("Слот:", info["slot"] or "— (не A/B)")
    _row("Режим root:", f"{ctx.label}")
    version = f"  {ctx.manager_version}" if ctx.manager_version else ""
    _row("Менеджер:", f"{ctx.manager}{version}")
    _row("Recovery:", "да" if ctx.is_recovery else "нет")
    _row("ADB:", ADB)
    _sep()


def screen_root_help(info: dict, packages: list) -> None:
    _clr()
    _header("Root не обнаружен")
    _row("Модель:", f"{info['brand']} {info['model']}")
    if packages:
        _row("Менеджер найден:", ", ".join(packages))
    _subsection("Magisk")
    print("   Откройте Magisk → Суперпользователь и разрешите")
    print("   доступ для Shell / ADB. Затем нажмите R.")
    _subsection("KernelSU / APatch")
    print("   Откройте менеджер → Суперпользователь и разрешите")
    print("   Shell (com.android.shell / UID 2000), если пункт есть.")
    print("   Проверьте в настройках менеджера пункт про root для ADB.")
    print("   В некоторых сборках root для ADB закрыт — тогда")
    print("   используйте Custom Recovery.")
    _subsection("Custom Recovery (TWRP / OrangeFox)")
    print("   Загрузитесь в recovery и запустите скрипт снова:")
    print("   adb shell там уже работает от root.")
    _subsection("Debug-сборка")
    print("   Нажмите A — скрипт попробует выполнить 'adb root'.")
    _sep()


def screen_plan(info: dict, ctx: RootCtx, chosen: list, dest: Path) -> None:
    _clr()
    _header("План копирования")
    _row("Модель:", f"{info['brand']} {info['model']}")
    _row("Режим:", ctx.manager)
    _row("Папка:", str(dest))
    _sep()
    print("   Разделы:")
    for p in chosen:
        print(f"   - {p.name[:26]:<26} {fmt_size(p.size):>10}")
    total = sum(p.size for p in chosen if p.size)
    unknown = any(not p.size for p in chosen)
    _sep()
    print(f"   Итого: {fmt_size(total)}" + ("  (+ неизвестные)" if unknown else ""))
    free = _free_space(dest)
    if free is not None:
        print(f"   Свободно на диске: {fmt_size(free)}")
        if total and free < total + (256 << 20):
            _print_tag("warn", "Свободного места может не хватить!")
    _sep()


def _free_space(path: Path) -> Optional[int]:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(str(p)).free
    except OSError:
        return None


def ask_output_dir(info: dict) -> Path:
    safe = _safe_name(f"{info['brand']}_{info['model']}")
    ts = datetime.now().strftime("%d-%m-%Y_%H-%M")
    default = DUMP_ROOT / f"[{safe}]_[{ts}]"
    print()
    _print_tag("info", "Папка для сохранения:")
    print(f"          {default}")
    try:
        raw = input("   Enter = по умолчанию, или введите путь: ").strip().strip('"')
    except (EOFError, KeyboardInterrupt):
        return default
    if not raw:
        return default
    return Path(raw).expanduser()


# ─────────────────────────────────────────────────────────────────────────────
#  Потоковое копирование раздела на ПК
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class DumpResult:
    name: str
    ok: bool
    method: str = ""
    size: int = 0
    sha256: str = ""
    error: str = ""
    file: str = ""
    dev_path: str = ""


def _clear_progress() -> None:
    sys.stdout.write("\r" + " " * 126 + "\r")
    sys.stdout.flush()


def _fmt_eta(sec: float) -> str:
    sec = int(max(0, sec))
    if sec >= 3600:
        return f"{sec // 3600}ч {sec % 3600 // 60:02d}м"
    if sec >= 60:
        return f"{sec // 60}м {sec % 60:02d}с"
    return f"{sec}с"


def _draw_progress(label: str, done: int, total: Optional[int], started: float) -> None:
    elapsed = max(0.001, time.monotonic() - started)
    speed = done / elapsed
    name = (label[:18]).ljust(18)
    if total:
        pct = min(100.0, done / total * 100)
        eta = max(0, (total - done)) / speed if speed > 0 else 0
        line = (
            f"{name} {_progress_bar(done, total)} {pct:5.1f}%  "
            f"{fmt_size(done)} / {fmt_size(total)}  "
            f"{fmt_size(int(speed))}/с  ETA {_fmt_eta(eta)}"
        )
    else:
        line = f"{name} {fmt_size(done)}  {fmt_size(int(speed))}/с"
    sys.stdout.write("\r   " + line + " " * max(0, 116 - len(line)))
    sys.stdout.flush()


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(CHUNK)
                if not chunk:
                    break
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _stream_to_file(argv: list, local_path: Path, expected: Optional[int], label: str) -> tuple:
    """
    Запускает adb exec-out и пишет stdout в local_path.
    Возвращает (ok, bytes, sha256, error, method).
    """
    local_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = local_path.with_name(local_path.name + ".part")
    try:
        tmp.unlink()
    except OSError:
        pass

    h = hashlib.sha256()
    written = 0
    started = time.monotonic()
    last_ui = 0.0
    last_data = [time.monotonic()]
    stop = threading.Event()
    err_file = tempfile.TemporaryFile()

    try:
        proc = subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=err_file, bufsize=0
        )
    except OSError as exc:
        err_file.close()
        return False, 0, "", str(exc), ""

    def _watchdog() -> None:
        while not stop.wait(1.0):
            if time.monotonic() - last_data[0] > 180:
                try:
                    proc.kill()
                except OSError:
                    pass
                return

    watcher = threading.Thread(target=_watchdog, daemon=True)
    watcher.start()

    try:
        with open(tmp, "wb") as f:
            while True:
                chunk = proc.stdout.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                written += len(chunk)
                last_data[0] = time.monotonic()
                now = time.monotonic()
                if now - last_ui >= 0.1:
                    _draw_progress(label, written, expected, started)
                    last_ui = now
        try:
            rc = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = -1
    except KeyboardInterrupt:
        try:
            proc.kill()
        except OSError:
            pass
        stop.set()
        watcher.join()
        try:
            tmp.unlink()
        except OSError:
            pass
        err_file.close()
        _clear_progress()
        raise
    except Exception:
        try:
            proc.kill()
        except OSError:
            pass
        stop.set()
        watcher.join()
        try:
            tmp.unlink()
        except OSError:
            pass
        err_file.close()
        _clear_progress()
        raise

    stop.set()
    watcher.join()
    try:
        proc.stdout.close()
    except OSError:
        pass
    err_file.seek(0)
    err = err_file.read().decode("utf-8", "replace").strip()
    err_file.close()
    _clear_progress()

    if rc != 0:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, written, "", err or f"adb завершился с кодом {rc}", ""
    if written == 0:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, 0, "", "получено 0 байт", ""
    if expected and written != expected:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, written, "", f"размер не совпал: {fmt_size(written)} вместо {fmt_size(expected)}", ""

    try:
        os.replace(tmp, local_path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        return False, written, "", f"не удалось сохранить файл: {exc}", ""
    return True, written, h.hexdigest(), "", "direct"


def _device_free_kb(ctx: RootCtx, serial: str, directory: str) -> Optional[int]:
    out = root_shell(
        ctx, serial,
        f"df -k {shlex.quote(directory)} 2>/dev/null | tail -n 1",
        timeout=10,
    )
    tokens = out.split()
    if len(tokens) >= 4 and tokens[3].isdigit():
        return int(tokens[3])
    for token in reversed(tokens):
        if token.isdigit():
            return int(token)
    return None


def _device_file_size(ctx: RootCtx, serial: str, path: str) -> Optional[int]:
    q = shlex.quote(path)
    out = root_shell(ctx, serial, f"stat -Lc %s {q} 2>/dev/null", timeout=10)
    if out.strip().isdigit():
        return int(out.strip())
    out = root_shell(ctx, serial, f"ls -l {q} 2>/dev/null", timeout=10)
    tokens = out.split()
    if len(tokens) >= 5 and tokens[4].isdigit():
        return int(tokens[4])
    return None


def _choose_temp_dir(ctx: RootCtx, serial: str, need: Optional[int]) -> str:
    for directory in ("/data/local/tmp", "/sdcard"):
        q = shlex.quote(directory)
        ok = root_shell(
            ctx, serial,
            f"mkdir -p {q} 2>/dev/null && [ -w {q} ] && echo yes",
            timeout=10,
        )
        if "yes" not in ok:
            continue
        free = _device_free_kb(ctx, serial, directory)
        if need is None or free is None or free * 1024 > need + (64 << 20):
            return directory
    return ""


def dump_via_temp(ctx: RootCtx, serial: str, part: Partition,
                  local_path: Path, expected: Optional[int]) -> DumpResult:
    """Запасной путь: dd во временный файл на устройстве, потом загрузка на ПК."""
    tmpdir = _choose_temp_dir(ctx, serial, expected)
    if not tmpdir:
        return DumpResult(
            part.name, False, error="нет места во временных папках устройства",
            dev_path=part.path,
        )

    stamp = datetime.now().strftime("%H%M%S")
    remote = f"{tmpdir}/.adb_root_{_safe_name(part.name)}_{stamp}.img"
    rq = shlex.quote(remote)
    q = shlex.quote(part.io_path)
    timeout = 900
    if expected:
        timeout = max(900, int(expected / (3 << 20)) + 600)

    try:
        with Spinner("dd на устройстве (временный файл)..."):
            out = root_shell(
                ctx, serial,
                f"dd if={q} of={rq} bs=1048576 2>/dev/null && echo __ADB_ROOT_OK__",
                timeout=timeout,
            )
        if "__ADB_ROOT_OK__" not in out:
            return DumpResult(
                part.name, False, error="dd на устройстве не удался",
                dev_path=part.path,
            )
        # Чтобы adb pull (он работает от shell) смог прочитать файл.
        root_shell(ctx, serial, f"chmod 644 {rq} 2>/dev/null", timeout=10)

        got = _device_file_size(ctx, serial, remote)
        if expected and got and got != expected:
            return DumpResult(
                part.name, False,
                error=f"размер временного файла не совпал ({fmt_size(got)} вместо {fmt_size(expected)})",
                dev_path=part.path,
            )

        _print_tag("run", "Загрузка временного файла на ПК...")
        ok, written, sha, err, method = _stream_to_file(
            [ADB, "-s", serial, "exec-out", ctx.wrap(f"cat {rq}")],
            local_path, expected or got, part.name,
        )

        if not ok:
            _print_tag("warn", "Поток не удался, пробую adb pull...")
            try:
                local_path.unlink()
            except OSError:
                pass
            r = _run(
                [ADB, "-s", serial, "pull", remote, str(local_path)],
                timeout=timeout,
            )
            if r and r.returncode == 0 and local_path.exists():
                size = local_path.stat().st_size
                if size > 0 and (not expected or size == expected):
                    ok = True
                    written = size
                    sha = _hash_file(local_path)
                    method = "temp+pull"
                else:
                    ok = False
                    err = f"после pull размер {fmt_size(size)}"
            else:
                ok = False
                err = (r.stderr or r.stdout or "").strip()[:120] if r else "adb pull не удался"

        if not ok:
            try:
                local_path.unlink()
            except OSError:
                pass
            return DumpResult(
                part.name, False, error=err or "не удалось скачать временный файл",
                dev_path=part.path,
            )
        if method == "direct":
            method = "temp+exec"
        return DumpResult(
            part.name, True, method=method or "temp", size=written,
            sha256=sha, file=local_path.name, dev_path=part.path,
        )
    finally:
        root_shell(ctx, serial, f"rm -f {rq}", timeout=20)


def dump_partition(ctx: RootCtx, serial: str, part: Partition, dest: Path) -> DumpResult:
    local = dest / f"{_safe_name(part.name)}.img"
    if local.exists():
        local = dest / f"{_safe_name(part.name)}_{datetime.now().strftime('%H%M%S')}.img"

    expected = part.size
    if expected is None:
        expected = _measure_device_size(ctx, serial, part.io_path)

    q = shlex.quote(part.io_path)

    # Проверка чтения: root может быть, а SELinux/узел — нет.
    test = root_shell(
        ctx, serial,
        f"dd if={q} bs=4096 count=1 2>/dev/null | wc -c",
        timeout=30,
    )
    n = 0
    for token in reversed(test.split()):
        if token.isdigit():
            n = int(token)
            break
    if n <= 0:
        return DumpResult(
            part.name, False,
            error="раздел не читается (SELinux / нет доступа к блоку)",
            dev_path=part.path,
        )

    ok, written, sha, err, method = _stream_to_file(
        [ADB, "-s", serial, "exec-out", ctx.wrap(f"dd if={q} bs=1048576 2>/dev/null")],
        local, expected, part.name,
    )
    if ok:
        return DumpResult(
            part.name, True, method=method, size=written, sha256=sha,
            file=local.name, dev_path=part.path,
        )

    _print_tag("warn", f"{part.name}: прямой поток не удался, пробую временный файл...")
    if err:
        _print_tag("info", "Причина: " + err[:110])

    # Частичный файл от прямого потока не должен остаться.
    try:
        local.unlink()
    except OSError:
        pass
    return dump_via_temp(ctx, serial, part, local, expected)


# ─────────────────────────────────────────────────────────────────────────────
#  Отчёт
# ─────────────────────────────────────────────────────────────────────────────

def _build_restore_hints(results: list) -> list:
    hints = []
    for r in results:
        if not r.ok or not r.file:
            continue
        base = strip_slot(r.name)
        if base not in _FLASHABLE:
            continue
        target = r.name if r.name != base else base
        if base == "super":
            hints.append(f"fastboot flash super {r.file}   (нужен fastbootd)")
        else:
            hints.append(f"fastboot flash {target} {r.file}")
    return hints


def write_metadata(dest: Path, info: dict, ctx: RootCtx, results: list) -> None:
    hints = _build_restore_hints(results)
    date = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    lines = [
        "=" * 52,
        "  ANDROID ROOT PARTITION DUMP",
        "=" * 52,
        f"Дата:        {date}",
        f"Модель:      {info['brand']} {info['model']}",
        f"Устройство:  {info['device'] or '—'}",
        f"Android:     {info['android']}  (SDK {info['sdk']})",
        f"Serial:      {info['serial']}",
        f"Слот:        {info['slot'] or '—'}",
        f"Режим:       {ctx.manager}  [{ctx.label}]",
    ]
    if ctx.manager_version:
        lines.append(f"Версия:      {ctx.manager_version}")
    lines += [
        f"Recovery:    {'да' if ctx.is_recovery else 'нет'}",
        f"ADB:         {ADB}",
        "-" * 52,
        "Разделы:",
    ]
    for r in results:
        status = "OK" if r.ok else "ERR"
        if r.ok:
            lines.append(
                f"  [{status}] {r.name}  {fmt_size(r.size)}  {r.file}"
                f"  ({r.method})"
            )
            if r.sha256:
                lines.append(f"        sha256: {r.sha256}")
        else:
            lines.append(f"  [{status}] {r.name}  {r.error}")
        lines.append(f"        device: {r.dev_path}")
    if hints:
        lines += [
            "-" * 52,
            "Команды для восстановления (только для справки!):",
        ]
        lines += ["  " + h for h in hints]
        lines += [
            "",
            "ВНИМАНИЕ: не прошивайте образы от другой модели/прошивки.",
            "Для dynamic-разделов (system/vendor/product) используйте super",
            "или отдельный подход; образ из /dev/block/mapper может быть",
            "несогласованным, если раздел смонтирован на запись.",
        ]
    lines += ["", f"Папка: {dest}", ""]
    try:
        (dest / "dump_info.txt").write_text("\n".join(lines), encoding="utf-8")
    except OSError:
        pass

    data = {
        "date": date,
        "device": {
            "brand": info["brand"],
            "model": info["model"],
            "device": info["device"],
            "android": info["android"],
            "sdk": info["sdk"],
            "serial": info["serial"],
            "slot": info["slot"],
        },
        "root": {
            "manager": ctx.manager,
            "version": ctx.manager_version,
            "mode": ctx.mode,
            "label": ctx.label,
            "recovery": ctx.is_recovery,
        },
        "adb": ADB,
        "partitions": [
            {
                "name": r.name,
                "ok": r.ok,
                "file": r.file,
                "size": r.size,
                "sha256": r.sha256,
                "method": r.method,
                "error": r.error,
                "device_path": r.dev_path,
            }
            for r in results
        ],
        "restore_hints": hints,
    }
    try:
        (dest / "dump_info.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass


def screen_final(results: list, dest: Path) -> None:
    _clr()
    _header("Дамп завершён")
    ok = sum(1 for r in results if r.ok)
    for r in results:
        if r.ok:
            _row(r.name + ":", f"OK  {fmt_size(r.size)}")
        else:
            _row(r.name + ":", f"ошибка  {r.error[:34]}")
    _sep()
    _row("Успешно:", f"{ok} из {len(results)}")
    print()
    _print_tag("info", "Файлы сохранены в:")
    print(f"          {dest}")
    print("          dump_info.txt / dump_info.json")


# ─────────────────────────────────────────────────────────────────────────────
#  Главный сценарий
# ─────────────────────────────────────────────────────────────────────────────

def acquire_root(serial: str, info: dict) -> Optional[RootCtx]:
    packages = detect_manager_package(serial)

    while True:
        _print_tag("info", "Если на телефоне появится запрос root — разрешите его.")
        with Spinner("Проверка Root и менеджера..."):
            ctx = detect_root(serial)
            if ctx:
                ctx.is_recovery = detect_recovery(serial, info, ctx)
                ctx.manager, ctx.manager_version = detect_manager(
                    ctx, serial, info, packages
                )
                return ctx

        screen_root_help(info, packages)
        try:
            ans = input("   [R] повторить / [A] adb root / [Enter] выход: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return None

        if ans in ("r", "к"):
            continue
        if ans in ("a", "ф"):
            with Spinner("Пробую adb root..."):
                ok = try_adb_root(serial)
            if ok:
                continue
            _print_tag("err", "adb root не удался (production-сборка или запрещено).")
            time.sleep(1.5)
            continue
        return None


def main() -> int:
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
    time.sleep(0.5)

    # ── 2. Устройство ───────────────────────────────────────────────────────
    serial = screen_device_wait()
    if serial is None:
        print("\n   Выход.")
        return 0

    with Spinner("Получение информации об устройстве..."):
        info = get_device_info(serial)

    # ── 3. Root / Recovery ──────────────────────────────────────────────────
    ctx = acquire_root(serial, info)
    if ctx is None:
        print("\n   Выход без root.")
        return 0

    screen_summary(serial, info, ctx)

    # ── 4. Таблица разделов ─────────────────────────────────────────────────
    with Spinner("Чтение таблицы разделов..."):
        parts = list_partitions(ctx, serial)

    if not parts:
        with Spinner("Разделы by-name не найдены, читаю /proc/partitions..."):
            parts = list_proc_partitions(ctx, serial)
        if parts:
            _print_tag("warn", "Использую /proc/partitions — имена без подписей.")
            time.sleep(1.2)
        else:
            _print_tag("warn", "Список разделов пуст.")
            print("          Нажмите P в меню и укажите путь вручную.")
            time.sleep(1.2)

    # ── 5. Выбор ────────────────────────────────────────────────────────────
    chosen = partition_menu(parts, info["slot"], ctx, serial)
    if not chosen:
        print("\n   Ничего не выбрано. Выход.")
        return 0

    dest = ask_output_dir(info)

    screen_plan(info, ctx, chosen, dest)

    dangerous = [p.name for p in chosen if strip_slot(p.name) in ("data", "userdata", "metadata")]
    if dangerous:
        _print_tag("warn", "Выбраны разделы с личными/служебными данными:")
        print("          " + ", ".join(dangerous))
    if any(p.name == "super" for p in chosen):
        _print_tag("info", "super — контейнер dynamic-разделов (system/vendor/...).")
    if any(p.group == "DM" for p in chosen):
        _print_tag("warn", "dynamic-раздел смонтирован: образ может быть несогласован.")
        print("          Для system/vendor надёжнее выбрать super.")

    print()
    try:
        go = input("   Начать копирование? [Enter = Да, N = Отмена]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        go = "n"
    if go in ("n", "т"):
        print("\n   Отменено.")
        return 0

    # ── 6. Копирование ──────────────────────────────────────────────────────
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _print_tag("err", f"Не удалось создать папку: {exc}")
        return 1

    results = []
    print()
    try:
        for i, part in enumerate(chosen, 1):
            _print_tag("run", f"[{i}/{len(chosen)}] {part.name}  ({fmt_size(part.size)})")
            try:
                res = dump_partition(ctx, serial, part, dest)
            except Exception as exc:  # noqa: BLE001 — не роняем весь дамп
                res = DumpResult(
                    part.name, False, error=str(exc), dev_path=part.path
                )
            results.append(res)
            if res.ok:
                sha = f"  sha256 {res.sha256[:16]}..." if res.sha256 else ""
                _print_tag("ok", f"{res.name}.img  {fmt_size(res.size)}  ({res.method}){sha}")
            else:
                _print_tag("err", f"{res.name}: {res.error}")
            print()
    except KeyboardInterrupt:
        _print_tag("warn", "Прервано пользователем. Сохраняю отчёт...")
        try:
            write_metadata(dest, info, ctx, results)
        except Exception:
            pass
        return 0

    # ── 7. Отчёт ────────────────────────────────────────────────────────────
    try:
        write_metadata(dest, info, ctx, results)
    except Exception as exc:  # noqa: BLE001
        _print_tag("warn", f"Отчёт не сохранён: {exc}")

    screen_final(results, dest)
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
