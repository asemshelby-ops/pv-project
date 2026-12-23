// See pv_wifi.h. Compiled ONLY when HAS_WIFI == 1 so default builds stay slim.
#include "pv_wifi.h"

#if HAS_WIFI

#include <Arduino.h>
#include <ArduinoOTA.h>
#include <HTTPClient.h>
#include <WebServer.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_ota_ops.h>
#include "PvDaq.h"

namespace {

PvWifiCreds g_creds = {};
portMUX_TYPE g_mux = portMUX_INITIALIZER_UNLOCKED;
wifi_status_t g_status = {};
int g_pump_active = 0;
tg_queue_t g_tgq = {};
bool g_ota_confirmed = false;
bool g_started = false;

WebServer g_server(WIFI_HTTP_PORT);
bool g_server_started = false;
bool g_ota_running = false;
bool g_connect_failed = false;
uint32_t g_connect_failed_ms = 0;

void handleRoot() {
  wifi_status_t snap;
  portENTER_CRITICAL(&g_mux);
  snap = g_status;
  portEXIT_CRITICAL(&g_mux);
  snap.ota_enabled = g_ota_running ? 1 : 0;
  static char html[1400];
  if (wifi_render_status_html(&snap, html, sizeof(html)) > 0) {
    g_server.send(200, "text/html; charset=utf-8", html);
  } else {
    g_server.send(500, "text/plain", "status render error");
  }
}

void handleStatusJson() {
  wifi_status_t snap;
  portENTER_CRITICAL(&g_mux);
  snap = g_status;
  portEXIT_CRITICAL(&g_mux);
  char buf[320];
  snprintf(buf, sizeof(buf),
           "{\"t_mod_c\":%s,\"irradiance_wm2\":%s,\"bat_v\":%s,\"last_alarm_unix_s\":%lu,"
           "\"tank_low\":%ld,\"ctrl_mode\":\"%s\",\"events_day\":%lu,\"spray_s_day\":%lu,"
           "\"litres_day\":%.3f,\"probe_flag\":%lu,\"ota_enabled\":%d,\"uptime_s\":%lu}",
           isnan(snap.t_mod_c) ? "null" : String(snap.t_mod_c, 2).c_str(),
           isnan(snap.irradiance_wm2) ? "null" : String(snap.irradiance_wm2, 0).c_str(),
           isnan(snap.bat_v) ? "null" : String(snap.bat_v, 2).c_str(),
           (unsigned long)snap.last_alarm_unix_s, (long)snap.tank_low,
           ctrl_mode_text(snap.ctrl_mode), (unsigned long)snap.events_day,
           (unsigned long)snap.spray_s_day, (double)snap.litres_day,
           (unsigned long)snap.probe_flag, g_ota_running ? 1 : 0,
           (unsigned long)snap.uptime_s);
  g_server.send(200, "application/json", buf);
}

// true = done with this message: Telegram has it, or it can never be sent. false = try it again later.
bool sendTelegramMessage(const char *msg) {
  if (!g_creds.tg_token || !g_creds.tg_token[0] || !g_creds.tg_chat_id || !g_creds.tg_chat_id[0])
    return true;
  char escaped[TG_MSG_MAX * 2];
  if (!wifi_json_escape(msg, escaped, sizeof(escaped))) return true;
  char url[192];
  snprintf(url, sizeof(url), "https://api.telegram.org/bot%s/sendMessage", g_creds.tg_token);
  String payload = String("{\"chat_id\":\"") + g_creds.tg_chat_id +
                   "\",\"text\":\"" + escaped + "\",\"disable_web_page_preview\":true}";
  WiFiClientSecure client;
  // [ASSUMPTION] setInsecure() avoids bricking alerts on root CA rotation; pin CA cert before
  // production public deployment.
  client.setInsecure();
  client.setTimeout(WIFI_HTTP_TIMEOUT_MS / 1000);
  HTTPClient http;
  http.setConnectTimeout(WIFI_HTTP_TIMEOUT_MS);
  http.setTimeout(WIFI_HTTP_TIMEOUT_MS);
  if (!http.begin(client, url)) return false;
  http.addHeader("Content-Type", "application/json");
  const int code = http.POST(payload);
  http.end();
  return code >= 200 && code < 500 && code != 429;  // an answer about this message; 429 = too many, later
}

void updateOtaGate() {
  int mode = CTRL_OFF, pump_on = 1;
  portENTER_CRITICAL(&g_mux);
  mode = g_status.ctrl_mode;
  pump_on = g_pump_active;
  portEXIT_CRITICAL(&g_mux);

  const bool allow = (WiFi.status() == WL_CONNECTED) &&
                     wifi_ota_allowed(mode, pump_on, g_creds.ota_pass);
  if (allow && !g_ota_running) {
    if (g_creds.ota_host && g_creds.ota_host[0]) ArduinoOTA.setHostname(g_creds.ota_host);
    ArduinoOTA.setPassword(g_creds.ota_pass);
    ArduinoOTA.setPort(WIFI_OTA_PORT);
    ArduinoOTA.onStart([]() {
      // Force pump and Stage 2 outputs LOW before flashing.
      pvOutputsOff();
    });
    ArduinoOTA.begin();
    g_ota_running = true;
  } else if (!allow && g_ota_running) {
    ArduinoOTA.end();
    g_ota_running = false;
  }
  if (g_ota_running) ArduinoOTA.handle();
}

void ensureWifiConnected() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (!g_creds.ssid || !g_creds.ssid[0]) return;
  if (g_connect_failed && millis() - g_connect_failed_ms < WIFI_RETRY_BACKOFF_MS) return;

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  WiFi.begin(g_creds.ssid, g_creds.pass ? g_creds.pass : "");
  const uint32_t start = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - start) < WIFI_CONNECT_TIMEOUT_MS) {
    vTaskDelay(pdMS_TO_TICKS(100));
  }
  g_connect_failed = WiFi.status() != WL_CONNECTED;
  if (g_connect_failed) {
    WiFi.disconnect(true);
    g_connect_failed_ms = millis();
  }
}

