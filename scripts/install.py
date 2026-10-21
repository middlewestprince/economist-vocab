"""Install the local service into a user-owned virtual environment (macOS)."""
import os
import plistlib
import subprocess
import sys
import time
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home() / "Library/Application Support/EconomistVocab"
PLIST = Path.home() / "Library/LaunchAgents/local.economist-vocab.plist"
LABEL = f"gui/{os.getuid()}/local.economist-vocab"


def start_service():
    # bootout can return before launchd finishes removing the previous job.
    for attempt in range(20):
        result = subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)],
                                capture_output=True, text=True)
        if result.returncode == 0:
            return
        if attempt < 19:
            time.sleep(0.25)
    raise RuntimeError("登录服务未能启动：" + result.stderr.strip())


def main():
    if sys.platform != "darwin":
        raise SystemExit("自动安装仅支持 macOS；测试和开发可直接运行 Python 服务。")
    HOME.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(HOME, 0o700)
    env = HOME / "venv"
    if not (env / "bin/python").exists():
        venv.EnvBuilder(with_pip=True).create(env)
    python = str(env / "bin/python")
    subprocess.run([python, "-m", "pip", "install", "--no-cache-dir", "-r", str(ROOT / "requirements.lock")], check=True)
    subprocess.run([python, "-m", "pip", "install", "--no-cache-dir", "--no-deps", "--no-build-isolation", "-e", str(ROOT)], check=True)
    subprocess.run(["launchctl", "bootout", LABEL], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    with PLIST.open("wb") as f:
        plistlib.dump({"Label": "local.economist-vocab", "ProgramArguments": [python, "-m", "economist_vocab"],
                      "WorkingDirectory": str(ROOT), "RunAtLoad": True, "KeepAlive": True,
                      "ThrottleInterval": 15, "ProcessType": "Background",
                      "StandardOutPath": str(HOME / "service.log"), "StandardErrorPath": str(HOME / "service.log"),
                      "EnvironmentVariables": {"PYTHONUNBUFFERED": "1"}}, f)
    os.chmod(PLIST, 0o600)
    start_service()
    subprocess.run([sys.executable, str(ROOT / "scripts/package_addon.py")], check=True)
    print("本地服务已安装并设为登录启动：http://127.0.0.1:17863")
    print("在 Zotero → 工具 → 插件中，选择 dist 内的 .xpi 文件安装。")


if __name__ == "__main__":
    main()

