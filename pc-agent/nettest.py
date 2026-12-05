"""이 PC로 '처음 보는 곳'에서 오는 UDP가 들어오는지 확인 (STUN CHANGE-REQUEST, RFC 5780/3489).

폰이 5G(통신사 NAT)로 붙을 때는 폰의 연결 확인 패킷이 PC 입장에선 처음 보는 주소에서 와요.
이게 막히면(윈도우·백신 방화벽, 공유기, 회선) 직통 연결이 안 돼요.

1) 보통 요청 → STUN 서버가 같은 주소에서 답 (서버에 닿는지 확인)
2) '다른 IP·포트로 답해 줘' 요청 → 서버가 처음 보는 주소에서 답 → 이게 오면 막는 게 없음
결과: "open" | "filtered" | "unknown"(서버에 안 닿음)
"""
import logging
import os
import socket
import struct
import time

log = logging.getLogger("net")

SERVERS = [("stun.stunprotocol.org", 3478), ("stun.sipgate.net", 3478), ("stun.voipstunt.com", 3478)]
MAGIC = 0x2112A442


def _request(change=0):
    tid = os.urandom(12)
    attrs = b""
    if change:
        attrs = struct.pack("!HHI", 0x0003, 4, change)          # CHANGE-REQUEST
    return struct.pack("!HHI", 0x0001, len(attrs), MAGIC) + tid + attrs, tid


def _addr(attr_type, val, tid):
    fam, port = val[1], struct.unpack("!H", val[2:4])[0]
    if fam != 1:
        return None
    ip = val[4:8]
    if attr_type in (0x0020, 0x8020):                            # XOR-MAPPED-ADDRESS
        port ^= MAGIC >> 16
        ip = bytes(a ^ b for a, b in zip(ip, struct.pack("!I", MAGIC)))
    return socket.inet_ntoa(ip), port


def _parse(data, tid):
    if len(data) < 20 or data[8:20] != tid:
        return None
    mtype, mlen = struct.unpack("!HH", data[:4])
    if mtype != 0x0101:
        return None
    out, i = {}, 20
    while i + 4 <= 20 + mlen and i + 4 <= len(data):
        t, ln = struct.unpack("!HH", data[i:i + 4])
        v = data[i + 4:i + 4 + ln]
        if t in (0x0001, 0x0020, 0x8020):
            out.setdefault("mapped", _addr(t, v, tid))
        elif t in (0x0005, 0x802C):                              # CHANGED-ADDRESS / OTHER-ADDRESS
            out["other"] = _addr(t, v, tid)
        i += 4 + ln + (-ln % 4)
    return out


def _ask(sock, server, change=0, tries=3, wait=1.0):
    msg, tid = _request(change)
    for _ in range(tries):
        try:
            sock.sendto(msg, server)
        except OSError:
            return None, None
        end = time.monotonic() + wait
        while time.monotonic() < end:
            sock.settimeout(max(0.05, end - time.monotonic()))
            try:
                data, src = sock.recvfrom(2048)
            except (socket.timeout, OSError):
                break
            r = _parse(data, tid)
            if r is not None:
                return r, src
    return None, None


def udp_inbound_test():
    """{"result": "open"|"filtered"|"unknown", "server":…, "mapped":…, "detail":…}"""
    for host, port in SERVERS:
        try:
            ip = socket.gethostbyname(host)
        except OSError:
            continue
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind(("0.0.0.0", 0))
            base, _ = _ask(s, (ip, port))
            if not base:
                continue
            if not base.get("other"):
                continue                                         # CHANGE-REQUEST 지원 안 하는 서버
            changed, src = _ask(s, (ip, port), change=0x06)      # 다른 IP + 다른 포트에서 답해 달라
            port_only, src2 = _ask(s, (ip, port), change=0x02)   # 같은 IP, 다른 포트
            res = {
                "server": f"{host} ({ip})",
                "mapped": base.get("mapped"),
                "other_ip_port": bool(changed),
                "other_port": bool(port_only),
            }
            res["result"] = "open" if changed else "filtered"
            return res
        finally:
            s.close()
    return {"result": "unknown", "detail": "no STUN server answered"}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(udp_inbound_test())
