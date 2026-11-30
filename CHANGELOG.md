# Changelog

## 0.1.0 - 2026-11-30

First version: scan one or more folders for files with identical content
(size, then the first 64 KB, then full SHA-256), choose which copy to keep,
move the extra copies into a folder with a `twinsweep-log.json`, and undo a
move from that log. Windows and macOS apps built by GitHub Actions.
