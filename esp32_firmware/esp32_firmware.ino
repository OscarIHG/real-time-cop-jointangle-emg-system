// ==============================================================================
// ESP32-C3 sEMG Wireless Production Firmware (PCB Rev 2.0 — BLE 5.0 + 1 kHz DSP)
// Hardware: ESP32-C3-WROOM-02-N4 (C2934560) + AD8232ACPZ-R7 (C43216)
// Host:     Real-Time CoP-JointAngle-EMG System (Windows, Raspberry Pi, macOS)
//
// Signal chain (paper Sec. 3.2-3.3 compliant, optimized on-MCU):
//   1. Analog front-end (AD8232): G = 1013 (60.1 dB), 21.7 - 467 Hz bandpass,
//      RLD common-mode rejection, DC leads-off (LOD+/LOD-) and Fast Restore.
//   2. ADC level scaling (R23=10k / R29=22k, C13=10nF): maps 0-3.3 V into
//      0-2.27 V (dead-center of the ESP32-C3 linear 0-2.5 V ADC1 range).
//   3. 1000 Hz esp_timer sampling (works identically on Arduino Core 2.x & 3.x):
//      - Baseline VREF tracking (fc = 0.5 Hz)
//      - Pre-rectification 60 Hz (or 50 Hz) IIR notch (Q = 15 @ 1000 Hz)
//      - Precision zero-deadzone full-wave rectifier (1.8 * |v_ac|)
//      - 4th-order Butterworth LPF (fc = 10 Hz, -56.2 dB @ 50 Hz Nyquist)
//      - 10:1 decimation -> exact 100 Hz unipolar envelope (0.0 - 3.3 V)
//   4. Transport:
//      - BLE 5.0 Nordic UART Service ("ESP32Roquiva"), batched 4 samples per
//        notification (25 notifies/s) to prevent dropped packets across OSes.
//      - Native USB Serial/JTAG (GPIO18/19) supported independently for bench
//        testing (NEVER connect USB while electrodes are attached to a person!).
//
// Pinout on PCB Rev 2.0 (ESP32-C3-WROOM-02-N4):
//   - GPIO4  (Pin 3  / ADC1_CH4): AD8232 scaled output (R23=10k / R29=22k)
//   - GPIO3  (Pin 15 / ADC1_CH3): Battery divider (330k / 330k -> VBAT/2)
//   - GPIO5  (Pin 4):             AD8232 LOD+ (DC Leads-Off +)
//   - GPIO6  (Pin 5):             AD8232 LOD- (DC Leads-Off -)
//   - GPIO7  (Pin 6):             AD8232 SDN (HIGH = Active, LOW = Shutdown)
//   - GPIO10 (Pin 10):            Status LED (non-strapping pin!)
//   - GPIO18 / GPIO19 (Pins 13/14): Native USB D- / D+ to USB-C J2
// ==============================================================================

#include <Arduino.h>
#include <math.h>
#include <esp_timer.h>

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 4
  #define USE_BLE_CORE4 1
  #include <BLE.h>
#else
  #define USE_BLE_CORE4 0
  #include <BLEDevice.h>
  #include <BLEServer.h>
  #include <BLEUtils.h>
  #include <BLE2902.h>
#endif

// ------------------------------------------------------------------------------
// Build Configuration
// ------------------------------------------------------------------------------
// 0 = Physical sEMG PCB (AD8232 on GPIO4)
// 1 = Deterministic synthetic sEMG model (mirrors acquisition_systems/workers/emg_sim.py)
#ifndef EMG_SIMULATED
#define EMG_SIMULATED 0
#endif

// Enable AD8232 DC leads-off detection (emits "NaN\r\n" when an electrode detaches)
#define ENABLE_LEADS_OFF_DETECTION 1

// Put AD8232 into shutdown (SDN = LOW) while idle to minimize battery draw
#define ENABLE_AD8232_SDN_CONTROL 1

// Pre-rectification digital powerline notch at 1000 Hz: 60 (Americas), 50 (EU), or 0 (off)
#define MAINS_NOTCH_HZ 60

