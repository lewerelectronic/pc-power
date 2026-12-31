#pragma once
// 시뮬레이터용: USB 소프트 재연결(D+ 풀업 끄고 켜기)을 이벤트로 남김
typedef struct { bool dp_pu; bool dm_pu; bool dp_pd; bool dm_pd; } usb_serial_jtag_pull_override_vals_t;
void simUsbPull(bool detached);
inline void usb_serial_jtag_ll_phy_enable_pull_override(const usb_serial_jtag_pull_override_vals_t* v) { simUsbPull(!v->dp_pu); }
inline void usb_serial_jtag_ll_phy_disable_pull_override() { simUsbPull(false); }
