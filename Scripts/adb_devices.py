import subprocess
import time
import os
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

# ============================================================
# НАСТРОЙКИ — меняйте под себя
# ============================================================
PLATFORM_TOOLS_PATH = r"C:\platform-tools"
INTERVAL = 0.3  
# ============================================================

if os.name == "nt":
    ADB_NAME = "adb.exe"
    FASTBOOT_NAME = "fastboot.exe"
    NO_WINDOW = subprocess.CREATE_NO_WINDOW
    os.system("") # Включение поддержки ANSI цветов в Windows cmd
else:
    print("Скрипт оптимизирован строго под Windows.")
    sys.exit(1)

ADB = os.path.join(PLATFORM_TOOLS_PATH, ADB_NAME)
FASTBOOT = os.path.join(PLATFORM_TOOLS_PATH, FASTBOOT_NAME)

# ANSI цвета
C_RESET = "\033[0m"
C_GREEN = "\033[92m"
C_BLUE = "\033[94m"
C_CYAN = "\033[96m"
C_GRAY = "\033[90m"
C_WHITE = "\033[97m"
C_YELLOW = "\033[93m"
C_RED = "\033[91m"
EL = "\033[K" 

def run_command(command):
    try:
        res = subprocess.run(command, capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW)
        return (res.stdout or "").strip() if res.stdout else (res.stderr or "").strip()
    except Exception:
        return ""

def get_device_info(serial_str, mode):
    if mode == "adb":
        m = run_command([ADB, "-s", serial_str, "shell", "getprop", "ro.product.model"])
        b = run_command([ADB, "-s", serial_str, "shell", "dumpsys", "battery"])
        lvl = ""
        for line in b.split("\n"):
            if "level:" in line:
                lvl = "".join(filter(str.isdigit, line))
                break
        bat = f" [BAT: {lvl}%]" if lvl else ""
        return f" [{C_CYAN}{m}{C_RESET}]{bat}" if m else ""
    elif mode == "fastboot":
        p = run_command([FASTBOOT, "-s", serial_str, "getvar", "product"])
        name = ""
        for line in p.split("\n"):
            if "product:" in line:
                name = line.replace("product:", "").replace("OKAY", "").strip()
                break
        return f" [BOARD: {C_BLUE}{name}{C_RESET}]" if name else ""
    return ""

def format_block(title, output, border, mode):
    lines = [l.strip() for l in output.split('\n') if l.strip()]
    clean = [l for l in lines if "List of devices attached" not in l and not l.startswith("* daemon")]
    
    body_lines = []
    if not clean:
        body_lines.append(f"   {C_GRAY}[ Нет подключенных устройств ]{C_RESET}")
    else:
        for line in clean:
            parts = line.split()
            if parts and len(parts) >= 2:
                serial = str(parts[0])
                status = str(parts[1])
                c = C_GREEN if status == "device" else (C_YELLOW if status == "unauthorized" else (C_BLUE if status in ["fastboot", "bootloader"] else C_RED))
                inf = get_device_info(serial, mode)
                body_lines.append(f"   DEVICE: [{C_WHITE}{serial}{C_RESET}]{inf} -> ({c}{status}{C_RESET})")
            elif parts and len(parts) == 1 and mode == "fastboot":
                serial = str(parts[0])
                inf = get_device_info(serial, mode)
                body_lines.append(f"   DEVICE: [{C_WHITE}{serial}{C_RESET}]{inf} -> ({C_BLUE}fastboot{C_RESET})")

    max_len = 50
    fmt = []
    fmt.append(f"{border}┌── {title.upper()} " + "─" * (max_len - len(title) - 5) + f"{C_RESET}{EL}")
    for b_line in body_lines:
        fmt.append(f"{border}│{C_RESET}{b_line}{EL}")
    fmt.append(f"{border}└" + "─" * (max_len - 1) + f"{C_RESET}{EL}")
    return fmt

def main():
    if not os.path.isfile(ADB) or not os.path.isfile(FASTBOOT):
        print(f"Ошибка: по пути {PLATFORM_TOOLS_PATH} не найдены файлы adb.exe или fastboot.exe")
        sys.exit(1)

    jobs = [
        ("adb devices", [ADB, "devices"], C_GREEN, "adb"), 
        ("fastboot devices", [FASTBOOT, "devices"], C_BLUE, "fastboot")
    ]
    
    os.system("cls")

    try:
        with ThreadPoolExecutor(max_workers=2) as ex:
            while True:
                fut = {ex.submit(run_command, cmd): t for t, cmd, _, _ in jobs}
                res = {fut[f]: f.result() for f in fut}

                buffer = []
                t_st = datetime.now().strftime("%H:%M:%S.%f")[:-3]

                buffer.append(f"{C_CYAN}╔══════════════════════════════════════════════════╗{C_RESET}{EL}")
                buffer.append(f"{C_CYAN}║         ANDROID DEVICE MONITOR (LIGHT)           ║{C_RESET}{EL}")
                buffer.append(f"{C_CYAN}╚══════════════════════════════════════════════════╝{C_RESET}{EL}")
                buffer.append(f" 🕒 Время: {C_WHITE}{t_st}{C_RESET} | Обновление: {C_GREEN}{INTERVAL}с{C_RESET}{EL}")
                buffer.append(f"{EL}")

                for title, _, color, mode in jobs:
                    b_lines = format_block(title, res[title], color, mode)
                    buffer.extend(b_lines)
                    buffer.append(f"{EL}")

                buffer.append(f" {C_GRAY}[ Для выхода нажмите Ctrl+C ]{C_RESET}{EL}")

                sys.stdout.write("\033[H" + "\n".join(buffer) + "\033[J")
                sys.stdout.flush()

                time.sleep(INTERVAL)
    except KeyboardInterrupt:
        # Ctrl+C не должен ронять главное меню
        sys.stdout.write(f"{C_RESET}\n\n ❌ Мониторинг завершён.\n")
        sys.stdout.flush()

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n ❌ Мониторинг успешно завершен.")
    except Exception as e:
        # Если падает сам Python движок из-за несовместимости версий,
        # программа не закроется, а выведет ошибку на экран
        print(f"\n\n 💥 КРИТИЧЕСКАЯ ОШИБКА ЗАПУСКА: {e}")
        print(" Попробуйте установить актуальные обновления Windows или Visual C++ Redistributable.")
        input("\n Нажмите Enter для выхода...")
