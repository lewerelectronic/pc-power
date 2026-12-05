"""빌드한 펌웨어를 GitHub Pages(docs/)의 안정/실험 채널에 반영해요. (firmware.yml에서 실행)

FW_STABLE = true  → 안정 채널: pcpower-*.bin, manifest.json, ota.json 맨 위
                    + 실험 채널도 같은 파일을 가리키게 (실험 채널은 '안정·실험 중 최신')
FW_STABLE = false → 실험 채널만: pcpower-exp-*.bin, manifest-exp.json, ota.json의 "exp"
                    (안정 채널 보드는 영향 없음)

사용: python3 tools/publish_firmware.py firmware/.pio/build/pcpower firmware/PCPowerSwitch/PCPowerSwitch.ino [docs]
"""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

build, ino = sys.argv[1], sys.argv[2]
docs = sys.argv[3] if len(sys.argv) > 3 else "docs"
src = open(ino, encoding="utf-8").read()
ver = re.search(r'FW_VERSION = "([^"]+)"', src).group(1)
stable = re.search(r"bool FW_STABLE = (true|false)", src).group(1) == "true"
fw = os.path.join(docs, "firmware")
prefix = "pcpower" if stable else "pcpower-exp"
man_path = os.path.join(docs, "manifest.json" if stable else "manifest-exp.json")

shutil.copyfile(os.path.join(build, "firmware.factory.bin"), os.path.join(fw, f"{prefix}-factory.bin"))
shutil.copyfile(os.path.join(build, "firmware.bin"), os.path.join(fw, f"{prefix}-app.bin"))

# manifest (웹 설치): 없으면 안정 채널 것을 본으로
base = man_path if os.path.exists(man_path) else os.path.join(docs, "manifest.json")
m = json.load(open(base, encoding="utf-8"))
m["version"], m["stable"] = ver, stable
json.dump(m, open(man_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
subprocess.check_call([sys.executable, os.path.join(os.path.dirname(__file__), "split_factory.py"),
                       os.path.join(fw, f"{prefix}-factory.bin"), fw, man_path, prefix])

# ota.json (텔레그램 🔄 업데이트)
app = open(os.path.join(fw, f"{prefix}-app.bin"), "rb").read()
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

print(f"{'stable' if stable else 'experimental'} channel ← v{ver} ({len(app)} bytes, md5 {info['md5']})")