// ------------------------------------------------------------------------------
// Pin Assignment (PCB Rev 2.0 ESP32-C3 vs Bench ESP32 DevKit V1)
// ------------------------------------------------------------------------------
#if CONFIG_IDF_TARGET_ESP32C3
constexpr int EMG_PIN       = 4;   // GPIO4  (ADC1_CH4, Pin 3)
constexpr int VBAT_PIN      = 3;   // GPIO3  (ADC1_CH3, Pin 15)
constexpr int LO_PLUS_PIN   = 5;   // GPIO5  (Pin 4)
constexpr int LO_MINUS_PIN  = 6;   // GPIO6  (Pin 5)
constexpr int SDN_PIN       = 7;   // GPIO7  (Pin 6)
constexpr int LED_PIN       = 10;  // GPIO10 (Pin 10, non-strapping)
#else
// Bench testing on classic ESP32 DevKit V1 (BLE 4.2 Nordic UART Service)
constexpr int EMG_PIN       = 36;  // GPIO36 (ADC1_CH0 / VP)
constexpr int VBAT_PIN      = 39;  // GPIO39 (ADC1_CH3 / VN)
constexpr int LO_PLUS_PIN   = 34;  // GPIO34
constexpr int LO_MINUS_PIN  = 35;  // GPIO35
constexpr int SDN_PIN       = 25;  // GPIO25
constexpr int LED_PIN       = 2;   // GPIO2  (built-in LED on DevKit V1)
#endif

// Inverse of hardware ADC divider R23=10k / R29=22k -> k = 22/32 = 0.6875
constexpr double ADC_DIVIDER_INV = 32.0 / 22.0;

// Timing & BLE batching
constexpr uint32_t SAMPLE_RATE_HZ     = 100;   // Output rate (must match config.yaml)
constexpr uint32_t OVERSAMPLE_FACTOR  = 10;    // 10x oversampling -> 1000 Hz internal ADC rate
constexpr uint32_t ADC_RATE_HZ        = SAMPLE_RATE_HZ * OVERSAMPLE_FACTOR;
constexpr uint64_t ADC_PERIOD_US      = 1000000ULL / ADC_RATE_HZ;  // 1000 us
constexpr uint32_t SDN_WAKEUP_MS      = 60;    // VREF settles in ~25 ms (100k/100k + 100nF)
constexpr uint8_t  BLE_BATCH_SAMPLES  = 4;     // 4 lines (~32 B) every 40 ms -> 25 notifies/s
constexpr uint32_t BLINK_INTERVAL_MS  = 500;

// ------------------------------------------------------------------------------
// BLE Nordic UART Service (NUS) — Compatible with ESP32 Arduino Core 2.x / 3.x / 4.x
// ------------------------------------------------------------------------------
#define BLE_DEVICE_NAME   "ESP32Roquiva"
#define NUS_SERVICE_UUID  "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
#define NUS_CHAR_RX_UUID  "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
#define NUS_CHAR_TX_UUID  "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"

volatile bool bleClientConnected = false;
volatile char pendingBleCmd = 0;

#if USE_BLE_CORE4
BLEStream bleSerial;
#else
BLEServer *pServer = nullptr;
BLECharacteristic *pTxCharacteristic = nullptr;

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer *pSrv) override {
    bleClientConnected = true;
  }
  void onDisconnect(BLEServer *pSrv) override {
    bleClientConnected = false;
    pSrv->startAdvertising();
  }
};

class RxCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic *pCharacteristic) override {
    auto rxValue = pCharacteristic->getValue();
    for (size_t i = 0; i < rxValue.length(); i++) {
      char c = rxValue[i];
      if (c == '1' || c == '2' || c == 'B' || c == 'b') {
        pendingBleCmd = c;
      }
    }
  }
};
#endif

static inline void bleSendBytes(const uint8_t *data, size_t len) {
  if (!bleClientConnected || len == 0) return;
#if USE_BLE_CORE4
  bleSerial.write(data, len);
#else
  if (pTxCharacteristic != nullptr) {
    pTxCharacteristic->setValue(const_cast<uint8_t *>(data), len);
    pTxCharacteristic->notify();
  }
#endif
}

// ------------------------------------------------------------------------------
// Hardware Timer (esp_timer — Core 2.x and 3.x compatible, zero loop jitter)
// ------------------------------------------------------------------------------
esp_timer_handle_t sampleTimer = nullptr;
portMUX_TYPE timerMux = portMUX_INITIALIZER_UNLOCKED;
volatile uint32_t pendingTicks = 0;

void IRAM_ATTR onSampleTimer(void * /*arg*/) {
  portENTER_CRITICAL_ISR(&timerMux);
  if (pendingTicks < ADC_RATE_HZ) {
    pendingTicks++;
  }
  portEXIT_CRITICAL_ISR(&timerMux);
}

// ------------------------------------------------------------------------------
// Real-Time 1000 Hz DSP: Baseline -> Notch -> Rectifier -> 4th-Order 10 Hz LPF
// ------------------------------------------------------------------------------
struct Biquad {
  double b0, b1, b2, a1, a2;
  double x1, x2, y1, y2;

