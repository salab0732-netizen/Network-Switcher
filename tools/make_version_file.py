# -*- coding: utf-8 -*-
"""يولّد ملف Version Resource لـ PyInstaller من nsw.VERSION (المصدر الوحيد لرقم الإصدار).

الاستعمال: python tools/make_version_file.py build/version_info.txt   ⇒ يطبع رقم الإصدار
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from nsw import VERSION, APP_NAME  # noqa: E402


def main(out):
    parts = [int(x) for x in VERSION.split(".")] + [0, 0, 0]
    t = tuple(parts[:4])
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'DTW ELBAYADH'),
      StringStruct('FileDescription', '{APP_NAME}'),
      StringStruct('FileVersion', '{VERSION}'),
      StringStruct('InternalName', 'NetworkSwitcher'),
      StringStruct('LegalCopyright', 'DTW ELBAYADH / STT / DEV2026'),
      StringStruct('OriginalFilename', 'NetworkSwitcher.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.write(text)
    print(VERSION)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "build/version_info.txt")
