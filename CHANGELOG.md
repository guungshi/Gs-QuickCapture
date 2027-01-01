# Changelog

## 1.01 - 2027-01-01

### Added
- "Open folder" button on the floating panel
- "Save current region" button on the floating panel, shown for unsaved areas

### Fixed
- Border edges now line up with the recorded area
- Missing corners on thin borders
- Thick dashes that looked like dots, and clipped right and bottom edges
- Border and floating panel now appear in screenshots when not recording

### Changed
- Deleting a saved region now asks for confirmation
- Updated the app icon so small sizes are easier to see on dark backgrounds
- Saved regions are listed below a divider; built-in presets now show position and size instead of their name
- The floating panel is shown by default
- "Rounded" is disabled for thin borders
- "Show mouse cursor" moved to Recording settings, above "Lock area while recording"; "Audio & cursor" is now "Audio"

## 1.00 - 2026-12-29

First public release.

### Recording
- Screen-region recording to MP4 at 24, 30 or 60 FPS
- System audio from a chosen playback device, with a live activity bar
- Optional mouse cursor
- Automatic hardware encoder selection with libx264 fallback
- Optional moving of the area during recording, size fixed ("Lock area while recording" is on by default)
- Pointer hidden while dragging the area during a recording
- Recording timer and Ready/Recording status

### Capture area and presets
- Draggable, resizable on-screen border with move and resize cursors
- Undo and redo for up to 128 area changes (Ctrl+Z, Ctrl+Y, Ctrl+Shift+Z)
- Solid or dashed border in three widths, square or rounded (default: dashed, medium, rounded); faded until hovered
- Border excluded from recordings
- Built-in size presets and saved regions ("Save current region")
- Unsaved areas shown in gray as position and size

### Controls
- Global hotkey (default F8), rebindable to key combinations
- Floating record panel with saved-region list
- System tray menu and "Minimize to tray"

### Files and settings
- Selectable save folder (default `Videos\Captures`) with "Open Folder"
- Custom filename prefix (default `QuickCapture`): `prefix_YYYYMMDD_HHMMSS.mp4`
- Settings and saved regions stored beside the app

### Interface and build
- Visual style shared with Dual Box Todo Wallpaper
- Build script producing `Gs QuickCapture.exe` with a custom icon
- Build script copies `ffmpeg.exe` if supplied, and reports whether FFmpeg was found

### Development history before release

#### 2026-12-22
- Prototype: region capture to MP4, saveable presets, system audio, F8 hotkey, draggable border, encoder detection
- Added audio device selection, cursor toggle, save folder, recording timer and "Open Folder"
- Added a temporary audio device test while troubleshooting missing audio (removed later)
- Added the EXE build script, app icon, and settings stored beside the app

#### 2026-12-24
- Redesigned the interface with grouped sections, audio bar and recording status
- Fixed a startup crash introduced by the redesign
- Matched the style of Dual Box Todo Wallpaper; new save icon and record area
- Added built-in presets, renamed the save button to "Save current region", moved the status line
- Removed Pillow and NumPy from the EXE to reduce its size
- Added border styles, move/resize cursors and fade until hover
- Added moving the area during recording, later changed to a lock option that is on by default
- Excluded the border from recordings and hid the pointer while dragging
- Added hotkey rebinding, floating panel and system tray menu

#### 2026-12-25
- Rearranged tray and panel buttons; split border type and width; fixed title spacing and dashed widths
- Unsaved areas now show position and size in gray

#### 2026-12-28
- Dropped version and date from filenames; the built app is now named `Gs QuickCapture.exe`
- Fixed the misleading FFmpeg warning in the build script
- Added a custom filename prefix
- Fixed lost audio when a length check fails, the pointer returning early after quick drags, and hotkey rebinding edge cases
- Added the Border section with a Rounded option
- Added Ctrl+Z undo for the area; resize handles stay square
- Tray icon now loads at its proper small size; generated icons include more sizes
- Title bar and taskbar now load their own icon sizes (16 px and 24 px at 100% scaling)
- Raised undo to 128 steps and added redo
