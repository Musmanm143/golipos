# -*- mode: python ; coding: utf-8 -*-
# GoliPOS — PyInstaller spec (Windows EXE)
# Build (asal Windows par):  build_exe.bat   ya   pyinstaller golipos.spec
# Output: dist/GoliPOS/GoliPOS.exe  (one-folder: data/ saath rehta hai,
# dukaan DB EXE ke saath wale data folder mein banti hai — backup asaan).
# Linux par ye spec sirf syntax-check hua hai; Windows EXE asal Windows par
# hi banega aur wahi test hoga (NOT TESTED yahan).

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('data/pakistan_medicines.csv', 'data'),
        ('data/catalogue_merges.csv', 'data'),
        ('data/catalogue_manifest.json', 'data'),
        ('data/SOURCES.md', 'data'),
        ('data/symptom-guidance-data.csv', 'data'),
        ('data/lab-guidance-data.csv', 'data'),
        ('data/fever-types-data.csv', 'data'),
        ('data/disease-guidance-data.csv', 'data'),
        # Urdu font bundle (baghair internet Nastaliq load)
        ('assets/fonts/NotoNastaliqUrdu-Regular.ttf', 'assets/fonts'),
        ('assets/fonts/NotoNastaliqUrdu-Bold.ttf', 'assets/fonts'),
        ('assets/fonts/LICENSE-NotoNastaliqUrdu.txt', 'assets/fonts'),
    ],
    hiddenimports=['core', 'features2'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='GoliPOS',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # pehle version mein console rakho taake error nazar aye
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='GoliPOS',
)
