"""Install the official, checksum-verified Linux amd64 tunnel client locally."""
import hashlib
import os
import platform
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "2026.12.0"
DIGEST = "55a73f40dfac9bee4a3bde83d8e8ff9364ba35816c4921adca949dc4fb9ba3ef"


def main():
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "amd64"):
        raise SystemExit("Установите cloudflared для вашей системы: https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/downloads/")
    target = ROOT / ".tools" / "cloudflared"
    target.parent.mkdir(exist_ok=True)
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == DIGEST:
        print("cloudflared уже установлен")
        return
    url = f"https://github.com/cloudflare/cloudflared/releases/download/{VERSION}/cloudflared-linux-amd64"
    with urllib.request.urlopen(url, timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != DIGEST:
        raise SystemExit("Контрольная сумма cloudflared не совпадает. Установка остановлена.")
    temp = target.with_suffix(".download")
    temp.write_bytes(content)
    temp.chmod(0o755)
    os.replace(temp, target)
    print(f"cloudflared {VERSION} установлен в .tools/")


if __name__ == "__main__":
    main()
