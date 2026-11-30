# twinsweep

[![Build apps](https://github.com/RealAoss/twinsweep/actions/workflows/build.yml/badge.svg)](https://github.com/RealAoss/twinsweep/actions/workflows/build.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

A small desktop app for Windows and macOS that finds duplicate files by
content and sets the extra copies aside safely. It never deletes anything:
the extra copies are moved into one folder you can review, with a log that
moves them back.

<p align="center"><img src="packaging/twinsweep.png" width="96" alt=""></p>

![twinsweep showing four groups of duplicate files found in a sample folder, with the copy to keep marked in each group](docs/screenshot-en.png)

## Arabic interface

The interface is available in English and Arabic (العربية), with a
right-to-left layout in Arabic. It starts in Arabic when your system
language is Arabic, and the language switch at the top remembers your choice.
File names, paths and numbers stay left-to-right; numbers use Western digits.

![The same results in the Arabic interface](docs/screenshot-ar.png)

## How it works

1. **Pick one or more folders.** Options: ignore files smaller than a size
   (default 1 KB), include hidden files (default off), and skip system and
   tool folders (default on: `.git`, `node_modules`, `__pycache__`,
   `$RECYCLE.BIN`, `System Volume Information`, `.svn`, `.hg`, macOS
   `.Trashes`, `.Spotlight-V100`, `.fseventsd`, and earlier
   `twinsweep-moved-...` folders).
2. **Scan.** Files are grouped by size first. Only files that share a size
   are read: first a quick SHA-256 of their first 64 KB, then a full SHA-256
   for those that still match. Two files are duplicates only when size and
   full SHA-256 are equal. Symbolic links and Windows junctions are never
   followed, two names for the same file on disk (hard links) are not counted
   as duplicates, and empty files are ignored. A file or folder that cannot
   be read (for example, permission denied) is listed as skipped; the scan
   goes on. You see how many files were scanned, how many groups of
   duplicates there are, and how much space the extra copies take.
3. **Review.** Groups are listed with the most wasted space first, with each
   file's path and modified date. In each group one copy is marked *keep*.
   The rule: **the oldest copy (earliest modified date); if two are equally
   old, the one with the shorter path, then the first from A to Z.** You can
   pick another copy to keep, or untick a group to leave it alone.
4. **Move extras aside.** The copies not kept are moved into a folder you
   choose (default: `twinsweep-moved-<date>-<time>` next to the first folder
   you scanned). Their folder structure is recreated inside it, under the
   name of the scanned folder, and `twinsweep-log.json` there lists, for
   every file, its original path, its new path and its SHA-256. Just before
   each move, the file's size and SHA-256 are checked again, and so is the
   copy you keep: a file that changed since the scan stays where it is and is
   reported. A file is never moved onto an existing path. If the destination
   is on another drive, the file is copied, the copy is read back and its
   SHA-256 compared, and only then is the original removed.
5. **Undo.** Give the app the log (or the folder that holds it) and every
   file goes back to its original path, if that path is free. A file whose
   original place is taken again is left where it is and listed as a
   conflict.

When you have looked through the moved files and are sure, delete that
folder yourself.

**Check for updates.** The button at the top asks GitHub for the latest
release and tells you whether a newer version exists, with a link to its
release page. It does nothing until you click it.

## What it does not do

- **Exact duplicates only.** Two files count as duplicates only when every
  byte is the same. It does not find similar photos, the same song in
  another format, resized images or edited documents.
- **Large scans take time.** Files that share a size with another file are
  read from disk, and duplicates are read completely, so hundreds of
  gigabytes of large videos can take a long time, especially on a USB or
  network drive. You can cancel a scan. Moving checks each file's SHA-256
  again, so it takes about as long as reading those files.
- **Cloud files can be downloaded.** Hashing a file reads all of it. A cloud
  placeholder (for example, a OneDrive *online-only* file) would be
  downloaded to be read. On Windows, files marked online-only are skipped by
  default; turn that option off only if you want them downloaded. Other
  cloud tools, or macOS iCloud and File Provider placeholders, may not be
  recognised, and reading them would download them: scan folders whose files
  are on this computer.
- It does not delete files, and it does not replace duplicates with links.
- It has no list of protected locations beyond the skipped folders above.
  Moving copies out of a program's own folder can break that program: scan
  your own documents, photos and downloads, not system or program folders.
- Up to 2,000 unreadable items are listed by name; all of them are counted.
- The undo puts files back by path. It does not restore a file's original
  creation date on Windows when the file had to be copied across drives.

## Download

From the [latest release](https://github.com/RealAoss/twinsweep/releases/latest):

- **Windows 10 and 11:** `twinsweep-windows.exe`. Double-click it. Windows
  SmartScreen may say it protected your PC, because the app is not signed:
  choose *More info*, then *Run anyway*. The window uses Microsoft Edge
  WebView2, which Windows 10 and 11 already have.
  If **Smart App Control** is on (Windows 11: *Windows Security → App &
  browser control*), it blocks unsigned apps outright and offers no
  *Run anyway*. The app is not code-signed yet, so with Smart App Control
  on, use [Run from source](#run-from-source) instead.
- **macOS (Apple silicon, M1 and later):** `twinsweep-macos-apple-silicon.zip`.
- **macOS (Intel):** `twinsweep-macos-intel.zip`.

  Unzip it and move `twinsweep.app` to Applications. The app is not notarised by
  Apple, so the first time macOS refuses to open it: open *System Settings →
  Privacy & Security*, scroll down and click *Open Anyway* (on older macOS,
  right-click the app and choose *Open*).

Every build is made from this repository by
[GitHub Actions](.github/workflows/build.yml), and the release page lists
which commit it came from.

## Run from source

Python 3.10 or newer. twinsweep itself uses only the standard library;
`pywebview` is needed only for the desktop window:

```
pip install "twinsweep[window] @ git+https://github.com/RealAoss/twinsweep"
twinsweep
```

Without `pywebview` (or with `twinsweep --browser`) the same page opens in
your default browser, served from `127.0.0.1` only. That local server answers
only requests that carry a random token made for each run, so other web
pages cannot use it. The browser has no folder picker: type or paste folder
paths instead.

## Build the apps yourself

```
pip install . "pywebview>=5" "pyinstaller>=6.10"
pyinstaller packaging/twinsweep.spec
```

The result is `dist/twinsweep.exe` on Windows and `dist/twinsweep.app` on
macOS. PyInstaller does not cross-compile: build the Windows app on Windows
and the macOS app on a Mac. Run the tests with
`python -m unittest discover -s tests`.

## Privacy

This program will not transfer any information to other networked systems
unless specifically requested by the user or the person installing or
operating it.

The only network request twinsweep makes is the update check, and only
when you click *Check for updates*: one request to
`https://api.github.com/repos/RealAoss/twinsweep/releases/latest`. It sends
nothing but the request itself (with the app version in the `User-Agent`
header, for example `twinsweep/0.2.0`); none of your files, paths or scan
results. Nothing is sent at start-up.

It reads the folders you choose, on this computer only, and writes only the
destination folder and its log. Scan results stay in memory and are gone
when you close the window. The list of folders you added and the interface
language may be remembered in the page's local storage, on this computer.

## Uninstall

twinsweep is not installed into the system and changes no system settings.

- **Windows:** delete `twinsweep-windows.exe`.
- **macOS:** drag `twinsweep.app` from Applications to the Trash.
- **From source:** `pip uninstall twinsweep`.

## License

MIT
