"""Write the Windows version resource PyInstaller puts into an exe.

usage: version_info.py <name> <version> <output file>
"""
import sys
from pathlib import Path

TEMPLATE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', '{name}'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', '{name}'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', 'DCS-Bindings'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

name, version, target = sys.argv[1:4]
numbers = tuple(([int(part) for part in version.split(".")] + [0, 0, 0, 0])[:4])
Path(target).write_text(TEMPLATE.format(name=name, version=version, numbers=numbers),
                        encoding="utf-8")
