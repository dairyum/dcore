# start_all.py - Launches the Discord bot (app.py) and the Telegram bot
# (tg.py) together as separate processes, so one command starts both at the
# same time. They stay separate OS processes on purpose — a crash in one
# (or one hitting Telegram's "terminated by other getUpdates request" if it
# were ever accidentally run twice) can't take the other down with it.
#
# Usage:
#   python start_all.py
#
# Stop with Ctrl+C — both child processes are terminated together.
import subprocess
import sys
import time
import signal

PYTHON = sys.executable
SERVICES = [
    {"name": "discord", "script": "app.py"},
    {"name": "telegram", "script": "tg.py"},
]

# If a service crashes, restart it after this many seconds instead of taking
# the whole thing down — set to None to disable auto-restart entirely.
RESTART_DELAY_SECONDS = 5

_shutting_down = False


def start(service):
    print(f"[start_all] launching {service['name']} ({service['script']})...")
    return subprocess.Popen([PYTHON, service["script"]])


def main():
    global _shutting_down
    procs = {s["name"]: start(s) for s in SERVICES}

    def handle_sigint(signum, frame):
        global _shutting_down
        if _shutting_down:
            return
        _shutting_down = True
        print("\n[start_all] shutting down — stopping all services...")
        for name, p in procs.items():
            if p.poll() is None:
                print(f"[start_all] terminating {name}...")
                p.terminate()
        for name, p in procs.items():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                print(f"[start_all] {name} didn't stop in time, killing it")
                p.kill()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sigint)

    try:
        while not _shutting_down:
            time.sleep(2)
            for service in SERVICES:
                name = service["name"]
                p = procs[name]
                if p.poll() is not None:
                    code = p.returncode
                    if RESTART_DELAY_SECONDS is None:
                        print(f"[start_all] {name} exited (code {code}) — auto-restart disabled")
                        continue
                    print(f"[start_all] {name} exited (code {code}) — restarting in {RESTART_DELAY_SECONDS}s")
                    time.sleep(RESTART_DELAY_SECONDS)
                    procs[name] = start(service)
    except KeyboardInterrupt:
        handle_sigint(None, None)


if __name__ == "__main__":
    main()
