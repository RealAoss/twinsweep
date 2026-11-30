# Changelog

## 0.2.0 - 2026-12-01

- Full Arabic interface with a right-to-left layout, and a language switch
  (English / العربية). Arabic is chosen by default when the system language
  is Arabic; the choice is remembered. Counts use Arabic plural forms, sizes
  and dates are formatted for the chosen language, with Western digits.
- Error messages and the reasons a file was skipped now carry a stable code,
  so the window shows them in the chosen language.
- "Check for updates" button: one request to the GitHub releases API, only
  when clicked. It can open the twinsweep release page in your browser.
- Screenshots in the README.

## 0.1.0 - 2026-11-30

First version: scan one or more folders for files with identical content
(size, then the first 64 KB, then full SHA-256), choose which copy to keep,
move the extra copies into a folder with a `twinsweep-log.json`, and undo a
move from that log. Windows and macOS apps built by GitHub Actions.
