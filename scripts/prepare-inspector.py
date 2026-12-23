"""Extract official 7-Zip MSI as data using read-only MSI API; never install it."""
import ctypes
from ctypes import wintypes
import hashlib
from pathlib import Path
import subprocess
import httpx

ROOT=Path(__file__).resolve().parents[1]
directory=ROOT/".release-tools/inspector"
directory.mkdir(parents=True,exist_ok=True)
archive=directory/"7z2606-x64.msi"
if not archive.exists():
    with httpx.Client(timeout=60,trust_env=False,follow_redirects=True) as client:
        response=client.get("https://github.com/ip7z/7zip/releases/download/26.06/7z2606-x64.msi")
        response.raise_for_status()
        archive.write_bytes(response.content)
assert hashlib.sha256(archive.read_bytes()).hexdigest()=="6dc822569e777d9a3ecd5ffcbc22b55600af87e6c5d9810a64e8566cf5a4af9f"
msi=ctypes.WinDLL("msi")
handle=wintypes.UINT
msi.MsiOpenDatabaseW.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR,ctypes.POINTER(handle)]
msi.MsiDatabaseOpenViewW.argtypes=[handle,wintypes.LPCWSTR,ctypes.POINTER(handle)]
msi.MsiViewExecute.argtypes=[handle,handle]
msi.MsiViewFetch.argtypes=[handle,ctypes.POINTER(handle)]
msi.MsiRecordGetStringW.argtypes=[handle,wintypes.UINT,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
msi.MsiRecordReadStream.argtypes=[handle,wintypes.UINT,ctypes.c_void_p,ctypes.POINTER(wintypes.DWORD)]
database=handle()
assert msi.MsiOpenDatabaseW(str(archive),None,ctypes.byref(database))==0
def text(record,column):
    buffer=ctypes.create_unicode_buffer(2048)
    size=wintypes.DWORD(2047)
    assert msi.MsiRecordGetStringW(record,column,buffer,ctypes.byref(size))==0
    return buffer.value
def rows(query):
    view=handle()
    assert msi.MsiDatabaseOpenViewW(database,query,ctypes.byref(view))==0
    assert msi.MsiViewExecute(view,0)==0
    try:
        record=handle()
        while msi.MsiViewFetch(view,ctypes.byref(record))==0:
            try:yield record
            finally:msi.MsiCloseHandle(record)
    finally:msi.MsiCloseHandle(view)
try:
    for record in rows("SELECT `Name`,`Data` FROM `_Streams`"):
        name=text(record,1)
        if not name.lower().endswith(".cab"):continue
        assert Path(name).name==name
        cabinet=directory/name
        with cabinet.open("wb") as output:
            while True:
                buffer=ctypes.create_string_buffer(65536)
                size=wintypes.DWORD(65536)
                assert msi.MsiRecordReadStream(record,2,buffer,ctypes.byref(size))==0
                if not size.value:break
                output.write(buffer.raw[:size.value])
        subprocess.run(["expand.exe",str(cabinet),"-F:*",str(directory)],check=True,stdout=subprocess.DEVNULL)
    for record in rows("SELECT `File`,`FileName` FROM `File`"):
        identifier,name=text(record,1),text(record,2).split("|")[-1]
        if name in {"7z.exe","7z.dll"}:
            source=directory/identifier
            target=directory/name
            if source!=target:source.replace(target)
finally:msi.MsiCloseHandle(database)
assert (directory/"7z.exe").is_file() and (directory/"7z.dll").is_file()
print("Official inspector extracted read-only; no MSI/NSIS installer was executed.")
