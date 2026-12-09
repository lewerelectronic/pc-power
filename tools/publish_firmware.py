"""빌드한 펌웨어를 GitHub Pages(docs/)의 안정/실험 채널에 반영해요. (firmware.yml에서 실행)

FW_STABLE = true  → 안정 채널: pcpower-*.bin, manifest.json, ota.json 맨 위
                    + 실험 채널도 같은 파일을 가리키게 (실험 채널은 '안정과 실험 중 최신')
FW_STABLE = false → 실험 채널만: pcpower-exp-*.bin, manifest-exp.json, ota.json의 "exp"
                    (안정 채널 보드는 영향 없음)

원격 업데이트(ota.json + *-app.bin)는 2.4.3부터 서명된 파일만 올려요.
  - CI(서명 없음): 웹 설치 파일(boot/main/factory, manifest)만 바꾸고 ota.json과 *-app.bin은 그대로 둠
  - 주인이 PC에서 서명한 파일이 있을 때: --signed-app 으로 넘기면 펌웨어 속 공개키로 서명을 확인한 뒤 반영
    (개인키는 저장소에 없음. 서명은 tools/sign_firmware.py 또는 오프라인 서명 페이지로 주인 PC에서만)

사용: python3 tools/publish_firmware.py firmware/.pio/build/pcpower firmware/PCPowerSwitch/PCPowerSwitch.ino [docs] [--signed-app 서명된.bin]
"""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

args = sys.argv[1:]
signed_app = None
if "--signed-app" in args:
    i = args.index("--signed-app")
    signed_app = args[i + 1]
    del args[i:i + 2]
build, ino = args[0], args[1]
docs = args[2] if len(args) > 2 else "docs"
src = open(ino, encoding="utf-8").read()
ver = re.search(r'FW_VERSION = "([^"]+)"', src).group(1)
stable = re.search(r"bool FW_STABLE = (true|false)", src).group(1) == "true"
fw = os.path.join(docs, "firmware")
prefix = "pcpower" if stable else "pcpower-exp"
man_path = os.path.join(docs, "manifest.json" if stable else "manifest-exp.json")

shutil.copyfile(os.path.join(build, "firmware.factory.bin"), os.path.join(fw, f"{prefix}-factory.bin"))

# manifest (웹 설치): 없으면 안정 채널 것을 본으로
base = man_path if os.path.exists(man_path) else os.path.join(docs, "manifest.json")
m = json.load(open(base, encoding="utf-8"))
m["version"], m["stable"] = ver, stable
json.dump(m, open(man_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
subprocess.check_call([sys.executable, os.path.join(os.path.dirname(__file__), "split_factory.py"),
                       os.path.join(fw, f"{prefix}-factory.bin"), fw, man_path, prefix])

# ota.json (텔레그램 🔄 업데이트): 서명된 앱 이미지가 있을 때만
if not signed_app:
    print(f"web install ← v{ver} ({'stable' if stable else 'experimental'}). "
          "OTA (ota.json) unchanged: sign the app image on the owner's PC and publish it with --signed-app")
    sys.exit(0)


def board_pubkey(source):
    """펌웨어 소스의 OTA_PUBKEY 문자열 → PEM"""
    m = re.search(r"OTA_PUBKEY\[\]\s*=\s*((?:\s*\"[^\"]*\")+)\s*;", source)
    return "".join(re.findall(r'"([^"]*)"', m.group(1))).replace("\\n", "\n").encode()


def verify_signed(data, pem):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.exceptions import InvalidSignature
    if len(data) <= 512 or data[0] != 0xE9:
        return False
    fw_part, block = data[:-512], data[-512:]
    if block[0] != 0x30:
        return False
    n = 2 + block[1] if block[1] < 0x80 else 3 + block[2]
    if any(block[n:]):
        return False
    try:
        serialization.load_pem_public_key(pem).verify(block[:n], fw_part, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


app = open(signed_app, "rb").read()
if not verify_signed(app, board_pubkey(src)):
    sys.exit("signed app image: signature check FAILED (not signed with the board's key). Nothing published to OTA.")
shutil.copyfile(signed_app, os.path.join(fw, f"{prefix}-app.bin"))
info = {"version": ver, "stable": stable, "file": f"{prefix}-app.bin", "size": len(app),
        "md5": hashlib.md5(app).hexdigest()}
ota_path = os.path.join(fw, "ota.json")
ota = json.load(open(ota_path, encoding="utf-8")) if os.path.exists(ota_path) else {}
if stable:
    ota = dict(info)
    ota["exp"] = dict(info)
    exp_man = copy.deepcopy(json.load(open(man_path, encoding="utf-8")))
    json.dump(exp_man, open(os.path.join(docs, "manifest-exp.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=2)
else:
    ota["exp"] = info
json.dump(ota, open(ota_path, "w", encoding="utf-8"), indent=2)

if stable:     # 페이지 아래쪽 버전 표시는 안정 버전 기준
    p = os.path.join(docs, "index.html")
    html = open(p, encoding="utf-8").read()
    html = re.sub(r'<span id="pageVer">v[^<]*<', f'<span id="pageVer">v{ver}<', html)
    open(p, "w", encoding="utf-8").write(html)

print(f"{'stable' if stable else 'experimental'} channel ← v{ver} ({len(app)} bytes, md5 {info['md5']}, signature OK)")