  void reset() { x1 = x2 = y1 = y2 = 0.0; }

  double step(double x) {
    double y = b0 * x + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
    x2 = x1; x1 = x;
    y2 = y1; y1 = y;
    return y;
  }
};

#if MAINS_NOTCH_HZ == 60
// scipy.signal.iirnotch(60.0, Q=15.0, fs=1000.0)
Biquad notchFilter = {
  0.9875889381, -1.8364739447, 0.9875889381, -1.8364739447, 0.9751778762,
  0, 0, 0, 0
};
#elif MAINS_NOTCH_HZ == 50
// scipy.signal.iirnotch(50.0, Q=15.0, fs=1000.0)
Biquad notchFilter = {
  0.9896361754, -1.8823998667, 0.9896361754, -1.8823998667, 0.9792723507,
  0, 0, 0, 0
};
#endif

// scipy.signal.butter(4, 10.0, btype='low', fs=1000.0, output='sos'),
// normalized so each second-order section has unit DC gain.
// Attenuation: -3.01 dB @ 10 Hz, -56.19 dB @ 50 Hz (Nyquist), -62.66 dB @ 60 Hz.
Biquad lpfStage1 = {
  0.0009325384, 0.0018650768, 0.0009325384, -1.8866095826, 0.8903397363,
  0, 0, 0, 0
};
Biquad lpfStage2 = {
  0.0009634843, 0.0019269687, 0.0009634843, -1.9492159580, 0.9530698953,
  0, 0, 0, 0
};

double vrefEst = 1.65;
uint32_t decimateCounter = 0;

void dspReset() {
  vrefEst = 1.65;
#if MAINS_NOTCH_HZ == 60 || MAINS_NOTCH_HZ == 50
  notchFilter.reset();
#endif
  lpfStage1.reset();
  lpfStage2.reset();
  decimateCounter = 0;
}

double dspStep(double v_ad8232) {
  // 0.5 Hz DC tracker around VREF (~1.65 V)
  vrefEst += 0.0031366 * (v_ad8232 - vrefEst);
  double v_ac = v_ad8232 - vrefEst;

#if MAINS_NOTCH_HZ == 60 || MAINS_NOTCH_HZ == 50
  v_ac = notchFilter.step(v_ac);
#endif

  // Precision zero-deadzone full-wave rectification scaled to 0-3.3 V
  double v_rect = 1.8 * fabs(v_ac);
  if (v_rect > 3.3) v_rect = 3.3;

  // 4th-order Butterworth anti-aliasing & envelope smoothing (fc = 10 Hz)
  double y = lpfStage2.step(lpfStage1.step(v_rect));
  if (y < 0.0) y = 0.0;
  if (y > 3.3) y = 3.3;
  return y;
}

// ------------------------------------------------------------------------------
// Synthetic sEMG fallback model (bit-exact mirror of workers/emg_sim.py)
// ------------------------------------------------------------------------------
constexpr uint32_t SIM_SEED          = 0x1234ABCDu;
constexpr double DC_OFFSET_V         = 0.30;
constexpr double TONIC_SIGMA_V       = 0.04;
constexpr double TONIC_SMOOTH_HZ     = 5.0;
constexpr double BURST_START_S       = 2.0;
constexpr double BURST_PERIOD_S      = 5.0;
constexpr double BURST_DURATION_S    = 1.0;
constexpr double BURST_AMPLITUDE_V   = 1.2;
constexpr double BURST_MOD_SMOOTH_HZ = 8.0;
constexpr double BURST_MOD_DEPTH     = 0.3;
constexpr double MAINS_HZ            = 60.0;
constexpr double MAINS_AMPLITUDE_V   = 0.10;

uint32_t simState = SIM_SEED;
uint32_t simN = 0;
double simTonic = 0.0;
double simMod = 0.0;

uint32_t xorshift32() {
  uint32_t x = simState;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  simState = x;
  return x;
}

double uniform01() { return (xorshift32() >> 8) * (1.0 / 16777216.0); }

double gauss01() {
  double s = uniform01() + uniform01() + uniform01() + uniform01();
  return (s - 2.0) * sqrt(3.0);
}

void simReset() {
  simState = SIM_SEED;
  simN = 0;
  simTonic = TONIC_SIGMA_V * sqrt(2.0 / M_PI);
  simMod = 0.0;
}

