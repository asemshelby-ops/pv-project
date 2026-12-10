// Copy this file to firmware/logger/pv_secrets.h (which is in .gitignore) and fill in your
// local credentials before building with -DHAS_WIFI=1. NEVER commit pv_secrets.h or any real
// Wi-Fi password, Telegram bot token, or OTA password.
#pragma once

#define PV_WIFI_SSID      ""
#define PV_WIFI_PASS      ""
#define PV_TG_BOT_TOKEN   ""
#define PV_TG_CHAT_ID     ""
#define PV_OTA_HOSTNAME   "nasim-pv-logger"
#define PV_OTA_PASSWORD   ""
