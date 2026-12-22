// The few ESP-IDF names the sketch uses (driver/gpio.h, esp_system.h, esp_task_wdt.h).
#pragma once
#include "Arduino.h"

typedef int gpio_num_t;
inline int gpio_set_level(gpio_num_t, uint32_t) { return 0; }

typedef enum {
  ESP_RST_UNKNOWN, ESP_RST_POWERON, ESP_RST_EXT, ESP_RST_SW, ESP_RST_PANIC, ESP_RST_INT_WDT,
  ESP_RST_TASK_WDT, ESP_RST_WDT, ESP_RST_DEEPSLEEP, ESP_RST_BROWNOUT
} esp_reset_reason_t;
inline esp_reset_reason_t esp_reset_reason() { return (esp_reset_reason_t)(int)board.reset_reason; }

enum { ESP_OK = 0 };
typedef struct {
  uint32_t timeout_ms, idle_core_mask;
  bool trigger_panic;
} esp_task_wdt_config_t;
inline int esp_task_wdt_reconfigure(const esp_task_wdt_config_t *) { return ESP_OK; }
inline int esp_task_wdt_init(const esp_task_wdt_config_t *) { return ESP_OK; }
