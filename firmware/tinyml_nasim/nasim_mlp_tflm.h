// Shared TensorFlow Lite Micro setup and inference for NASIM's int8 MLP (SYNTHETIC-DATA MODEL).
// Reused by firmware/tinyml_nasim/tinyml_nasim.ino and (when ENABLE_TINYML == 1)
// firmware/logger/logger.ino in shadow mode.
#pragma once

#include <Arduino.h>
#include <math.h>
#include <stdint.h>

#if __has_include(<Chirale_TensorFlowLite.h>)
#include <Chirale_TensorFlowLite.h>
#elif __has_include(<tflm_esp32.h>)
#include <tflm_esp32.h>
#endif
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"

#include "nasim_mlp_model.h"

namespace {
constexpr int kArenaSize = 4 * 1024;            // ~1 KB is used; checked and printed at boot
alignas(16) uint8_t g_arena[kArenaSize];
tflite::MicroInterpreter *g_interp = nullptr;
TfLiteTensor *g_in = nullptr, *g_out = nullptr;
}

// Standardise, quantise, invoke. Returns the raw int8 output; *p = probability.
static inline int8_t mlp_raw(const float *x, float *p) {
  if (!g_interp || !g_in || !g_out) { *p = NAN; return 0; }
  for (int i = 0; i < MLP_N_IN; i++) {
    float z = (x[i] - MLP_MEAN[i]) / MLP_STD[i];
    int q = (int)lrintf(z / MLP_IN_SCALE) + MLP_IN_ZERO;   // half to even, like numpy
    g_in->data.int8[i] = (int8_t)(q < -128 ? -128 : (q > 127 ? 127 : q));
  }
  if (g_interp->Invoke() != kTfLiteOk) { *p = NAN; return 0; }
  int8_t r = g_out->data.int8[0];
  *p = (r - MLP_OUT_ZERO) * MLP_OUT_SCALE;
  return r;
}

static inline bool setup_tflm(const char *prefix = "") {
  const tflite::Model *model = tflite::GetModel(g_nasim_mlp_tflite);
  if (model->version() != TFLITE_SCHEMA_VERSION) {
    Serial.printf("%sERROR schema %lu != %d\n", prefix,
                  (unsigned long)model->version(), TFLITE_SCHEMA_VERSION);
    return false;
  }
  static tflite::MicroMutableOpResolver<2> resolver;   // the model uses only these two ops
  resolver.AddFullyConnected();
  resolver.AddLogistic();
  static tflite::MicroInterpreter interp(model, resolver, g_arena, kArenaSize);
  if (interp.AllocateTensors() != kTfLiteOk) {
    Serial.printf("%sERROR AllocateTensors (arena too small?)\n", prefix);
    return false;
  }
  g_interp = &interp;
  g_in = interp.input(0);
  g_out = interp.output(0);
  return true;
}
