/*
 * ESTAÇÃO METEOROLÓGICA INTELIGENTE + SENTINELA DE PRESENÇA
 * Arduino Uno + Sensor Temperatura/Umidade DHT11 + Sensor de Movimento PIR (HC-SR501)
 *
 * Ligações (6 fios direto no Arduino Uno — sem precisar de protoboard nem resistor!):
 *
 *   1) Sensor DHT11 (azul furadinho — olhando a grade furadinha DE FRENTE com os
 *      4 pinos apontando para baixo, da ESQUERDA para a DIREITA):
 *        - Pino 1 (Esquerda) : VCC  -> Pino 5V do Arduino Uno
 *        - Pino 2            : DATA -> Pino D2 do Arduino Uno (pull-up interno ativo!)
 *        - Pino 3            : NC   -> Fica vazio / sem fio
 *        - Pino 4 (Direita)  : GND  -> Pino GND do Arduino Uno
 *      (Obs.: Se o seu DHT11 vier numa plaquinha de 3 pinos, siga os rótulos + / OUT / -)
 *
 *   2) Sensor de Presença PIR (HC-SR501 — cúpula branca):
 *      (Dica: você pode puxar de leve a cúpula branca para confirmar VCC / OUT / GND escritos na placa)
 *        - VCC        -> Pino IOREF do Uno (no Uno R3 é ligado direto na trilha 5V!)
 *        - OUT (meio) -> Pino D3 do Uno
 *        - GND        -> Outro pino GND do Uno
 *
 *   3) Opcional: Buzzer (+) no pino A1 e (-) no terceiro GND para alarme sonoro físico.
 *
 * Comandos via USB Serial (115200 baud):
 *   - ARM 1 / ARM 0     : Arma ou desarma o Alarme Sentinela de Presença
 *   - CLEAR             : Silencia alarme disparado
 *   - TEMP_MAX <graus>  : Define limite de alerta de temperatura alta (padrão 30.0 °C)
 */

#include <Arduino.h>
#include <math.h>

const uint8_t PIN_DHT    = 2;
const uint8_t PIN_PIR    = 3;
const uint8_t PIN_LED    = LED_BUILTIN; // Pino 13
const uint8_t PIN_BUZZER = A1;          // Buzzer opcional

enum DhtStatus : uint8_t {
  DHT_OK = 0,
  DHT_ERR_TIMEOUT = 1,
  DHT_ERR_CHECKSUM = 2
};

float lastTempC    = NAN;
float lastHumPct   = NAN;
float lastHeatIdxC = NAN;
float lastDewPtC   = NAN;
DhtStatus lastDhtStatus = DHT_ERR_TIMEOUT;

bool pirActive        = false;
bool lastPirState     = false;
uint32_t motionEvents = 0;
unsigned long lastMotionMs = 0;

bool sentryArmed      = false;
bool alarmTriggered   = false;
float tempAlertMaxC   = 30.0f;

unsigned long lastDhtReadMs  = 0;
unsigned long lastFastPollMs = 0;
unsigned long bootMs         = 0;

char cmdBuf[48];
uint8_t cmdLen = 0;

uint8_t consecutiveDhtErrors = 0;

// Mede a largura de um pulso por contagem direta de ciclos de CPU (preciso mesmo com noInterrupts!)
uint32_t expectPulseCycles(uint8_t level) {
  uint32_t count = 0;
  const uint32_t maxCycles = microsecondsToClockCycles(1000) / 16;
  while (digitalRead(PIN_DHT) == level) {
    if (count++ >= maxCycles) {
      return 0; // Timeout
    }
  }
  return count == 0 ? 1 : count;
}