double simNextSample() {
  const double fs = (double)SAMPLE_RATE_HZ;
  const double aTonic = 1.0 - exp(-2.0 * M_PI * TONIC_SMOOTH_HZ / fs);
  const double aMod = 1.0 - exp(-2.0 * M_PI * BURST_MOD_SMOOTH_HZ / fs);
  uint32_t n = simN++;
  double t = n / fs;

  double gTonic = gauss01();
  double gMod = gauss01();
  simTonic += aTonic * (fabs(gTonic) * TONIC_SIGMA_V - simTonic);
  simMod += aMod * (gMod - simMod);

  double burst = 0.0;
  if (t >= BURST_START_S) {
    double phase = fmod(t - BURST_START_S, BURST_PERIOD_S);
    if (phase < BURST_DURATION_S) {
      double envelope = 0.5 * (1.0 - cos(2.0 * M_PI * phase / BURST_DURATION_S));
      double mod = 1.0 + BURST_MOD_DEPTH * simMod;
      burst = BURST_AMPLITUDE_V * envelope * (mod > 0.0 ? mod : 0.0);
    }
  }
  double cycles = fmod(MAINS_HZ * n / fs, 1.0);
  double mains = MAINS_AMPLITUDE_V * sin(2.0 * M_PI * cycles);

  double v = DC_OFFSET_V + simTonic + burst + mains;
  if (v < 0.0) v = 0.0;
  if (v > 3.3) v = 3.3;
  return v;
}

// ------------------------------------------------------------------------------
// State, Telemetry & Batched Output
// ------------------------------------------------------------------------------
bool isAcquiring = false;
bool streamToBle = false;
bool streamToUsb = false;
unsigned long previousBlinkMillis = 0;

char bleBatchBuf[BLE_BATCH_SAMPLES * 16];
size_t bleBatchLen = 0;
uint8_t bleBatchCount = 0;

float readBatteryVoltage() {
  uint32_t mv = analogReadMilliVolts(VBAT_PIN);
  return (2.0f * (float)mv) / 1000.0f;
}

bool isElectrodeDisconnected() {
#if ENABLE_LEADS_OFF_DETECTION && !EMG_SIMULATED
  return (digitalRead(LO_PLUS_PIN) == HIGH) || (digitalRead(LO_MINUS_PIN) == HIGH);
#else
  return false;
#endif
}

void flushBleBatch() {
  if (bleBatchLen > 0 && bleClientConnected) {
    bleSendBytes((const uint8_t *)bleBatchBuf, bleBatchLen);
  }
  bleBatchLen = 0;
  bleBatchCount = 0;
}

void emitSampleLine(const char *line) {
  size_t len = strlen(line);
  if (streamToUsb) {
    Serial.write((const uint8_t *)line, len);
  }
  if (streamToBle && bleClientConnected) {
    if (bleBatchLen + len >= sizeof(bleBatchBuf)) {
      flushBleBatch();
    }
    memcpy(bleBatchBuf + bleBatchLen, line, len);
    bleBatchLen += len;
    bleBatchCount++;
    if (bleBatchCount >= BLE_BATCH_SAMPLES) {
      flushBleBatch();
    }
  }
}

void startAcquisition(bool fromBle) {
  if (fromBle) streamToBle = true;
  else streamToUsb = true;

  if (isAcquiring) return;
  simReset();
  dspReset();
  bleBatchLen = 0;
  bleBatchCount = 0;

#if ENABLE_AD8232_SDN_CONTROL
  digitalWrite(SDN_PIN, HIGH);
  delay(SDN_WAKEUP_MS);
#endif

  portENTER_CRITICAL(&timerMux);
  pendingTicks = 0;
  portEXIT_CRITICAL(&timerMux);

  esp_timer_start_periodic(sampleTimer, ADC_PERIOD_US);
  isAcquiring = true;
  digitalWrite(LED_PIN, HIGH);
}

void stopAcquisition() {
  if (!isAcquiring) {
    streamToBle = false;
    streamToUsb = false;
    return;
  }
  esp_timer_stop(sampleTimer);
  flushBleBatch();
  isAcquiring = false;
  streamToBle = false;
  streamToUsb = false;

  portENTER_CRITICAL(&timerMux);
  pendingTicks = 0;
  portEXIT_CRITICAL(&timerMux);

  digitalWrite(LED_PIN, LOW);
#if ENABLE_AD8232_SDN_CONTROL
  digitalWrite(SDN_PIN, LOW);
#endif
}

