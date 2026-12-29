# install Pillow and Pyinstaller first
# python -m pip install Pillow
# python -m pip install PyInstaller
# python -m pip install PyAudioWPatch

import os
import re
import shutil
import subprocess
import sys
from PIL import Image

try:  # without this the exe would be built with no audio support
    import pyaudiowpatch
except ImportError:
    sys.exit(f"❌ PyAudioWPatch is missing. Run: {sys.executable} -m pip install PyAudioWPatch")

APP_PY = "gs_quickcapture.py"
PNG_ICON = "icon.png"
ICO_ICON = "icon.ico"
FFMPEG = "ffmpeg.exe"
VERSION_FILE = "version_info.txt"  # generated on every build, do not edit by hand

AUTHOR = "Guungshi"
PRODUCT = "QuickCapture"

# Run from this script's folder, no matter where it was started from
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# ---- checks ----
if not os.path.exists(APP_PY):
    print(f"❌ Missing {APP_PY}")
    sys.exit(1)

# ---- read version from the app, so it is only written in one place ----
with open(APP_PY, "r", encoding="utf-8-sig") as f:
    source = f.read()

match = re.search(r'^VERSION\s*=\s*["\']Version (\d+(?:\.\d+){0,3})', source, re.MULTILINE)
if not match:
    print(f'❌ No line like VERSION = "Version 1.05 ..." in {APP_PY}')
    sys.exit(1)

version = match.group(1)
numbers = [int(n) for n in version.split(".")]
numbers = tuple(numbers + [0] * (4 - len(numbers)))  # Windows needs 4 numbers
year = re.search(r"^VERSION\s*=.*Updated (\d{4})", source, re.MULTILINE)
copyright_text = f"{AUTHOR} © {year.group(1)}" if year else f"© {AUTHOR}"
EXE_NAME = "Gs QuickCapture"  # name of the built app, without .exe
exe_name = EXE_NAME + ".exe"

strings = {
    "CompanyName": AUTHOR,
    "FileDescription": f"{PRODUCT} by {AUTHOR}",
    "FileVersion": version,
    "InternalName": PRODUCT,
    "LegalCopyright": copyright_text,
    "OriginalFilename": exe_name,
    "ProductName": PRODUCT,
    "ProductVersion": version,
}
entries = ",\n        ".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())

with open(VERSION_FILE, "w", encoding="utf-8") as f:
    f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        {entries}
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")
print(f"ℹ️ Version {version}, author {AUTHOR}")

# ---- convert PNG -> ICO (Only if ICO does not exist) ----
if os.path.exists(ICO_ICON) and not (
    os.path.exists(PNG_ICON) and os.path.getmtime(PNG_ICON) > os.path.getmtime(ICO_ICON)
):
    print(f"ℹ️ {ICO_ICON} already exists. Skipping icon generation.")
else:
    print(f"ℹ️ Generating {ICO_ICON} from {PNG_ICON}...")

    # Make sure there is a PNG to convert
    if not os.path.exists(PNG_ICON):
        print(f"❌ Missing both {ICO_ICON} and {PNG_ICON}! Cannot build without an icon.")
        sys.exit(1)

    # Convert the PNG when the ICO is missing or out of date
    img = Image.open(PNG_ICON).convert("RGBA")

    # Ensure correct size
    if img.size != (256, 256):
        img = img.resize((256, 256), Image.LANCZOS)

    img.save(ICO_ICON, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 256)])
    print(f"✅ Generated {ICO_ICON} successfully.")

# ---- build exe ----
subprocess.run(
    [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onefile",
        "--windowed",
        "--clean",
        f"--name={EXE_NAME}",
        "--collect-all=pyaudiowpatch",
        "--exclude-module=PIL",  # only needed by this build script
        "--exclude-module=numpy",
        f"--icon={ICO_ICON}",
        f"--add-data={ICO_ICON};.",
        f"--version-file={VERSION_FILE}",
        APP_PY,
    ],
    check=True,
)

# ---- the exe looks for ffmpeg.exe beside itself ----
if os.path.exists(FFMPEG):
    shutil.copy(FFMPEG, os.path.join("dist", FFMPEG))
    print(f"ℹ️ Copied {FFMPEG} to /dist")
elif os.path.exists(os.path.join("dist", FFMPEG)):
    print(f"ℹ️ Using the {FFMPEG} already in /dist")
elif shutil.which("ffmpeg"):
    print(f"ℹ️ FFmpeg found on PATH: {shutil.which('ffmpeg')}. No copy needed on this PC.")
else:
    print(f"⚠️ FFmpeg not found, so the app cannot record. Add it to PATH or put {FFMPEG} in /dist")

print("✅ Build complete. EXE is in /dist")
