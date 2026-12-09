"""factory 이미지를 설정 저장 영역(NVS) 앞뒤 두 조각으로 나눠요.

웹 설치(esp-web-tools)는 받은 이미지가 덮는 범위를 통째로 지우고 쓰기 때문에,
factory 이미지 하나(0x0부터 끝까지)를 그대로 쓰면 그 사이에 있는 NVS(와이파이, 봇, 등록 정보)까지 지워져요.
NVS를 건너뛰게 두 조각으로 나누면 USB로 업데이트해도 설정이 그대로 남아요.
(처음 설치할 때 '기기 지우기'를 체크하면 전체를 지우고 쓰니까 새 보드도 문제없어요.)

사용: python3 tools/split_factory.py docs/firmware/pcpower-factory.bin docs/firmware docs/manifest.json [파일 이름 앞부분]
      (실험 채널: … docs/firmware/pcpower-exp-factory.bin docs/firmware docs/manifest-exp.json pcpower-exp)
"""
import json
import struct
import sys

src, outdir, manifest = sys.argv[1], sys.argv[2], sys.argv[3]
prefix = sys.argv[4] if len(sys.argv) > 4 else "pcpower"
img = open(src, "rb").read()

nvs = None
table = img[0x8000:0x8C00]
for i in range(0, len(table), 32):
    e = table[i:i + 32]
    if e[:2] != b"\xaa\x50":
        break
    ptype, sub = e[2], e[3]
    off, size = struct.unpack("<II", e[4:12])
    if ptype == 1 and sub == 2:          # data / nvs
        nvs = (off, size)
        break
if not nvs:
    sys.exit("NVS partition not found")
start, end = nvs[0], nvs[0] + nvs[1]
assert img[start:end] == b"\xff" * (end - start), "factory image has data inside NVS"

head, tail = img[:start], img[end:]
open(f"{outdir}/{prefix}-boot.bin", "wb").write(head)
open(f"{outdir}/{prefix}-main.bin", "wb").write(tail)
assert head + b"\xff" * (end - start) + tail == img

m = json.load(open(manifest, encoding="utf-8"))
m["builds"] = [{"chipFamily": "ESP32-C3", "parts": [
    {"path": f"firmware/{prefix}-boot.bin", "offset": 0},
    {"path": f"firmware/{prefix}-main.bin", "offset": end},
]}]
json.dump(m, open(manifest, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(f"NVS 0x{start:X}-0x{end:X} 건너뜀: boot {len(head)} B @0x0, main {len(tail)} B @0x{end:X}")
