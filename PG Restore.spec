# PyInstaller spec for PG Restore (folder build that the installer then packs into Setup.exe).
# Run through build_setup.bat, or by hand:  pyinstaller --noconfirm --clean "PG Restore.spec"
import os
import sys

from PyInstaller.utils.hooks import collect_all

sys.path.insert(0, SPECPATH)
import pgcore  # noqa: E402  (only for the version number)

ver = pgcore.APP_VERSION
vt = tuple((list(int(x) for x in ver.split(".")) + [0, 0, 0, 0])[:4])

# Windows "Details" tab of the exe
os.makedirs(os.path.join(SPECPATH, "build"), exist_ok=True)
version_file = os.path.join(SPECPATH, "build", "version_info.txt")
with open(version_file, "w", encoding="utf-8") as f:
    f.write(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={vt}, prodvers={vt}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{pgcore.APP_AUTHOR}'),
      StringStruct('FileDescription', '{pgcore.APP_NAME}'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', '{pgcore.APP_NAME}'),
      StringStruct('OriginalFilename', '{pgcore.APP_NAME}.exe'),
      StringStruct('ProductName', '{pgcore.APP_NAME}'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""")

ctk_datas, ctk_binaries, ctk_hidden = collect_all("customtkinter")

a = Analysis(
    ["pg_restore_gui.py"],
    pathex=[SPECPATH],
    binaries=ctk_binaries,
    datas=[
        ("assets/app.ico", "assets"),
        ("assets/icon_dark.png", "assets"),
        ("assets/icon_light.png", "assets"),
        ("assets/logo_dark.png", "assets"),
        ("assets/logo_light.png", "assets"),
    ] + ctk_datas,
    hiddenimports=ctk_hidden + ["PIL._tkinter_finder"],
    excludes=["numpy", "matplotlib", "pandas", "scipy", "unittest", "pydoc_data"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PG Restore",
    console=False,
    icon="assets/app.ico",
    version=version_file,
    upx=False,  # UPX-packed exes trigger antivirus false positives
)
coll = COLLECT(exe, a.binaries, a.datas, name="PG Restore", upx=False)
