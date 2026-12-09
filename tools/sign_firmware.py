#!/usr/bin/env python3
"""켜 Kit 펌웨어 서명 (원격 업데이트용).

펌웨어 2.4.3부터 보드는 서명이 맞는 앱 이미지만 원격 업데이트로 설치해요.
이 스크립트는 주인 PC에서만 돌려요. 개인키는 저장소, 메신저, 클라우드에 올리지 마세요.

  python sign_firmware.py pcpower-exp-app.bin --key kyeo_ota_private_key.pem
      → pcpower-exp-app.signed.bin 과 ota.json에 넣을 md5, size를 보여 줘요 (암호는 물어봄)

형식: 원래 이미지 + 512바이트 칸(ECDSA P-256 / SHA-256 DER 서명 + 0으로 채움).
arduino-esp32 Update 라이브러리(installSignature + UpdaterECDSAVerifier)와 bin_signing.py가 쓰는 형식과 같아요.
필요한 것: Python 3, pip install cryptography
"""
import argparse, getpass, hashlib, json, os, sys

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.exceptions import InvalidSignature
except ImportError:
    sys.exit("cryptography 패키지가 필요해요: pip install cryptography")

SIG_BLOCK = 512
# 보드 펌웨어(OTA_PUBKEY)에 들어 있는 공개키. 다른 키로 서명하면 보드가 거절하니까 미리 막음
BOARD_PUBKEY = b"""-----BEGIN PUBLIC KEY-----
MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEIIS8YL76g6NrBVcqwHIp7d69tGuq
wYjEERaOPa/pTrxoYEFJk9qgYcbOUBAyPgoAZ2QUdbv3b8XqJCvknxC19A==
-----END PUBLIC KEY-----
"""


def der_len(block):
    """512바이트 칸 맨 앞 DER SEQUENCE 길이 (보드 쪽 Updater_Signing.cpp와 같은 방식)"""
    if len(block) < 2 or block[0] != 0x30:
        return None
    if block[1] < 0x80:
        return 2 + block[1]
    if block[1] == 0x81:
        return 3 + block[2]
    return None


def verify(pub, data):
    if len(data) <= SIG_BLOCK:
        return False
    fw, block = data[:-SIG_BLOCK], data[-SIG_BLOCK:]
    n = der_len(block)
    if not n or any(block[n:]):
        return False
    try:
        pub.verify(block[:n], fw, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False


def main():
    ap = argparse.ArgumentParser(description="켜 Kit 펌웨어 서명")
    ap.add_argument("bin", help="서명할 앱 이미지 (.bin)")
    ap.add_argument("--key", required=True, help="개인키 (.pem, 암호로 잠긴 PKCS8)")
    ap.add_argument("--out", help="출력 파일 (기본: 이름.signed.bin)")
    ap.add_argument("--pass-file", help="암호가 든 파일 (없으면 물어봄)")
    ap.add_argument("--verify-only", action="store_true", help="서명만 확인")
    a = ap.parse_args()

    data = open(a.bin, "rb").read()
    board_pub = serialization.load_pem_public_key(BOARD_PUBKEY)
    if a.verify_only:
        ok = verify(board_pub, data)
        print("서명 맞음 ✅" if ok else "서명 없음 또는 틀림 ❌")
        sys.exit(0 if ok else 1)
    if not data or data[0] != 0xE9:
        sys.exit("ESP32 앱 이미지가 아니에요 (첫 바이트가 0xE9가 아님). firmware.bin 또는 *-app.bin을 넣어 주세요.")
    if verify(board_pub, data):
        sys.exit("이미 서명된 파일이에요. 원래(서명 전) 파일을 넣어 주세요.")

    pw = open(a.pass_file, encoding="utf-8").read().strip() if a.pass_file else getpass.getpass("개인키 암호: ")
    try:
        key = serialization.load_pem_private_key(open(a.key, "rb").read(), password=pw.encode() or None)
    except (ValueError, TypeError):
        sys.exit("개인키를 열 수 없어요. 암호를 확인해 주세요.")
    if not isinstance(key, ec.EllipticCurvePrivateKey) or key.curve.name != "secp256r1":
        sys.exit("ECDSA P-256 개인키가 아니에요.")
    pub_pem = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if pub_pem.strip() != BOARD_PUBKEY.strip():
        sys.exit("이 개인키는 보드에 들어 있는 공개키와 짝이 아니에요. 서명해도 보드가 거절해요.")

    sig = key.sign(data, ec.ECDSA(hashes.SHA256()))
    signed = data + sig + b"\0" * (SIG_BLOCK - len(sig))
    if not verify(board_pub, signed):
        sys.exit("서명 확인에 실패했어요 (예상 못 한 오류).")
    out = a.out or os.path.splitext(a.bin)[0] + ".signed.bin"
    open(out, "wb").write(signed)
    info = {"size": len(signed), "md5": hashlib.md5(signed).hexdigest()}
    print("서명했어요 ✅ →", out)
    print("ota.json에 넣을 값:", json.dumps(info))


if __name__ == "__main__":
    main()
