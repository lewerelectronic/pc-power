# Signed OTA: 2.4.3 installs only images signed with the owner's key
from simlib import *
import hashlib, os
fails = []
def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what); (None if ok else fails.append(what))
FX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")

# Only good.bin (an image signed with the real owner key) is kept in the repo; the bad ones are made from it here.
def make_fixtures():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    good = open(os.path.join(FX, "good.bin"), "rb").read()
    img = good[:-512]
    t = bytearray(good); t[len(img) // 2] ^= 0x01
    sig = ec.generate_private_key(ec.SECP256R1()).sign(img, ec.ECDSA(hashes.SHA256()))   # a throwaway key
    for name, data in (("unsigned.bin", img), ("tampered.bin", bytes(t)),
                       ("otherkey.bin", img + sig + bytes(512 - len(sig)))):
        open(os.path.join(FX, name), "wb").write(data)
make_fixtures()
BASE = "https://lewerelectronic.github.io/pc-power/firmware/"
def ota_state(fname):
    data = open(os.path.join(FX, fname), "rb").read()
    ota = {"version": "2.4.1", "stable": True, "file": "pcpower-app.bin", "size": 1, "md5": "0" * 32,
           "exp": {"version": "9.9.9", "stable": False, "file": "x.bin", "size": len(data), "md5": hashlib.md5(data).hexdigest()}}
    return base_state(web={BASE + "ota.json": json.dumps(ota), BASE + "x.bin": "file:" + os.path.join(FX, fname)})
def attempt(fname):
    return run(ota_state(fname), [wait(4000), msg("🔄 업데이트"), wait(3000), {"op": "cb", "data": "upd", "mid": -1}, wait(5000)])

r = attempt("good.bin")
check(any(e["t"] == "ota_sig_ok" for e in r.ev) and r.kinds("restart"), "correctly signed image: installed and restarted")
# the sim restarts into the same 2.4.3 binary, so the board reports it as a rollback of 9.9.9 (proves the record was written)
check(r.state["nvs"].get("otaBad") == "9.9.9", "update record written before restart (seen on the next boot)")
for f, what in [("unsigned.bin", "unsigned image (like a 2.4.2 build)"), ("tampered.bin", "signed image with one byte changed"),
                ("otherkey.bin", "image signed with another key")]:
    r = attempt(f)
    t = r.sent(111)
    check(not r.kinds("restart") and "installed" not in r.state, what + ": refused, nothing installed")
    check(any("서명이 맞지 않는 펌웨어라 설치하지 않았어요" in x for x in t), what + ": owner told it wasn't an official file")
print("OTA", "PASS" if not fails else "FAIL %d" % len(fails))
