// tinyml_nasim -- TinyML test bench: NASIM's spike detector as a small int8 neural network
// (TensorFlow Lite Micro) on the ESP32, next to the tree model (NASIM-GBT) the logger runs.
//
// A SEPARATE sketch: it does not touch firmware/logger (the Campaign 1 build) and reads
// no sensors. EVERY MODEL VALUE COMES FROM SYNTHETIC DATA (tinyml/train_mlp.py).
//
// Build check (no board):  python firmware/build_all.py tinyml
// Needs the Arduino library "Chirale_TensorFLowLite" 2.0.0 (Library Manager spelling), or "tflm_esp32".
//
// At boot, and again on any key sent over serial (115200 baud), it prints:
//   1. PARITY  : the 64 test-day feature vectors in nasim_mlp_model.h through TFLite Micro;
//                every int8 output must equal the PC interpreter's (tolerance 1 LSB);
//   2. TIMING  : microseconds per inference, MLP (TFLM) vs NASIM-GBT (export/c trees);
//   3. MEMORY  : model bytes, tensor arena actually used, free heap;
//   4. DEMO    : the alarm rule (p >= MLP_P_THRESHOLD for GBT_PERSIST samples, then 10-min
//                silence) run over the parity vectors as if they were consecutive samples.
// On the logger, mlp_score() would take the place of nasim_score_nowind() in gbt_init():
// the features (export/c/nasim.c) and the alarm rule stay the same.

#include <Arduino.h>

#if __has_include(<Chirale_TensorFlowLite.h>)
#include <Chirale_TensorFlowLite.h>
#elif __has_include(<tflm_esp32.h>)
#include <tflm_esp32.h>
#endif
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/schema/schema_generated.h"

#include "nasim_mlp_model.h"

extern "C" {                 // export/c is C; include path passed by build_all.py
#include "nasim.h"
#include "nasim_config.h"
void nasim_score_nowind(real *input, real *output);
}

namespace {
constexpr int kArenaSize = 4 * 1024;            // ~1 KB is used; checked and printed below
alignas(16) uint8_t g_arena[kArenaSize];
tflite::MicroInterpreter *g_interp = nullptr;
TfLiteTensor *g_in = nullptr, *g_out = nullptr;
}

// Standardise, quantise, invoke. Returns the raw int8 output; *p = probability.
static int8_t mlp_raw(const float *x, float *p) {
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

// Same signature as the m2cgen tree model, so gbt_init(&det, mlp_score, ...) would work.
extern "C" void mlp_score(real *input, real *output) {
  float x[MLP_N_IN], p;
  for (int i = 0; i < MLP_N_IN; i++) x[i] = (float)input[i];
  mlp_raw(x, &p);
  output[0] = 1 - p;
  output[1] = p;
}

static bool setup_tflm() {
  const tflite::Model *model = tflite::GetModel(g_nasim_mlp_tflite);
  if (model->version() != TFLITE_SCHEMA_VERSION) {
    Serial.printf("ERROR schema %lu != %d\n", (unsigned long)model->version(), TFLITE_SCHEMA_VERSION);
    return false;
  }
  static tflite::MicroMutableOpResolver<2> resolver;   // the model uses only these two ops
  resolver.AddFullyConnected();
  resolver.AddLogistic();
  static tflite::MicroInterpreter interp(model, resolver, g_arena, kArenaSize);
  if (interp.AllocateTensors() != kTfLiteOk) {
    Serial.println("ERROR AllocateTensors (arena too small?)");
    return false;
  }
  g_interp = &interp;
  g_in = interp.input(0);
  g_out = interp.output(0);
  return true;
}

static void report() {
  // 1. parity
  int same = 0, off1 = 0, worst = 0;
  for (int k = 0; k < MLP_N_PARITY; k++) {
    float p;
    int d = abs((int)mlp_raw(MLP_PARITY_X[k], &p) - (int)MLP_PARITY_Q[k]);
    same += d == 0; off1 += d == 1; worst = max(worst, d);
  }
  Serial.printf("PARITY  %d/%d identical, %d off by 1 LSB, worst %d LSB -> %s\n",
                same, MLP_N_PARITY, off1, worst, worst <= 1 ? "PASS" : "FAIL");

  // 2. timing (all 64 vectors, 20 rounds)
  const int ROUNDS = 20;
  float p;
  uint32_t t0 = micros();
  for (int r = 0; r < ROUNDS; r++)
    for (int k = 0; k < MLP_N_PARITY; k++) mlp_raw(MLP_PARITY_X[k], &p);
  uint32_t t_mlp = micros() - t0;
  real in[MLP_N_IN], out[2];
  volatile real sink = 0;
  t0 = micros();
  for (int r = 0; r < ROUNDS; r++)
    for (int k = 0; k < MLP_N_PARITY; k++) {
      for (int i = 0; i < MLP_N_IN; i++) in[i] = MLP_PARITY_X[k][i];
      nasim_score_nowind(in, out);
      sink = sink + out[1];
    }
  uint32_t t_gbt = micros() - t0;
  const float n = ROUNDS * MLP_N_PARITY;
  Serial.printf("TIMING  MLP int8 (TFLM) %.1f us/inference | NASIM-GBT (C trees, %s) %.1f us/inference"
                " | sample period %d s\n", t_mlp / n, sizeof(real) == 8 ? "double" : "float",
                t_gbt / n, (int)NASIM_DT_S);

  // 3. memory
  Serial.printf("MEMORY  model %u B | arena used %u of %d B | free heap %u B\n",
                g_nasim_mlp_tflite_len, (unsigned)g_interp->arena_used_bytes(), kArenaSize,
                (unsigned)ESP.getFreeHeap());

  // 4. alarm-rule demo over the parity vectors
  int run = 0, quiet = 0, alarms = 0;
  for (int k = 0; k < MLP_N_PARITY; k++) {
    mlp_raw(MLP_PARITY_X[k], &p);
    if (quiet > 0) quiet--;
    run = p >= MLP_P_THRESHOLD ? run + 1 : 0;
    if (quiet == 0 && run >= NASIM_GBT_PERSIST) { alarms++; quiet = NASIM_SILENCE_N; run = 0; }
  }
  Serial.printf("DEMO    threshold %.3f, persist %d: %d alarm(s) over %d vectors"
                " (not a score: the vectors are spread over the test days)\n",
                MLP_P_THRESHOLD, (int)NASIM_GBT_PERSIST, alarms, MLP_N_PARITY);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("\ntinyml_nasim -- NASIM MLP (int8, TensorFlow Lite Micro). SYNTHETIC-DATA MODEL.");
  if (!setup_tflm()) return;
  report();
  Serial.println("Send any key to run again.");
}

void loop() {
  if (g_interp && Serial.available()) {
    while (Serial.available()) Serial.read();
    report();
  }
  delay(20);
}
