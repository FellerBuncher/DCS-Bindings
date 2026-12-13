# PyInstaller recipe for both exes. build.ps1 names the exe and its entry script.
import os
import re
from pathlib import Path

root = Path(SPECPATH).parent
name, entry = os.environ["DCSKB_EXE"], os.environ["DCSKB_ENTRY"]

a = Analysis(
    [str(root / entry)],
    pathex=[str(root)],
    datas=[(str(root / "dcskb" / "data"), "dcskb/data")],
    hiddenimports=["lupa.lua51"],
    excludes=["pytest", "tkinter", "cv2", "numpy", "PySide6.QtWebEngineCore",
              "PySide6.QtWebEngineWidgets", "PySide6.QtQml", "PySide6.QtQuick"],
)

# Qt parts these widget windows never use: software OpenGL, QML, the on-screen keyboard and the
# translations of Qt's own dialogs.
unused = re.compile(r"opengl32sw|Qt6(Quick|Qml|OpenGL|VirtualKeyboard)|virtualkeyboard"
                    r"|PySide6[\\/]translations", re.IGNORECASE)
a.binaries = [item for item in a.binaries if not unused.search(item[0])]
a.datas = [item for item in a.datas if not unused.search(item[0])]

exe = EXE(
    PYZ(a.pure),
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=name,
    console=False,
    upx=False,          # packed exes are often flagged by antivirus programs
    icon=str(root / "dcskb" / "data" / "app.ico"),
    version=str(root / "build" / f"{name}.version"),
)
