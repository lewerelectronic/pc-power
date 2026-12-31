// 켜 Kit 신호 중계 (클라우드플레어 Worker + Durable Object)
//
// 폰 터치패드와 PC가 처음 연결할 때 주고받는 연결 정보(hello/ice/offer/answer)만 전달해요.
// 내용은 이미 링크 비밀값으로 AES-GCM 암호화돼 있어서 이 중계는 읽거나 바꿀 수 없어요.
// 연결된 뒤의 마우스 입력은 폰과 PC가 직접(또는 TURN으로) 주고받고 여기를 거치지 않아요.
//
// PC 프로그램이 사용자 계정에 이 파일을 그대로 올려요. (pc-agent/cfsetup.py)
//   PC:  wss://<주소>/s/<주제>?role=pc   + Authorization: Bearer <PC 키>   (주제마다 PC 하나, 새로 붙으면 예전 것 끊음)
//   폰:  wss://<주소>/s/<주제>?role=pad  (그 주제에 PC가 붙어 있을 때만. 없으면 4404로 바로 닫음)
//   한쪽이 보낸 글은 반대쪽 모두에게 그대로 전달. 글자 "ping"엔 "pong" (휴면 상태로 자동 응답)
//   중계가 직접 보내는 알림은 "!"로 시작 (암호 봉투는 "1."로 시작해서 겹치지 않음). 닫기 전에 먼저 보냄
//   (닫힘 신호만으로는 늦게 닿는 경우가 있어서):  "!nopc" PC 없음 / "!replaced" 다른 PC가 붙음 / "!toomany"

const VERSION = 1;
const TOPIC = /^pcp[0-9a-f]{40}$/;
const MAX_MSG = 16384;          // 봉투 하나 (암호문, 압축) — 보통 3KB 이하
const MAX_PADS = 4;             // 한 주제에 동시에 연결 중인 폰 화면
const PAGES = ["https://lewerelectronic.github.io"];

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

function originOk(origin) {
  if (!origin) return true;                                   // 브라우저가 아닌 곳 (PC 프로그램)
  if (PAGES.includes(origin)) return true;
  return /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(origin);   // 개발용
}

async function digest(s) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s)));
}

async function pcAllowed(env, auth) {
  if (!auth || !auth.startsWith("Bearer ")) return false;
  const got = await digest(auth.slice(7).trim());
  let ok = false;
  for (const [name, val] of Object.entries(env)) {           // PC마다 PC_KEY_<id> 하나 (같은 계정에 PC 여러 대)
    if (!name.startsWith("PC_KEY") || typeof val !== "string" || val.length < 32) continue;
    if (crypto.subtle.timingSafeEqual(got, await digest(val))) ok = true;
  }
  return ok;
}

function bye(ws, note, code) {
  try { ws.send(note); } catch (e) {}
  try { ws.close(code, note.slice(1)); } catch (e) {}
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname === "/health") return json({ ok: true, app: "kyeo-relay", v: VERSION });
    if (url.pathname === "/") return new Response("켜 Kit 신호 중계예요.\n", { headers: { "content-type": "text/plain; charset=utf-8" } });
    const m = url.pathname.match(/^\/s\/([^/]+)$/);
    if (!m || !TOPIC.test(m[1])) return json({ ok: false, e: "not found" }, 404);
    if ((req.headers.get("Upgrade") || "").toLowerCase() !== "websocket") return json({ ok: false, e: "websocket only" }, 426);
    if (!originOk(req.headers.get("Origin"))) return json({ ok: false, e: "origin" }, 403);
    const role = url.searchParams.get("role");
    if (role === "pc") {
      if (!(await pcAllowed(env, req.headers.get("Authorization")))) return json({ ok: false, e: "key" }, 403);
    } else if (role !== "pad") {
      return json({ ok: false, e: "role" }, 400);
    }
    const room = env.ROOM.get(env.ROOM.idFromName(m[1]));
    const fwd = new Request(`https://room/${role}`, { headers: req.headers });
    return room.fetch(fwd);
  },
};

export class Room {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.ctx.setWebSocketAutoResponse(new WebSocketRequestResponsePair("ping", "pong"));
  }

  async fetch(req) {
    const role = new URL(req.url).pathname.slice(1);
    const [client, server] = Object.values(new WebSocketPair());
    if (role === "pc") {
      for (const old of this.ctx.getWebSockets("pc")) bye(old, "!replaced", 4000);
      this.ctx.acceptWebSocket(server, ["pc"]);
    } else {
      if (this.ctx.getWebSockets("pc").length === 0) {        // PC가 꺼져 있거나 링크가 바뀜 → 폰이 바로 알 수 있게
        server.accept();
        bye(server, "!nopc", 4404);
        return new Response(null, { status: 101, webSocket: client });
      }
      const pads = this.ctx.getWebSockets("pad");
      for (let i = 0; i <= pads.length - MAX_PADS; i++) bye(pads[i], "!toomany", 4001);
      this.ctx.acceptWebSocket(server, ["pad"]);
    }
    return new Response(null, { status: 101, webSocket: client });
  }

  webSocketMessage(ws, msg) {
    if (typeof msg !== "string" || msg.length > MAX_MSG) {
      try { ws.close(1009, "too big"); } catch (e) {}
      return;
    }
    const to = this.ctx.getTags(ws).includes("pc") ? "pad" : "pc";
    for (const w of this.ctx.getWebSockets(to)) {
      try { w.send(msg); } catch (e) {}
    }
  }

  webSocketClose(ws, code, reason) {
    try { ws.close(code === 1005 || code === 1006 ? 1000 : code, "bye"); } catch (e) {}
    if (this.ctx.getTags(ws).includes("pc")) {
      const pcs = this.ctx.getWebSockets("pc").filter((w) => w !== ws && w.readyState === 1);
      if (pcs.length === 0) {
        for (const p of this.ctx.getWebSockets("pad")) bye(p, "!nopc", 4404);
      }
    }
  }

  webSocketError(ws) {
    try { ws.close(1011, "error"); } catch (e) {}
  }
}
