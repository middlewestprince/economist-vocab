"""Build a deterministic XPI using only the standard library."""
import json
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
manifest = json.loads((root / "addon/manifest.json").read_text())
version = manifest["version"]
out = root / "dist" / f"economist-vocab-{version}.xpi"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
    for path in sorted((root / "addon").rglob("*")):
        if path.is_file():
            info = zipfile.ZipInfo(path.relative_to(root / "addon").as_posix(), date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, path.read_bytes())
print(out)
