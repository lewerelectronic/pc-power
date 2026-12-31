"""서비스 방식(1.3~)의 저장 위치와 비밀값 보관.

- 프로그램:  C:\\Program Files\\PCRemoteTouchpad\\   (관리자만 바꿀 수 있는 곳 — 최고 권한 서비스가 여기서 실행됨)
- 데이터:    C:\\ProgramData\\PCRemoteTouchpad\\      (SYSTEM·관리자만 읽기/쓰기, 일반 사용자 접근 불가)
    link.json  폰 링크 비밀값 (기기 DPAPI로 한 번 더 잠금)
    turn.json  클라우드플레어 중계 키 (기기 DPAPI)
    signal.json 신호 중계(클라우드플레어 Worker) 주소 + PC 키 (기기 DPAPI)
- 로그:      C:\\ProgramData\\PCRemoteTouchpad\\logs\\  (사용자도 읽기만 가능 — 비밀값은 로그에 안 남김)

예전(1.2.x) 방식은 %LOCALAPPDATA%\\PCRemoteTouchpad 에 프로그램·링크를 둠 → 설치할 때 링크를 옮겨 옴
(폰 홈 화면 아이콘이 그대로 동작하게).
"""
import base64
import json
import logging
import os
import subprocess
import sys
import time

log = logging.getLogger("store")

APP_ID = "PCRemoteTouchpad"
EXE_NAME = APP_ID + ".exe"
LINK_FILE = "link.json"
IS_WIN = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000

# SID로 지정 (윈도우 언어와 상관없이)
SID_SYSTEM = "*S-1-5-18"
SID_ADMINS = "*S-1-5-32-544"
SID_USERS = "*S-1-5-32-545"


def program_dir():
    base = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    return os.path.join(base, APP_ID)


def program_exe():
    return os.path.join(program_dir(), EXE_NAME)


def data_dir():
    if not IS_WIN:
        return os.path.join(os.path.expanduser("~"), ".pc-remote-touchpad", "service")
    return os.path.join(os.environ.get("ProgramData") or r"C:\ProgramData", APP_ID)


def log_dir():
    return os.path.join(data_dir(), "logs")


def old_user_dir():
    """1.2.x가 쓰던 폴더 (설치 시 링크를 옮겨 올 곳)."""
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), APP_ID)


def _icacls(*a):
    r = subprocess.run(["icacls", *a], capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=30)
    if r.returncode != 0:
        raise OSError(f"icacls failed ({r.returncode}): {r.stdout[-200:]!r}")


def secure_dirs():
    """데이터 폴더 권한: 상속 끊고 SYSTEM·관리자만. 로그 폴더만 사용자 읽기 허용. (관리자 권한 필요)"""
    d, ld = data_dir(), log_dir()
    os.makedirs(ld, exist_ok=True)
    if not IS_WIN:
        os.chmod(d, 0o700)
        return
    _icacls(d, "/inheritance:r", "/grant:r", f"{SID_SYSTEM}:(OI)(CI)F", f"{SID_ADMINS}:(OI)(CI)F")
    _icacls(ld, "/grant", f"{SID_USERS}:(OI)(CI)RX")


# ---------- 비밀값 ----------
def _protect(raw):
    if IS_WIN:
        import winsys
        return winsys.dpapi_protect(raw, machine=True), "machine"
    return raw, ""


def _unprotect(raw, how):
    if how:
        import winsys
        return winsys.dpapi_unprotect(raw)
    return raw


def load_secret(folder=None):
    """저장된 링크 비밀값 (32바이트). 없거나 깨졌으면 None."""
    p = os.path.join(folder or data_dir(), LINK_FILE)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        raw = _unprotect(base64.b64decode(d["k"]), d.get("dpapi"))
        return raw if len(raw) == 32 else None
    except FileNotFoundError:
        return None
    except Exception as e:
        log.warning("could not load link: %s", e)
        return None


def save_secret(secret, folder=None):
    folder = folder or data_dir()
    os.makedirs(folder, exist_ok=True)
    raw, how = _protect(secret)
    p = os.path.join(folder, LINK_FILE)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"k": base64.b64encode(raw).decode(), "dpapi": how, "at": int(time.time())}, f)
    os.replace(tmp, p)


def load_old_secret():
    """1.2.x의 링크 (%LOCALAPPDATA%\\PCRemoteTouchpad\\link.json, base64url 평문)."""
    try:
        with open(os.path.join(old_user_dir(), LINK_FILE), encoding="utf-8") as f:
            s = json.load(f)["k"]
        b = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
        return b if len(b) == 32 else None
    except Exception:
        return None


# ---------- 신호 중계 (클라우드플레어 Worker, 1.6~) ----------
SIGNAL_FILE = "signal.json"


def load_signal(folder=None):
    """(주소, PC 키 문자열) 또는 None."""
    p = os.path.join(folder or data_dir(), SIGNAL_FILE)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        key = _unprotect(base64.b64decode(d["k"]), d.get("dpapi")).decode()
        return (d["host"], key) if d.get("host") and key else None
    except FileNotFoundError:
        return None
    except Exception as e:
        log.warning("could not load signal relay: %s", e)
        return None


def save_signal(host, key, folder=None):
    folder = folder or data_dir()
    os.makedirs(folder, exist_ok=True)
    raw, how = _protect(key.encode())
    p = os.path.join(folder, SIGNAL_FILE)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"host": host, "k": base64.b64encode(raw).decode(), "dpapi": how, "at": int(time.time())}, f)
    os.replace(p + ".tmp", p)


def clear_signal(folder=None):
    try:
        os.remove(os.path.join(folder or data_dir(), SIGNAL_FILE))
    except FileNotFoundError:
        pass


# ---------- 설정 (비밀 아님) ----------
SETTINGS_FILE = "settings.json"
DEFAULTS = {"logon_input": False}          # 로그인·잠금 화면 입력: 기본 꺼짐 (켤 때 관리자 확인)


def load_settings(folder=None):
    d = dict(DEFAULTS)
    try:
        with open(os.path.join(folder or data_dir(), SETTINGS_FILE), encoding="utf-8") as f:
            v = json.load(f)
        if isinstance(v, dict):
            d.update({k: v[k] for k in DEFAULTS if k in v})
    except (OSError, ValueError):
        pass
    return d


def save_settings(d, folder=None):
    folder = folder or data_dir()
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, SETTINGS_FILE)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)
