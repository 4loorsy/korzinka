"""Local bot + API + reconnecting HTTPS tunnel for the GitHub Pages demo."""
import fcntl
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from .config import ROOT, Settings

REPO = "Acerman-LoxneZZZ/unikShop"
PAGES = "https://acerman-loxnezzz.github.io/unikShop/"


def main():
    settings = Settings.from_env()
    if not shutil.which("gh"):
        raise SystemExit("Для обновления адреса GitHub Pages установите GitHub CLI и выполните gh auth login.")
    if not shutil.which("ssh"):
        raise SystemExit("Установите OpenSSH client: sudo apt install openssh-client")
    with (settings.data_dir / "demo.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Магазин уже запущен. Для остановки используйте ./stop-demo.sh") from None
        lock.write(str(os.getpid()))
        lock.flush()
        run(settings)


def open_tunnel(settings):
    tunnel = subprocess.Popen(["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
        "-o", f"UserKnownHostsFile={settings.data_dir / 'tunnel_known_hosts'}",
        "-o", "TCPKeepAlive=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15",
        "-R", "80:127.0.0.1:8765", "nokey@localhost.run"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    addresses = queue.Queue()

    def drain():
        with (settings.data_dir / "tunnel.log").open("a") as log:
            for line in tunnel.stdout:
                log.write(line)
                log.flush()
                match = re.search(r"https://[a-z0-9.-]+\.lhr\.life\b", line)
                if match:
                    addresses.put(match.group())
        tunnel.stdout.close()
    threading.Thread(target=drain, daemon=True).start()
    return tunnel, addresses


def publish(address):
    for _ in range(6):
        try:
            with urllib.request.urlopen(address + "/healthz", timeout=5) as response:
                if json.load(response).get("ok"):
                    break
        except (OSError, ValueError):
            time.sleep(1)
    else:
        raise RuntimeError("HTTPS-туннель создан, но API снаружи пока не отвечает.")
    subprocess.run(["gh", "variable", "set", "API_BASE_URL", "--repo", REPO, "--body", address], check=True)
    subprocess.run(["gh", "workflow", "run", "pages.yml", "--repo", REPO, "--ref", "main"], check=True)


def run(settings):
    processes, services, logs = [], [], []
    state_file = settings.data_dir / "demo-state.json"

    def write_state(address=None, connected=False):
        state_file.write_text(json.dumps({"pid": os.getpid(), "apiUrl": address,
            "pagesUrl": PAGES, "connected": connected}, indent=2))

    def stop(signum, frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        # Never attach the public tunnel to an unrelated service using this port.
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 8765))
        write_state()
        for name, command in [
            ("api", [str(ROOT / ".venv/bin/gunicorn"), "--bind", "127.0.0.1:8765", "--workers", "2",
                     "--threads", "4", "--timeout", "90", "backend.web:create_app()"]),
            ("bot", [sys.executable, "bot.py"]),
        ]:
            log = (settings.data_dir / f"{name}.log").open("a")
            logs.append(log)
            process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log)
            services.append(process)
            processes.append(process)
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:8765/healthz", timeout=1).close()
                break
            except OSError:
                time.sleep(.2)
        else:
            raise RuntimeError("Сервер не запустился. Проверьте data/api.log")
        tunnel, addresses = open_tunnel(settings)
        processes.append(tunnel)
        started = time.monotonic()
        api_url, pending = None, None
        address_seen, connected = False, False
        print("Получаем временный HTTPS-адрес…", flush=True)
        while True:
            if any(process.poll() is not None for process in services):
                raise RuntimeError("Бот или API остановился. Проверьте data/*.log и перезапустите магазин.")
            if tunnel.poll() is not None:
                write_state(api_url)
                print("Туннель прервался. Переподключаемся; бот и API продолжают работать…", flush=True)
                time.sleep(2)
                tunnel, addresses = open_tunnel(settings)
                processes.append(tunnel)
                started = time.monotonic()
                pending = None
                address_seen, connected = False, False
            try:
                next_url = addresses.get(timeout=2)
                address_seen = True
                if next_url != api_url or not connected:
                    pending = next_url
            except queue.Empty:
                if not address_seen and time.monotonic() - started > 60:
                    tunnel.terminate()
            if pending:
                try:
                    publish(pending)
                except (RuntimeError, subprocess.CalledProcessError):
                    print("Адрес пока не удалось опубликовать. Повторим автоматически через 10 секунд.", flush=True)
                    time.sleep(10)
                    continue
                api_url, pending = pending, None
                connected = True
                write_state(api_url, connected=True)
                print(f"API: {api_url}\nМагазин: {PAGES}\n"
                      "Адрес обновлён в GitHub. Дождитесь публикации Pages (обычно около минуты).\n"
                      "Откройте @korzinkashop_bot → /start → Магазин. Для остановки: Ctrl+C.", flush=True)
    except KeyboardInterrupt:
        print("Останавливаем магазин…", flush=True)
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                process.terminate()
        for process in processes:
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        for log in logs:
            log.close()
        state_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