void handleCommand(char cmd, bool fromBle) {
  if (cmd == '1') {
    startAcquisition(fromBle);
  } else if (cmd == '2') {
    stopAcquisition();
  } else if (cmd == 'B' || cmd == 'b') {
    char buf[24];
    snprintf(buf, sizeof(buf), "VBAT:%.3f\r\n", readBatteryVoltage());
    if (fromBle && bleClientConnected) {
      bleSendBytes((const uint8_t *)buf, strlen(buf));
    } else if (!fromBle) {
      Serial.print(buf);
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  pinMode(LO_PLUS_PIN, INPUT);
  pinMode(LO_MINUS_PIN, INPUT);
  pinMode(SDN_PIN, OUTPUT);
#if ENABLE_AD8232_SDN_CONTROL
  digitalWrite(SDN_PIN, LOW);   // Sleep AD8232 while idle
#else
  digitalWrite(SDN_PIN, HIGH);
#endif

  analogReadResolution(12);
  analogSetPinAttenuation(EMG_PIN, ADC_11db);
  analogSetPinAttenuation(VBAT_PIN, ADC_11db);

  esp_timer_create_args_t timerArgs = {};
  timerArgs.callback = &onSampleTimer;
  timerArgs.name = "emg_1khz";
  esp_timer_create(&timerArgs, &sampleTimer);

#if USE_BLE_CORE4
  bleSerial.onConnect([](const BLEConnInfo & /*info*/) {
    bleClientConnected = true;
  });
  bleSerial.onDisconnect([](const BLEConnInfo & /*info*/, uint8_t /*reason*/) {
    bleClientConnected = false;
  });
  bleSerial.begin(BLE_DEVICE_NAME);
#else
  BLEDevice::init(BLE_DEVICE_NAME);
  BLEDevice::setMTU(128);
  pServer = BLEDevice::createServer();
  pServer->setCallbacks(new ServerCallbacks());
  BLEService *pService = pServer->createService(NUS_SERVICE_UUID);
  pTxCharacteristic = pService->createCharacteristic(
    NUS_CHAR_TX_UUID,
    BLECharacteristic::PROPERTY_NOTIFY
  );
  pTxCharacteristic->addDescriptor(new BLE2902());
  BLECharacteristic *pRxCharacteristic = pService->createCharacteristic(
    NUS_CHAR_RX_UUID,
    BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR
  );
  pRxCharacteristic->setCallbacks(new RxCallbacks());
  pService->start();

  BLEAdvertising *pAdvertising = BLEDevice::getAdvertising();
  pAdvertising->addServiceUUID(NUS_SERVICE_UUID);
  pAdvertising->setScanResponse(true);
  pAdvertising->setMinPreferred(0x06);  // Prefer fast 7.5 ms BLE connection interval
  BLEDevice::startAdvertising();
#endif
  Serial.println("BLE 5.0 NUS READY (ESP32Roquiva)");
}

void loop() {
#if USE_BLE_CORE4
  while (bleSerial.available()) {
    int c = bleSerial.read();
    if (c == '1' || c == '2' || c == 'B' || c == 'b') {
      handleCommand((char)c, true);
    }
  }
#else
  if (pendingBleCmd != 0) {
    char c = pendingBleCmd;
    pendingBleCmd = 0;
    handleCommand(c, true);
  }
#endif
  while (Serial.available()) {
    handleCommand((char)Serial.read(), false);
  }

  // Stop BLE stream cleanly if the host disconnects without sending '2'
  if (isAcquiring && streamToBle && !bleClientConnected) {
    streamToBle = false;
    if (!streamToUsb) {
      stopAcquisition();
    }
  }

  if (isAcquiring) {
    uint32_t ticks = 0;
    portENTER_CRITICAL(&timerMux);
    if (pendingTicks > 0) {
      ticks = 1;
      pendingTicks--;
    }
    portEXIT_CRITICAL(&timerMux);

    if (ticks > 0) {
#if EMG_SIMULATED
      decimateCounter++;
      if (decimateCounter >= OVERSAMPLE_FACTOR) {
        decimateCounter = 0;
        char buf[16];
        snprintf(buf, sizeof(buf), "%.4f\r\n", (float)simNextSample());
        emitSampleLine(buf);
      }
#else
      double v_adc = (double)analogReadMilliVolts(EMG_PIN) / 1000.0;
      double v_ad8232 = v_adc * ADC_DIVIDER_INV;
      double v_env = dspStep(v_ad8232);
      decimateCounter++;
      if (decimateCounter >= OVERSAMPLE_FACTOR) {
        decimateCounter = 0;
        if (isElectrodeDisconnected()) {
          emitSampleLine("NaN\r\n");
        } else {
          char buf[16];
          snprintf(buf, sizeof(buf), "%.4f\r\n", (float)v_env);
          emitSampleLine(buf);
        }
      }
#endif
    }
  } else {
    unsigned long currentMillis = millis();
    if (currentMillis - previousBlinkMillis >= BLINK_INTERVAL_MS) {
      previousBlinkMillis = currentMillis;
      digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    }
  }
}
