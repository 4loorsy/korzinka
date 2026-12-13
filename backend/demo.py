"""Local bot + API + temporary HTTPS tunnel; publish the public API URL to Pages."""
import fcntl
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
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


def run(settings):
    processes = []
    logs = []
    state_file = settings.data_dir / "demo-state.json"

    def stop(signum, frame):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        # Refuse to attach a tunnel to an unrelated service already on our port.
        import socket
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", 8765))
        for name, command in [
            ("api", [str(ROOT / ".venv/bin/gunicorn"), "--bind", "127.0.0.1:8765", "--workers", "2", "--threads", "4", "--timeout", "90", "backend.web:create_app()"]),
            ("bot", [sys.executable, "bot.py"]),
        ]:
            log = (settings.data_dir / f"{name}.log").open("a")
            logs.append(log)
            processes.append(subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log))
        for _ in range(50):
            try:
                urllib.request.urlopen("http://127.0.0.1:8765/healthz", timeout=1).close()
                break
            except OSError:
                time.sleep(.2)
        else:
            raise RuntimeError("Сервер не запустился. Проверьте data/api.log")
        tunnel = subprocess.Popen(["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
                                   "-o", f"UserKnownHostsFile={settings.data_dir / 'tunnel_known_hosts'}",
                                   "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                                   "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=15",
                                   "-R", "80:127.0.0.1:8765", "nokey@localhost.run"],
                                  cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        processes.append(tunnel)
        print("Получаем временный HTTPS-адрес…", flush=True)
        api_url = None
        # Drain output continuously so a full pipe cannot stall SSH.
        import threading
        addresses = queue.Queue()
        def drain():
            with (settings.data_dir / "tunnel.log").open("a") as log:
                for line in tunnel.stdout:
                    log.write(line)
                    log.flush()
                    match = re.search(r"https://[a-z0-9.-]+\.lhr\.life\b", line)
                    if match:
                        addresses.put(match.group())
        threading.Thread(target=drain, daemon=True).start()
        try:
            api_url = addresses.get(timeout=60)
        except queue.Empty:
            raise RuntimeError("Не удалось создать HTTPS-туннель. Проверьте data/tunnel.log") from None
        def publish(address):
            for _ in range(12):
                try:
                    with urllib.request.urlopen(address + "/healthz", timeout=5) as response:
                        if json.load(response).get("ok"):
                            break
                except (OSError, ValueError):
                    time.sleep(1)
            else:
                raise RuntimeError("HTTPS-туннель создан, но API снаружи не отвечает. Проверьте сеть и перезапустите магазин.")
            subprocess.run(["gh", "variable", "set", "API_BASE_URL", "--repo", REPO, "--body", address], check=True)
            subprocess.run(["gh", "workflow", "run", "pages.yml", "--repo", REPO, "--ref", "main"], check=True)
            state_file.write_text(json.dumps({"pid": os.getpid(), "apiUrl": address, "pagesUrl": PAGES}, indent=2))
            print(f"API: {address}\nМагазин: {PAGES}", flush=True)
        publish(api_url)
        print("Адрес обновлён в GitHub. Дождитесь публикации Pages (обычно около минуты).\nОткройте @korzinkashop_bot → /start → Магазин. Для остановки: Ctrl+C.", flush=True)
        while True:
            for process in processes:
                if process.poll() is not None:
                    raise RuntimeError("Один из процессов остановился. Проверьте файлы data/*.log и перезапустите магазин.")
            try:
                next_url = addresses.get(timeout=2)
            except queue.Empty:
                continue
            if next_url != api_url:
                print("Туннель сменил адрес. Обновляем GitHub Pages…", flush=True)
                publish(next_url)
                api_url = next_url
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
