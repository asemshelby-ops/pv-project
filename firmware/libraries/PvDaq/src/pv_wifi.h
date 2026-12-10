// Non-blocking ESP32 Wi-Fi, OTA (CTRL OFF only + rollback), Telegram bot, and read-only
// status web page (Part 8, behind HAS_WIFI 0).
// Runs in its own FreeRTOS task on core 0 with bounded timeouts so it can NEVER block loop()
// or pump safety on core 1. When HAS_WIFI == 0, all calls compile to zero-cost inline stubs.
#pragma once
#include <stdint.h>
#include "pv_config.h"
#include "pv_wifi_logic.h"

struct PvWifiCreds {
  const char *ssid;
  const char *pass;
  const char *tg_token;
  const char *tg_chat_id;
  const char *ota_host;
  const char *ota_pass;
};

#if HAS_WIFI
void pvWifiBegin(const PvWifiCreds &creds);
void pvWifiSetStatus(const wifi_status_t &st, int pump_active);
void pvWifiSetCtrlMode(int ctrl_mode, int pump_active);
void pvWifiEnqueueTelegram(const char *msg);
// Call from loop() once per pass: after WIFI_OTA_CONFIRM_MS of healthy operation, confirms
// the running OTA image so the ESP32 bootloader cancels automatic rollback.
void pvWifiConfirmOtaIfReady(uint32_t now_ms);
#else
inline void pvWifiBegin(const PvWifiCreds &) {}
inline void pvWifiSetStatus(const wifi_status_t &, int) {}
inline void pvWifiSetCtrlMode(int, int) {}
inline void pvWifiEnqueueTelegram(const char *) {}
inline void pvWifiConfirmOtaIfReady(uint32_t) {}
#endif
