"""내려받는 설치 파일 (PCRemoteTouchpad.exe).

안에 프로그램 폴더(payload.zip)가 들어 있음. 실행하면 임시 폴더에 풀고 그 안의 프로그램을 --setup으로 실행.
설치되는 프로그램은 한 파일짜리가 아니라 폴더 형태 → 서비스·낮은 권한 프로세스가 실행할 때마다
임시 폴더에 풀지 않아도 됨 (윈도우가 임시 파일을 지워서 멈추는 일, 낮은 권한에서 쓰기 못 하는 문제 없음).
"""
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

APP = "PC Remote Touchpad"


def msg(text):
    try:
        ctypes.windll.user32.MessageBoxW(None, text, APP, 0x30 | 0x40000)
    except Exception:
        pass


def main():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    payload = os.path.join(base, "payload.zip")
    d = tempfile.mkdtemp(prefix="PCRemoteTouchpad-setup-")
    try:
        with zipfile.ZipFile(payload) as z:
            z.extractall(d)
        exe = os.path.join(d, "PCRemoteTouchpad", "PCRemoteTouchpad.exe")
        args = sys.argv[1:]
        if not any(a.startswith("--write-version") for a in args):
            args = ["--setup", *args]
        return subprocess.call([exe, *args])
    except Exception as e:
        msg(f"설치 파일을 풀지 못했어요 / Couldn't unpack the installer:\n{e}")
        return 1
    finally:
        for _ in range(10):
            try:
                shutil.rmtree(d)
                break
            except OSError:
                time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
