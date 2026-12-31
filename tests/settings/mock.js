// Web Serial mock of a 2.4.3 board for the settings page (lock by PIN)
(() => {
  const enc = new TextEncoder(), dec = new TextDecoder();
  const state = { why: 'idle', pin: true, wifiRetry: 0, wifi: { configured: true, ssid: 'iptime_5F', connected: true },
    tg: { configured: true, bot: 'sw_home_pc_bot', ok: true, code: 200, blocked: false, owner: true, ownerName: '성욱', pairing: false } };
  let controller;
  window.__sent = []; window.__state = state;
  const push = (o) => controller.enqueue(enc.encode('@' + JSON.stringify(o) + '\n'));
  const SENS = ['wifi', 'token', 'pair', 'unpair', 'reset'];
  function handle(req) {
    window.__sent.push(req.cmd);
    if (req.cmd === 'info' && window.__infoMute) { window.__infoMute--; return; }   // 막 켜진 기기처럼 처음 몇 번은 답 없음
    const res = { id: req.id, ok: true };
    if (SENS.includes(req.cmd) && state.why) {
      Object.assign(res, { ok: false, error: 'locked', why: state.why, pin: true, ask: false });
      if (req.cmd === 'wifi' && state.wifiRetry) res.retry = state.wifiRetry;
      push(res); return;
    }
    switch (req.cmd) {
      case 'info':
        Object.assign(res, { fw: '2.4.3', chip: 'ESP32-C3', pc: 'on', txLow: false, lang: 'ko', exp: true, stable: false, otaReady: true, slot: 'app0',
          time: true, uptime: 100, agent: true, locked: !!state.why, lockWhy: state.why, pin: state.pin, sign: true,
          wifi: Object.assign({ ip: '192.168.0.23', rssi: -55 }, state.wifi), tg: Object.assign({}, state.tg) });
        break;
      case 'wifi':
        state.wifi.ssid = req.ssid; push(res);
        setTimeout(() => push(window.__wifiFail ? { evt: 'wifi', connected: false, reason: window.__wifiFail }
          : { evt: 'wifi', connected: true, ssid: req.ssid, ip: '192.168.0.24' }), window.__wifiDelay || 300);
        return;
      case 'token':
        res.bot = 'sw_home_pc_bot';
        setTimeout(() => push(res), window.__tokenDelay || 0);
        return;
      case 'unpair': state.tg.owner = false; state.pin = false; break;
      case 'pair': Object.assign(res, { code: '482913', bot: state.tg.bot, ttl: 600 }); break;
    }
    push(res);
  }
  window.__unlock = () => { state.why = ''; push({ evt: 'unlocked', by: 'pin' }); };
  window.__lock = (why) => { state.why = why; push({ evt: 'locked', why }); };
  class FakePort {
    async open() {
      window.__opens = (window.__opens || 0) + 1;
      if (window.__portBusy) { window.__portBusy--; throw new DOMException('Failed to open serial port.', 'NetworkError'); }
      this.readable = new ReadableStream({ start(c) { controller = c; } });
      let buf = '';
      this.writable = new WritableStream({ write(chunk) {
        buf += dec.decode(chunk); let i;
        while ((i = buf.indexOf('\n')) >= 0) { const l = buf.slice(0, i); buf = buf.slice(i + 1); handle(JSON.parse(l)); }
      } });
    }
    async close() { window.__closes = (window.__closes || 0) + 1; }
    getInfo() { return { usbVendorId: 0x303a, usbProductId: 0x1001 }; }
  }
  const port = new FakePort(), serial = new EventTarget();
  serial.requestPort = async () => { window.__asks = (window.__asks || 0) + 1; return port; };
  serial.getPorts = async () => [port];
  Object.defineProperty(Navigator.prototype, 'serial', { get() { return serial; }, configurable: true });
})();
