"""설치·업데이트·제거 (1.3~ 서비스 방식).

설치 흐름
  1) 사용자 권한: 확인 창 → 예전(1.2.x) 링크·중계 키를 읽어 둠 (폰 홈 화면 아이콘이 그대로 동작하게)
  2) 관리자 권한(UAC 한 번): 서비스 멈춤 → 실행 중인 트레이·예전 버전 끔 → 프로그램을 Program Files로 복사
     → 데이터 폴더(권한 잠금)에 링크·키 저장 → 방화벽 → 서비스 등록·시작
  3) 다시 사용자 권한: 트레이 자동 실행 등록·시작 메뉴 바로가기 → 트레이 실행 (관리자 권한 아님)
"""
import base64
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import relay
import store
import winsys

log = logging.getLogger("setup")

RULE_NAME = winsys.RULE_NAME
CREATE_NO_WINDOW = 0x08000000


def current_dir():
    return os.path.dirname(os.path.abspath(sys.executable))


def running_from_program_dir():
    return os.path.normcase(current_dir()) == os.path.normcase(store.program_dir())


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


# ---------- 1.2.x에서 옮겨 올 것 (사용자 권한으로 읽음) ----------
def collect_migration():
    k = store.load_old_secret()
    turn = None
    try:
        tk = relay.TurnKey(store.old_user_dir())          # 사용자 DPAPI로 잠겨 있음 → 이 사용자만 풀 수 있음
        if tk.configured:
            turn = [tk.kid, tk.secret]
    except Exception as e:
        log.info("old relay key not migrated: %s", e)
    if not k and not turn:
        return None
    fd, path = tempfile.mkstemp(prefix="pcrt-", suffix=".json")      # 사용자 임시 폴더 (그 사용자·관리자만)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"k": _b64(k) if k else None, "turn": turn}, f)
    return path


def _read_migration(path):
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        log.info("no migration data: %s", e)
        return {}
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---------- 관리자 작업 ----------
def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=60)
    return r.returncode


def kill_under(folder):
    """이 폴더 안 실행 파일로 돌고 있는 프로세스를 끔 (자기 자신 빼고)."""
    p = os.path.join(folder, "").replace("'", "''")
    ps = (f"Get-Process | Where-Object {{ $_.Path -and $_.Path.StartsWith('{p}', "
          f"[System.StringComparison]::OrdinalIgnoreCase) -and $_.Id -ne {os.getpid()} }} | Stop-Process -Force")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       creationflags=CREATE_NO_WINDOW, timeout=30, capture_output=True)
    except Exception as e:
        log.warning("kill failed: %s", e)


def replace_dir(src, dst):
    tmp, old = dst + ".new", dst + ".old"
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp)
    if os.path.exists(dst):
        shutil.rmtree(old, ignore_errors=True)
        for i in range(20):
            try:
                os.rename(dst, old)
                break
            except OSError:
                kill_under(dst)
                time.sleep(0.5)
        else:
            raise OSError("program folder is in use")
    os.rename(tmp, dst)
    shutil.rmtree(old, ignore_errors=True)


def add_firewall_rule_admin(exe):
    fw = "netsh advfirewall firewall"
    _run(f'{fw} delete rule name=all program="{exe}"')
    _run(f'{fw} delete rule name="{RULE_NAME}"')
    rc = _run(f'{fw} add rule name="{RULE_NAME}" dir=in action=allow protocol=UDP program="{exe}" profile=any')
    log.info("firewall rule %s", "added" if rc == 0 else f"failed ({rc})")
    return rc == 0


