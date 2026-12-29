# DIY ~$15 Live Zoom & Focus (FIZ) Lens Encoder

| Part | Approx. Cost | Purpose |
| :--- | :--- | :--- |
| **ESP32 DevKit v1** | ~$5 | Dual I2C + USB Serial + Wi-Fi UDP |
| **2x AS5600 12-bit Magnetic Encoders** | ~$4 | 4096-step contactless Focus & Zoom reading |
| **2x 0.8 MOD Follow-Focus Lens Gears** | ~$6 | 3D-printed or rubberized rings on lens |

## Wiring
- **Focus AS5600**: `VCC -> 3.3V`, `GND -> GND`, `SDA -> GPIO 21`, `SCL -> GPIO 22`
- **Zoom AS5600**: `VCC -> 3.3V`, `GND -> GND`, `SDA -> GPIO 18`, `SCL -> GPIO 19`

Flash `openvp_fiz_encoder.ino` via Arduino IDE, set `PC_IP`, and VirtualQ (`port 55552`) will automatically map live zoom/focus to focal length & interpolated distortion!
