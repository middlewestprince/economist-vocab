"""Start/stop/unregister the service; never delete learning data or credentials."""
import argparse
import os
import subprocess
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("command", choices=["start", "stop", "status", "uninstall"])
args = p.parse_args()
plist = Path.home() / "Library/LaunchAgents/local.economist-vocab.plist"
label = f"gui/{os.getuid()}/local.economist-vocab"
if args.command == "status":
    raise SystemExit(subprocess.run(["launchctl", "print", label]).returncode)
if args.command in {"stop", "uninstall"}:
    subprocess.run(["launchctl", "bootout", label], check=False)
    if args.command == "uninstall":
        plist.unlink(missing_ok=True)
        print("服务已取消注册。词库、来源副本和钥匙串密钥均保留。插件可在 Zotero 中停用或卸载。")
else:
    if not plist.exists():
        raise SystemExit("尚未安装，请先运行 scripts/install.py")
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)], check=False)
    subprocess.run(["launchctl", "kickstart", label], check=True)