DhtStatus readDHT11(float &outTempC, float &outHumPct) {
  uint8_t data[5] = {0, 0, 0, 0, 0};
  uint32_t cycles[80];

  // Garante linha em pull-up alto antes de iniciar
  pinMode(PIN_DHT, INPUT_PULLUP);
  delay(1);

  // Pulso de start: LOW por 20 ms
  pinMode(PIN_DHT, OUTPUT);
  digitalWrite(PIN_DHT, LOW);
  delay(20);

  // Secao critica (~4 ms) usando contagem de ciclos (independente do Timer0/micros)
  {
    noInterrupts();
    pinMode(PIN_DHT, INPUT_PULLUP);
    delayMicroseconds(55);

    // Resposta do DHT11: ~80 us LOW seguido de ~80 us HIGH
    if (expectPulseCycles(LOW) == 0 || expectPulseCycles(HIGH) == 0) {
      interrupts();
      return DHT_ERR_TIMEOUT;
    }

    // Captura rapida dos 40 pares (LOW ~50us, HIGH 26us ou 70us)
    for (int i = 0; i < 80; i += 2) {
      cycles[i]     = expectPulseCycles(LOW);
      cycles[i + 1] = expectPulseCycles(HIGH);
    }
    interrupts();
  }

  for (int i = 0; i < 40; i++) {
    uint32_t lowCycles  = cycles[2 * i];
    uint32_t highCycles = cycles[2 * i + 1];
    if (lowCycles == 0 || highCycles == 0) {
      return DHT_ERR_TIMEOUT;
    }
    data[i / 8] <<= 1;
    // Se o pulso HIGH durou mais ciclos que o pulso referencia LOW (~50us), eh bit 1!
    if (highCycles > lowCycles) {
      data[i / 8] |= 1;
    }
  }

  uint8_t sum = (uint8_t)(data[0] + data[1] + data[2] + data[3]);
  if (sum != data[4]) {
    return DHT_ERR_CHECKSUM;
  }

  float h = (float)data[0];
  if (data[1] < 10) h += data[1] * 0.1f;

  float t = (float)(data[2] & 0x7F);
  uint8_t tDec = data[3] & 0x7F;
  if (tDec < 10) t += tDec * 0.1f;
  if (data[2] & 0x80) t = -t;

  outHumPct = h;
  outTempC  = t;
  return DHT_OK;
}

// Ponto de Orvalho (Magnus-Tetens)
float computeDewPointC(float tempC, float humPct) {
  if (humPct <= 0.0f) return tempC;
  const float a = 17.27f;
  const float b = 237.7f;
  float alpha = ((a * tempC) / (b + tempC)) + log(humPct / 100.0f);
  return (b * alpha) / (a - alpha);
}

// Sensacao Termica / Heat Index (NOAA Steadman + Rothfusz convertido para Celsius)
float computeHeatIndexC(float tempC, float humPct) {
  float tf = tempC * 1.8f + 32.0f;
  float hi = 0.5f * (tf + 61.0f + ((tf - 68.0f) * 1.2f) + (humPct * 0.094f));

  if (hi >= 80.0f) {
    hi = -42.379f +
         2.04901523f * tf +
         10.14333127f * humPct +
        -0.22475541f * tf * humPct +
        -0.00683783f * tf * tf +
        -0.05481717f * humPct * humPct +
         0.00122874f * tf * tf * humPct +
         0.00085282f * tf * humPct * humPct +
        -0.00000199f * tf * tf * humPct * humPct;
  }
  return (hi - 32.0f) * (5.0f / 9.0f);
}

void emitTelemetry() {
  unsigned long now = millis();
  unsigned long secSinceMotion = (lastMotionMs == 0) ? 9999UL : ((now - lastMotionMs) / 1000UL);

  Serial.print(F("@WEATHER status="));
  if (lastDhtStatus == DHT_OK) Serial.print(F("OK"));
  else if (lastDhtStatus == DHT_ERR_TIMEOUT) Serial.print(F("TIMEOUT"));
  else Serial.print(F("CHECKSUM"));

  Serial.print(F(" temp="));
  if (isnan(lastTempC)) Serial.print(F("null"));
  else Serial.print(lastTempC, 1);

  Serial.print(F(" hum="));
  if (isnan(lastHumPct)) Serial.print(F("null"));
  else Serial.print(lastHumPct, 1);

  Serial.print(F(" heat="));
  if (isnan(lastHeatIdxC)) Serial.print(F("null"));
  else Serial.print(lastHeatIdxC, 1);

  Serial.print(F(" dew="));
  if (isnan(lastDewPtC)) Serial.print(F("null"));
  else Serial.print(lastDewPtC, 1);

  Serial.print(F(" pir="));
  Serial.print(pirActive ? 1 : 0);

  Serial.print(F(" motions="));
  Serial.print(motionEvents);

  Serial.print(F(" idleSec="));
  Serial.print(pirActive ? 0UL : secSinceMotion);

  Serial.print(F(" armed="));
  Serial.print(sentryArmed ? 1 : 0);

  Serial.print(F(" alarm="));
  Serial.print(alarmTriggered ? 1 : 0);

  Serial.print(F(" tempMax="));
  Serial.println(tempAlertMaxC, 1);
}

