# PyInstaller spec: one windowed app for Windows (twinsweep.exe) and macOS (twinsweep.app).
# Build from the repository root:  pyinstaller packaging/twinsweep.spec
import re
import sys

root = SPECPATH + "/.."
with open(root + "/src/twinsweep/__init__.py", encoding="utf-8") as fh:
    VERSION = re.search(r'__version__ = "([^"]+)"', fh.read()).group(1)

a = Analysis(
    [root + "/packaging/launch.py"],
    pathex=[root + "/src"],
    datas=[(root + "/src/twinsweep/ui", "twinsweep/ui")],
    hiddenimports=["twinsweep.api", "twinsweep.app"],
    excludes=["tkinter", "unittest", "pydoc"],
)
pyz = PYZ(a.pure)
icon = root + ("/packaging/twinsweep.icns" if sys.platform == "darwin" else "/packaging/twinsweep.ico")

if sys.platform == "darwin":
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="twinsweep", console=False, icon=icon)
    coll = COLLECT(exe, a.binaries, a.datas, name="twinsweep")
    app = BUNDLE(
        coll,
        name="twinsweep.app",
        icon=icon,
        bundle_identifier="io.github.realaoss.twinsweep",
        info_plist={
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
            "LSApplicationCategoryType": "public.app-category.utilities",
        },
    )
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="twinsweep", console=False, icon=icon,
              upx=False, version=None)
