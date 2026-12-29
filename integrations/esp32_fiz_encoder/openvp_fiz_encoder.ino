// VirtualQ $15 DIY FIZ Lens Encoder (ESP32 + Dual AS5600 12-bit Magnetic Encoders)
// Streams "F:<0-4095>,Z:<0-4095>\n" at 200Hz over USB Serial (115200 baud) & Wi-Fi UDP (55552)

#include <Wire.h>
#include <WiFi.h>
#include <WiFiUdp.h>

TwoWire I2C_FOCUS = TwoWire(0);
TwoWire I2C_ZOOM  = TwoWire(1);

const uint8_t AS5600_ADDR = 0x36;
const char* WIFI_SSID = "YOUR_STUDIO_WIFI";
const char* WIFI_PASS = "YOUR_PASSWORD";
const char* PC_IP     = "192.168.1.100";
const uint16_t UDP_PORT = 55552;

WiFiUDP udp;

uint16_t readAS5600(TwoWire &bus) {
  bus.beginTransmission(AS5600_ADDR);
  bus.write(0x0C); // RAW ANGLE high byte
  if (bus.endTransmission(false) != 0) return 0;
  bus.requestFrom(AS5600_ADDR, (uint8_t)2);
  if (bus.available() < 2) return 0;
  uint16_t hi = bus.read();
  uint16_t lo = bus.read();
  return ((hi << 8) | lo) & 0x0FFF;
}

void setup() {
  Serial.begin(115200);
  I2C_FOCUS.begin(21, 22, 400000); // SDA=21, SCL=22
  I2C_ZOOM.begin(18, 19, 400000);  // SDA=18, SCL=19
  WiFi.begin(WIFI_SSID, WIFI_PASS);
}

void loop() {
  uint16_t f = readAS5600(I2C_FOCUS);
  uint16_t z = readAS5600(I2C_ZOOM);
  char buf[32];
  snprintf(buf, sizeof(buf), "F:%u,Z:%u\n", f, z);
  Serial.print(buf);
  if (WiFi.status() == WL_CONNECTED) {
    udp.beginPacket(PC_IP, UDP_PORT);
    udp.print(buf);
    udp.endPacket();
  }
  delay(5); // 200Hz
}