void wifiTask(void *) {
  for (;;) {
    ensureWifiConnected();
    if (WiFi.status() == WL_CONNECTED) {
      if (!g_server_started) {
        // Strictly read-only HTTP GET endpoints; zero pump control endpoints.
        g_server.on("/", HTTP_GET, handleRoot);
        g_server.on("/status.json", HTTP_GET, handleStatusJson);
        g_server.onNotFound([]() { g_server.send(404, "text/plain", "not found"); });
        g_server.begin();
        g_server_started = true;
      }
      g_server.handleClient();
      updateOtaGate();

      static char msg[TG_MSG_MAX] = "";  // out of the queue, and kept here until it is sent
      static bool failed = false;
      static uint32_t failed_ms = 0;
      if (!msg[0]) {
        portENTER_CRITICAL(&g_mux);
        tg_queue_pop(&g_tgq, msg, sizeof(msg));
        portEXIT_CRITICAL(&g_mux);
      }
      if (msg[0] && !(failed && millis() - failed_ms < WIFI_RETRY_BACKOFF_MS)) {
        failed = !sendTelegramMessage(msg);
        failed_ms = millis();
        if (!failed) msg[0] = 0;
      }
    } else if (g_ota_running) {
      ArduinoOTA.end();
      g_ota_running = false;
    }
    vTaskDelay(pdMS_TO_TICKS(50));
  }
}

}  // namespace

void pvWifiBegin(const PvWifiCreds &creds) {
  if (g_started) return;
  g_creds = creds;  // the queue can hold messages from setup() already
  g_status.t_mod_c = NAN;
  g_status.irradiance_wm2 = NAN;
  g_status.bat_v = NAN;
  g_status.tank_low = -1;
  g_started = true;
  // Core 0 keeps Wi-Fi/TLS/HTTP completely isolated from Arduino loop() and pump safety on core 1.
  xTaskCreatePinnedToCore(wifiTask, "pv_wifi", 8192, nullptr, 1, nullptr, 0);
}

void pvWifiSetStatus(const wifi_status_t &st, int pump_active) {
  portENTER_CRITICAL(&g_mux);
  g_status = st;
  g_pump_active = pump_active;
  portEXIT_CRITICAL(&g_mux);
}

void pvWifiSetCtrlMode(int ctrl_mode, int pump_active) {
  portENTER_CRITICAL(&g_mux);
  g_status.ctrl_mode = ctrl_mode;
  g_pump_active = pump_active;
  portEXIT_CRITICAL(&g_mux);
}

void pvWifiEnqueueTelegram(const char *msg) {
  if (!msg || !msg[0]) return;
  portENTER_CRITICAL(&g_mux);
  tg_queue_push(&g_tgq, msg);
  portEXIT_CRITICAL(&g_mux);
}

void pvWifiConfirmOtaIfReady(uint32_t now_ms) {
  if (g_ota_confirmed || now_ms < WIFI_OTA_CONFIRM_MS) return;
  const esp_partition_t *running = esp_ota_get_running_partition();
  esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
  if (running && esp_ota_get_state_partition(running, &state) == ESP_OK &&
      state == ESP_OTA_IMG_PENDING_VERIFY) {
    esp_ota_mark_app_valid_cancel_rollback();
  }
  g_ota_confirmed = true;
}

#endif  // HAS_WIFI
