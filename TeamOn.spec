# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['team_on.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TeamOn',
    # Elevation is load-bearing, not hardening: UIPI discards input injected by
    # a medium-integrity process whenever an elevated window owns the
    # foreground, and SendInput still reports success. Without the
    # requireAdministrator manifest this option generates, every pulse sent
    # while an admin console has focus is dropped and presence goes idle.
    uac_admin=True,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
