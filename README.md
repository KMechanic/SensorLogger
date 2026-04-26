# 📊 SensorLogger — Day 20 (Buildcored Orcas)

Multi-channel Data Acquisition system. Your MacBook as an NI-DAQ board.

## What It Does

Simultaneously logs 4 sensor channels every 100ms and displays them in a live terminal dashboard:

| Channel | Sensor | What It Measures |
|---|---|---|
| Mic RMS | Microphone | Sound energy level (0 = silence, 0.3+ = loud) |
| Cam Motion | Webcam | Physical movement (optical flow px/frame) |
| CPU % | Processor | How hard your CPU is working |
| Memory % | RAM | How much RAM is in use |
| **Net I/O** | Network | **KB/s sent + received (4th channel — new!)** |

## Hardware Concept

This mirrors a **National Instruments NI-DAQ board**:
- Multiple sensors → Multiple channels
- Shared timestamp → Synchronized sampling
- Ring buffer → Fixed-size rolling memory (200 samples = 20 seconds)
- 10 Hz sample rate → One reading per channel every 100ms
- Anomaly detection → Z-score alert (2.0σ threshold)

## Setup (MacBook M4)

```bash
# 1. Create virtual environment
python3 -m venv venv

# 2. Activate it (you'll see (venv) in your terminal prompt)
source venv/bin/activate

# 3. Install all dependencies
pip install mediapipe==0.10.33
pip install psutil pyaudio opencv-python rich numpy

# 4. Run it!
python main.py
```

> **Tip:** If pyaudio fails to install, run:
> `brew install portaudio && pip install pyaudio`

## Controls

| Key | Action |
|---|---|
| `s` + Enter | Export all data to a timestamped CSV file |
| `q` + Enter | Gracefully quit |
| `Ctrl+C` | Force quit |

## Anomaly Detection

Uses **Z-score method**:
- Calculates the mean and standard deviation of each channel's ring buffer
- If the current value is more than **2.0 standard deviations** from the mean → SPIKE alert
- Requires at least 20 samples before alerting (warm-up period)
- Tuned to 2.0σ (down from starter's 2.5σ) for higher sensitivity

## Changes from Starter

1. **4th channel added**: `net_io` — Network I/O in KB/s using `psutil.net_io_counters()`
2. **Anomaly threshold tuned**: `ANOMALY_SIGMA` reduced from `2.5` → `2.0`
3. **Beginner-friendly comments**: Every function and concept explained in plain English

## v2.0 Bridge

The ring buffer pattern here maps directly to embedded hardware:
- Ring buffer → circular buffer in microcontroller RAM or SD card sectors
- `push()` → DMA write from ADC to memory
- Sample rate → Timer interrupt frequency (e.g., `TIM2` at 10 Hz)
- CSV export → SD card write via SPI/SDIO

## Demo

```
╔══════════════════════════════════╗
║   📊 SensorLogger — Day 20       ║
║   Multi-Channel DAQ System       ║
╚══════════════════════════════════╝

┌─ SensorLogger — Multi-Channel DAQ Dashboard ──────────────────────────────┐
│ Channel       │   Latest   │   Mean     │  Std Dev  │ Sparkline      │Status│
│───────────────────────────────────────────────────────────────────────────│
│ Mic RMS       │ 0.0023 amp │ 0.0019     │ 0.0008    │ ▂▁▃▂▁▂▃▂▁▁▂▁── │ ● OK │
│ Cam Motion    │ 0.4821 px  │ 0.1203     │ 0.1891    │ ▁▁▂▁▁▁▁▁▁█▄▂▁─ │⚠SPIKE│
│ CPU %         │ 12.400 %   │ 9.8000     │ 2.1000    │ ▃▂▄▃▂▃▃▄▃▄▅▄▃─ │ ● OK │
│ Memory %      │ 67.800 %   │ 67.6500    │ 0.2100    │ ▄▄▄▄▄▄▄▄▄▄▄▄── │ ● OK │
│ Net I/O       │ 284.32 KB/s│ 45.2100    │ 89.3200   │ ▁▁▁▁▁▁▁▁▁▁▁▁█─ │⚠SPIKE│
└────────────────────────────────────────────────────────────────────────────┘
 Samples: 47/200 | Rate: 10 Hz | Anomaly σ: 2.0 | 's'+Enter→CSV | 'q'→quit
 ⚠ Cam Motion ↑ 0.482 px/frame | Net I/O ↑ 284.32 KB/s
```