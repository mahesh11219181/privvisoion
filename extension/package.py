from pathlib import Path
import shutil
from zipfile import ZIP_DEFLATED, ZipFile

root = Path(__file__).resolve().parent
dist = root / "dist"
archive = root / "privvision-extension.zip"
if dist.exists():
    shutil.rmtree(dist)
dist.mkdir()
shutil.copy2(root / "manifest.json", dist / "manifest.json")
shutil.copytree(root / "src", dist / "src")

with ZipFile(archive, "w", ZIP_DEFLATED) as output:
    for path in sorted(dist.rglob("*")):
        if path.is_file():
            output.write(path, path.relative_to(dist))

print(f"Packaged extension at {archive}")
