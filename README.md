# QuickCapture

A small screen-region recorder for Windows, written in Python with Tkinter and FFmpeg.

## Features

- Record a selected area to MP4, with a draggable, resizable on-screen border
- Undo (Ctrl+Z) and redo (Ctrl+Y or Ctrl+Shift+Z) for up to 128 area changes, when the app has keyboard focus
- Built-in size presets (360p to QHD, landscape and portrait) and your own saved regions
- System audio from a chosen playback device (microphone is **not** recorded)
- Optional mouse cursor, 24/30/60 FPS
- Global hotkey (default F8), rebindable to combinations such as Ctrl+Shift+F8
- Optional moving of the area while recording (size stays fixed)
- Floating record panel and system tray menu
- Uses NVENC, Quick Sync or AMF when a test encode succeeds, otherwise libx264

## Requirements

- Windows 10 or 11, x64 (hiding the border from recordings needs Windows 10 version 2004 or later)
- Python 3.10 or later
- [PyAudioWPatch](https://pypi.org/project/PyAudioWPatch/) for system audio
- [FFmpeg](https://ffmpeg.org/download.html): `ffmpeg.exe` on PATH or beside the app

FFmpeg is not included in this repository.

## Run from source

```powershell
py -m pip install PyAudioWPatch
py gs_quickcapture.py
```

## Build the EXE

Put `icon.png` (or `icon.ico`) beside the scripts, then:

```powershell
py -m pip install PyAudioWPatch Pillow PyInstaller
py build.py
```

The app is written to `dist\Gs QuickCapture.exe`. If `ffmpeg.exe` is beside the build script, it is
copied there too; otherwise the PC running the app needs FFmpeg on PATH.
Close any running copy before rebuilding.

## Files and settings

- File names: `prefix_YYYYMMDD_HHMMSS.mp4`; the prefix is set in the app (default `QuickCapture`)
- Videos: `Captures` inside your Windows Videos folder by default
- Settings and saved regions: `quickcapture_config.json` beside the app

## Known limitations

- Capture uses FFmpeg `gdigrab`; large areas or 60 FPS may drop frames
- Moving the area while recording captures the whole desktop, which costs performance and can look stepped
- Changing the default playback device during a recording is not followed
- No separate output scaling: video size equals the selected area
- Presets larger than the screen are reduced to fit
- Testing on varied hardware, multi-monitor and display-scaling setups is incomplete

## Author

Guungshi © 2026