void processCommand(char* line) {
  while (*line == ' ') line++;
  if (*line == '\0') return;

  if (strncmp(line, "ARM ", 4) == 0) {
    sentryArmed = (atoi(line + 4) != 0);
    if (!sentryArmed) {
      alarmTriggered = false;
      noTone(PIN_BUZZER);
    }
    emitTelemetry();
  } else if (strncmp(line, "CLEAR", 5) == 0) {
    alarmTriggered = false;
    noTone(PIN_BUZZER);
    emitTelemetry();
  } else if (strncmp(line, "TEMP_MAX ", 9) == 0) {
    float v = atof(line + 9);
    if (v >= 10.0f && v <= 60.0f) {
      tempAlertMaxC = v;
    }
    emitTelemetry();
  } else if (strncmp(line, "STATUS", 6) == 0) {
    emitTelemetry();
  }
}

void pollSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      if (cmdLen > 0) {
        cmdBuf[cmdLen] = '\0';
        processCommand(cmdBuf);
        cmdLen = 0;
      }
    } else if (cmdLen < sizeof(cmdBuf) - 1) {
      if (c >= 'a' && c <= 'z') c = c - 'a' + 'A';
      cmdBuf[cmdLen++] = c;
    }
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_DHT, INPUT_PULLUP);
  pinMode(PIN_PIR, INPUT);
  pinMode(PIN_LED, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);

  bootMs = millis();
  delay(1200); // Aguarda estabilizacao inicial do DHT11
  float t0 = 0.0f, h0 = 0.0f;
  if (readDHT11(t0, h0) == DHT_OK) {
    lastDhtStatus = DHT_OK;
    lastTempC     = t0;
    lastHumPct    = h0;
    lastHeatIdxC  = computeHeatIndexC(t0, h0);
    lastDewPtC    = computeDewPointC(t0, h0);
  }
  lastDhtReadMs = millis();

  Serial.println(F("@INFO ESTACAO METEOROLOGICA INTELIGENTE PRONTA"));
  emitTelemetry();
}

void loop() {
  pollSerial();
  unsigned long now = millis();

  // 1. Leitura rapida (10 Hz) do sensor de presenca PIR
  if (now - lastFastPollMs >= 100) {
    lastFastPollMs = now;
    pirActive = (digitalRead(PIN_PIR) == HIGH);

    if (pirActive) {
      lastMotionMs = now;
    }

    if (pirActive && !lastPirState) {
      motionEvents++;
      if (sentryArmed) {
        alarmTriggered = true;
      }
    }

    // Controle do LED 13 e Buzzer opcional
    if (alarmTriggered) {
      bool blink = ((now / 200) % 2) == 0;
      digitalWrite(PIN_LED, blink ? HIGH : LOW);
      if (blink) tone(PIN_BUZZER, 1800, 120);
    } else {
      digitalWrite(PIN_LED, pirActive ? HIGH : LOW);
    }

    if (pirActive != lastPirState) {
      lastPirState = pirActive;
      emitTelemetry();
    }
  }

  // 2. Leitura periodica do DHT11 (a cada 2.1s conforme datasheet do DHT11)
  if (now - lastDhtReadMs >= 2100) {
    lastDhtReadMs = now;
    float t = 0.0f, h = 0.0f;
    DhtStatus st = readDHT11(t, h);
    if (st == DHT_OK) {
      consecutiveDhtErrors = 0;
      lastDhtStatus = DHT_OK;
      lastTempC     = t;
      lastHumPct    = h;
      lastHeatIdxC  = computeHeatIndexC(t, h);
      lastDewPtC    = computeDewPointC(t, h);
    } else {
      consecutiveDhtErrors++;
      if (consecutiveDhtErrors >= 3 || isnan(lastTempC)) {
        lastDhtStatus = st;
      }
    }
    emitTelemetry();
  }
}