def _setup_logging():
    try:
        os.makedirs(store.log_dir(), exist_ok=True)
        h = logging.FileHandler(os.path.join(store.log_dir(), "setup.log"), encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logging.getLogger().addHandler(h)
        logging.getLogger().setLevel(logging.INFO)
    except Exception:
        pass


def setup_elevated(mig_path=None, secret=None, version="?"):
    """관리자 권한으로 실행됨. 성공하면 0."""
    import winsvc
    _setup_logging()
    log.info("setup v%s from %s", version, current_dir())
    src, dst = current_dir(), store.program_dir()
    mig = _read_migration(mig_path)
    try:
        if not winsvc.stop_service(30):
            log.warning("service did not stop in time")
        winsys.ask_running_instance_to_quit(wait_s=8)          # 트레이 (1.3) / 예전 1.2.x
        kill_under(dst)
        kill_under(store.old_user_dir())
        if os.path.normcase(src) != os.path.normcase(dst):
            replace_dir(src, dst)
            log.info("copied program to %s", dst)
        store.secure_dirs()
        if secret:
            store.save_secret(secret)
            log.info("link set from command line")
        elif not store.load_secret():
            k = _unb64(mig["k"]) if mig.get("k") else None
            store.save_secret(k if k and len(k) == 32 else secrets.token_bytes(32))
            log.info("link %s", "kept from the previous version" if k else "made")
        tk = relay.TurnKey(store.data_dir(), machine=True)
        if not tk.configured and mig.get("turn"):
            tk.save(*mig["turn"])
            log.info("relay key moved from the previous version")
        add_firewall_rule_admin(store.program_exe())
        winsvc.install_service(store.program_exe())
        if not winsvc.start_service(30):
            log.error("service did not start")
            return 3
        log.info("setup done")
        return 0
    except Exception:
        log.exception("setup failed")
        return 2


def uninstall_elevated():
    import winsvc
    _setup_logging()
    log.info("uninstall")
    try:
        winsvc.stop_service(30)
        winsvc.delete_service()
    except Exception:
        log.exception("service removal")
    _run(f'netsh advfirewall firewall delete rule name="{RULE_NAME}"')
    d = store.program_dir()
    kill_under(d)
    for f in (store.LINK_FILE, relay.FILE, store.SIGNAL_FILE):     # 비밀값부터 확실히 지움
        try:
            os.remove(os.path.join(store.data_dir(), f))
        except OSError:
            pass
    for h in list(logging.getLogger().handlers):            # 로그 파일을 잡고 있으면 폴더가 안 지워져서
        if isinstance(h, logging.FileHandler) and os.path.normcase(h.baseFilename).startswith(
                os.path.normcase(store.data_dir())):
            logging.getLogger().removeHandler(h)
            h.close()
    shutil.rmtree(store.data_dir(), ignore_errors=True)
    subprocess.Popen(["cmd.exe", "/c", f'timeout /t 3 /nobreak >nul & rmdir /s /q "{d}"'],
                     creationflags=CREATE_NO_WINDOW, close_fds=True)
    return 0


# ---------- 사용자 쪽 흐름 ----------
def run_setup(t, korean, version, yes=False):
    """다운로드한 프로그램을 실행하면 여기로. 끝나면 트레이를 띄움."""
    import winsvc
    updating = winsvc.service_exists() or os.path.exists(store.program_exe())
    q = (t["svc_update_q"].format(v=version) if updating else t["svc_install_q"])
    if not yes and winsys.msgbox(q, t["app"], winsys.MB_YESNO | winsys.MB_ICONINFO) != winsys.IDYES:
        return 1
    mig = collect_migration()
    try:
        if winsys.is_admin():
            rc = setup_elevated(mig, version=version)
            mig = None
        else:
            args = ["--setup-elevated", "--lang", "ko" if korean else "en"]
            if mig:
                args += ["--mig", mig]
            rc = winsys.run_elevated_wait(os.path.abspath(sys.executable), args)
    finally:
        if mig:
            try:
                os.remove(mig)
            except OSError:
                pass
    if rc is None:
        winsys.msgbox(t["svc_need_admin"], t["app"], winsys.MB_ICONWARN)
        return 1
    if rc != 0:
        winsys.msgbox(t["install_fail"].format(e=f"code {rc} — {store.log_dir()}\\setup.log"), t["app"], winsys.MB_ICONWARN)
        return rc
    exe = store.program_exe()
    try:
        winsys.set_autostart(True, exe)                 # 같은 이름이라 예전(1.2.x) 자동 실행을 덮어씀
        winsys.make_shortcut(exe, korean)
    except Exception as e:
        log.warning("autostart/shortcut: %s", e)
    try:            # 예전(1.2.x) 프로그램 파일만 지움. link.json·turn.json은 남겨 둠 → 안정 버전으로 돌아가도 같은 링크
        os.remove(os.path.join(store.old_user_dir(), store.EXE_NAME))
    except OSError:
        pass
    winsys.launch(exe, "--installed")
    return 0
