"""
╔══════════════════════════════════════════════════════════════╗
║         BUILDCORED ORCAS — Day 20: SensorLogger              ║
║         Multi-Channel Data Acquisition (DAQ)                  ║
╚══════════════════════════════════════════════════════════════╝

WHAT THIS PROJECT DOES (Big Picture):
--------------------------------------
Imagine your laptop as a professional "sensor board" (like a
National Instruments NI-DAQ board used in labs and factories).
Those boards plug in sensors (temperature, pressure, vibration...)
and record ALL of them at the same time on a shared clock.

We're doing the same thing in software:
  - Microphone  → measures sound level (RMS amplitude)
  - Webcam      → measures physical motion (optical flow)
  - CPU/Memory  → measures processor & RAM load
  - Network     → measures internet traffic bytes/sec  ← 4th channel (NEW)

All channels share one clock (100ms intervals = 10 samples/sec).
Data is stored in a "ring buffer" — a fixed-size memory that
automatically overwrites the oldest data when it's full,
just like a security camera that loops over old footage.

HARDWARE CONCEPT:
  Ring Buffer  → fixed RAM on a DAQ chip, oldest data rolls off
  Sample Rate  → 10 Hz = 10 readings per second per channel
  Anomaly      → alert when a sensor reading is unusually high/low

HOW TO RUN:
  python day20_sensor_logger.py
  Press 's' + Enter → export CSV file
  Press 'q' + Enter → quit
  Ctrl+C            → force quit
"""

# ============================================================
# IMPORTS — loading the tools we need
# ============================================================

import time           # For sleeping between samples (timing our 100ms)
import threading      # For running all sensor readers AT THE SAME TIME
import collections    # For deque — the ring buffer data structure
import csv            # For exporting data to spreadsheet-readable files
import sys            # For sys.exit() when something is missing
import os             # For OS-level operations
from datetime import datetime  # For adding timestamps to filenames

import numpy as np    # Fast math library — used for RMS, mean, std
import psutil         # System stats library: CPU, RAM, battery, network
import cv2            # OpenCV: computer vision library for camera

# PyAudio: reads raw audio data from your microphone
import pyaudio

# Rich: makes beautiful terminal dashboards (tables, colors, panels)
try:
    from rich.live import Live          # Keeps the display updating live
    from rich.table import Table        # Creates the data table
    from rich.console import Console    # Controls terminal output
    from rich.panel import Panel        # Draws a box around the table
    from rich import box                # Different box drawing styles
    console = Console()
except ImportError:
    print("Missing 'rich'. Run: pip install rich")
    sys.exit(1)


# ============================================================
# CONFIGURATION — the knobs you can turn
# ============================================================

# How many times per second we read ALL sensors
# 10 Hz = once every 100 milliseconds
SAMPLE_RATE_HZ = 10

# How many past readings to store per channel
# Like a security camera that keeps the last 200 seconds of footage
RING_BUFFER_SIZE = 200

# How many samples to show in the sparkline (mini graph)
DISPLAY_HISTORY = 25

# ============================================================
# RING BUFFER — the core data structure
# ============================================================
# A ring buffer (also called circular buffer) is a fixed-size list
# where new data pushes out the oldest data automatically.
# Think of it like a conveyor belt — new items arrive on one end,
# old items fall off the other end.
#
# Python's collections.deque with maxlen does exactly this!
# deque(maxlen=5): [1, 2, 3, 4, 5] → push 6 → [2, 3, 4, 5, 6]
# ============================================================

class SensorChannel:
    """
    Represents ONE sensor channel in our DAQ system.
    
    Each channel has:
      - name:       Human-readable label (e.g., "Mic RMS")
      - unit:       What the values mean (e.g., "amplitude", "%")
      - color:      Color for the terminal display
      - values:     The ring buffer storing the last 200 readings
      - timestamps: When each reading was taken (Unix time)
      - lock:       Thread safety — prevents two threads writing at once
                    (like a "do not disturb" sign on the data)
    """
    
    def __init__(self, name, unit, color="white"):
        # Store channel metadata
        self.name = name
        self.unit = unit
        self.color = color
        
        # The ring buffer — automatically drops oldest when full
        # maxlen=RING_BUFFER_SIZE means it never grows beyond that
        self.values = collections.deque(maxlen=RING_BUFFER_SIZE)
        self.timestamps = collections.deque(maxlen=RING_BUFFER_SIZE)
        
        # Thread lock: prevents race conditions when multiple threads
        # try to read/write the same data simultaneously
        self.lock = threading.Lock()

    def push(self, value):
        """Add a new reading to the ring buffer."""
        # 'with self.lock' means: lock the data, do work, then unlock
        # This prevents corrupted data if two threads write at once
        with self.lock:
            self.values.append(float(value))
            self.timestamps.append(time.time())  # Current Unix timestamp

    def latest(self):
        """Get the most recent reading (right end of the deque)."""
        with self.lock:
            return self.values[-1] if self.values else 0.0

    def history(self, n=DISPLAY_HISTORY):
        """Get the last N readings as a plain list (for sparkline)."""
        with self.lock:
            # Convert deque to list, then slice the last n items
            return list(self.values)[-n:]

    def mean(self):
        """Calculate the average of all stored values."""
        with self.lock:
            vals = list(self.values)
            # np.mean([1,2,3,4,5]) = 3.0
            return float(np.mean(vals)) if vals else 0.0

    def std(self):
        """Calculate the standard deviation — how spread out the values are.
        
        Low std = values are stable (CPU idle at ~5%)
        High std = values are jumpy (CPU spiking up and down)
        """
        with self.lock:
            vals = list(self.values)
            # Need at least 2 values to calculate spread
            return float(np.std(vals)) if len(vals) > 1 else 0.0


# ============================================================
# SENSOR CHANNELS — creating all our "data ports"
# ============================================================

channels = {
    # Channel 1: Microphone sound level
    "mic_rms": SensorChannel("Mic RMS", "amplitude", "cyan"),
    
    # Channel 2: Camera motion detection
    "cam_motion": SensorChannel("Cam Motion", "px/frame", "green"),
    
    # Channel 3: CPU usage percentage
    "cpu_pct": SensorChannel("CPU %", "%", "yellow"),
    
    # Channel 4 (from starter): RAM usage percentage
    "mem_pct": SensorChannel("Memory %", "%", "magenta"),
    
    # ★ TODO #1 FULFILLED — 4th NEW Channel: Network I/O
    # Measures how many bytes your laptop sends+receives per second
    # This spikes when you're downloading, streaming, or on a video call
    # Great for detecting: "something is using my internet!"
    "net_io": SensorChannel("Net I/O", "KB/s", "blue"),
}


# ============================================================
# SENSOR READERS — the functions that gather real data
# Each reader runs in its OWN THREAD so they all run simultaneously
# ============================================================

# This flag is how the main program tells all threads to stop
running = True


# ─── READER 1: Microphone (Sound Level) ───────────────────────
# HOW IT WORKS:
#   1. Opens the microphone as an audio stream
#   2. Every 100ms, reads a "chunk" of raw audio samples
#   3. Calculates RMS (Root Mean Square) = the energy/volume level
#   4. RMS formula: sqrt(average of all samples²)
#   Silent room → RMS ≈ 0.001
#   Loud talking → RMS ≈ 0.05-0.2
#   Clapping    → RMS ≈ 0.3+
# ──────────────────────────────────────────────────────────────
def mic_reader():
    try:
        # Initialize PyAudio — the interface to your sound hardware
        pa = pyaudio.PyAudio()
        
        # Find the first microphone input device
        dev = None
        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info['maxInputChannels'] > 0:
                dev = i
                break
        
        if dev is None:
            print("[Warning] No microphone found — mic channel will be 0.0")
            return
        
        # Open the microphone stream
        # format=paFloat32: audio as floating point numbers (-1.0 to 1.0)
        # channels=1: mono (one microphone)
        # rate=16000: 16,000 audio samples per second (standard quality)
        # frames_per_buffer=1600: read 1600 samples at a time
        #   1600 samples ÷ 16000 samples/sec = 0.1 sec = 100ms ✓
        stream = pa.open(
            format=pyaudio.paFloat32,
            channels=1,
            rate=16000,
            input=True,
            input_device_index=dev,
            frames_per_buffer=1600
        )
        
        while running:
            try:
                # Read raw audio bytes from microphone
                data = stream.read(1600, exception_on_overflow=False)
                
                # Convert raw bytes → numpy array of float32 numbers
                samples = np.frombuffer(data, dtype=np.float32)
                
                # Calculate RMS: sqrt(mean(samples²))
                # This is the "energy" of the sound — louder = higher RMS
                rms = float(np.sqrt(np.mean(samples ** 2)))
                
                channels["mic_rms"].push(rms)
            except Exception:
                pass  # Ignore occasional audio glitches
            
            time.sleep(1.0 / SAMPLE_RATE_HZ)  # Wait 100ms for next sample
        
        # Clean up audio resources when done
        stream.stop_stream()
        stream.close()
        pa.terminate()
        
    except Exception as e:
        # If microphone fails entirely, push zeros so dashboard still works
        print(f"[Warning] Mic unavailable: {e}")
        while running:
            channels["mic_rms"].push(0.0)
            time.sleep(1.0 / SAMPLE_RATE_HZ)


# ─── READER 2: Camera (Motion Detection via Optical Flow) ─────
# HOW IT WORKS:
#   1. Opens your webcam and grabs frames at ~10fps
#   2. Converts each frame to grayscale (color doesn't help for motion)
#   3. Uses "Optical Flow" to compare current frame vs previous frame
#   4. Optical Flow asks: "For each pixel, how far did it move?"
#   5. We average all the movement distances → "motion magnitude"
#
#   What is Optical Flow?
#   Imagine each pixel in the frame has an arrow showing where it moved.
#   A person walking → big arrows. Static background → tiny arrows.
#   cv2.calcOpticalFlowFarneback() computes all these arrows efficiently.
#   The output is a 2D array where each cell = (dx, dy) motion vector.
# ──────────────────────────────────────────────────────────────
def cam_reader():
    # Try to open camera index 0 (built-in webcam), then 1 (external)
    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        cap = cv2.VideoCapture(1)
    
    if not cap.isOpened():
        # Camera failed — push zeros so other channels still work
        print("[Warning] Camera not found — cam_motion will be 0.0")
        while running:
            channels["cam_motion"].push(0.0)
            time.sleep(1.0 / SAMPLE_RATE_HZ)
        return
    
    prev_gray = None  # We'll store the previous frame here
    
    while running:
        # Grab one frame from the camera
        ret, frame = cap.read()
        
        if not ret:
            channels["cam_motion"].push(0.0)
            time.sleep(1.0 / SAMPLE_RATE_HZ)
            continue
        
        # Convert color frame (BGR) → grayscale
        # Grayscale is just brightness — optical flow only needs brightness
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        
        # Shrink frame to 160×120 — much faster to process, same accuracy
        gray = cv2.resize(gray, (160, 120))
        
        if prev_gray is not None:
            # OPTICAL FLOW — the key computer vision technique here!
            # Farnebäck algorithm computes dense optical flow:
            # Every pixel gets a motion vector (dx, dy)
            #
            # Parameters explained:
            #   prev_gray, gray → the two frames to compare
            #   None            → no initial flow estimate
            #   0.5             → pyramid scale (shrinks image 50% each level)
            #   3               → pyramid levels (multi-scale analysis)
            #   15              → window size (how big a neighborhood to check)
            #   3               → iterations per pyramid level
            #   5               → polynomial expansion neighborhood size
            #   1.2             → polynomial sigma (smoothing)
            #   0               → no flags
            flow = cv2.calcOpticalFlowFarneback(
                prev_gray, gray, None,
                0.5, 3, 15, 3, 5, 1.2, 0
            )
            
            # flow shape: (120, 160, 2) — last dim is (dx, dy)
            # Magnitude of each vector: sqrt(dx² + dy²)
            # Mean magnitude across all pixels = overall motion level
            magnitude = float(np.mean(
                np.sqrt(flow[..., 0] ** 2 + flow[..., 1] ** 2)
            ))
            channels["cam_motion"].push(magnitude)
        else:
            # First frame — no previous frame to compare yet
            channels["cam_motion"].push(0.0)
        
        prev_gray = gray  # Save current frame as "previous" for next loop
        time.sleep(1.0 / SAMPLE_RATE_HZ)
    
    cap.release()  # Release the camera when done


# ─── READER 3: CPU + Memory (System Stats) ────────────────────
# HOW IT WORKS:
#   psutil is a library that talks to your operating system to get
#   hardware stats. These are straightforward percentage values.
#
#   cpu_percent()  → 0-100% of processor being used
#   virtual_memory().percent → 0-100% of RAM being used
# ──────────────────────────────────────────────────────────────
def system_reader():
    while running:
        # cpu_percent(interval=None) → non-blocking, instant read
        # Uses the OS's own CPU measurement
        channels["cpu_pct"].push(psutil.cpu_percent(interval=None))
        
        # virtual_memory().percent → RAM used / total RAM * 100
        channels["mem_pct"].push(psutil.virtual_memory().percent)
        
        time.sleep(1.0 / SAMPLE_RATE_HZ)


# ─── READER 4 (NEW): Network I/O ──────────────────────────────
# HOW IT WORKS:
#   1. Read total bytes sent+received RIGHT NOW (call it snapshot_a)
#   2. Wait 100ms
#   3. Read total bytes sent+received AGAIN (call it snapshot_b)
#   4. (snapshot_b - snapshot_a) / 0.1 seconds = bytes per second
#   5. Convert to KB/s for readability (÷ 1024)
#
#   Why difference instead of absolute?
#   psutil gives CUMULATIVE bytes since boot.
#   A MacBook might have sent 50 GB total since last restart.
#   The CHANGE per 100ms tells us current throughput.
#
#   Real-world spikes:
#   YouTube stream → ~500 KB/s
#   Zoom call      → ~200 KB/s
#   File upload    → 1000+ KB/s
#   Idle           → 1-10 KB/s (background sync, telemetry)
# ──────────────────────────────────────────────────────────────
def net_reader():
    # Get the initial snapshot (bytes since boot)
    prev_counters = psutil.net_io_counters()
    prev_time = time.time()
    
    while running:
        time.sleep(1.0 / SAMPLE_RATE_HZ)  # Wait 100ms
        
        try:
            # Get new snapshot
            curr_counters = psutil.net_io_counters()
            curr_time = time.time()
            
            # Calculate elapsed time (should be ~0.1s but can vary)
            dt = curr_time - prev_time
            
            if dt > 0:
                # Total bytes transferred = sent + received (both directions)
                prev_total = prev_counters.bytes_sent + prev_counters.bytes_recv
                curr_total = curr_counters.bytes_sent + curr_counters.bytes_recv
                
                # Rate = change in bytes / change in time = bytes/second
                # ÷ 1024 converts bytes → kilobytes
                rate_kbps = (curr_total - prev_total) / dt / 1024.0
                
                channels["net_io"].push(max(0.0, rate_kbps))  # Never negative
            
            # Current snapshot becomes "previous" for next iteration
            prev_counters = curr_counters
            prev_time = curr_time
            
        except Exception as e:
            channels["net_io"].push(0.0)


# ============================================================
# ANOMALY DETECTION — the alert system
# ============================================================
# HOW IT WORKS (Statistical Anomaly Detection):
#
#   We use "Z-score" method:
#     Z = (current_value - mean) / standard_deviation
#
#   If Z > ANOMALY_SIGMA → the value is unusually far from normal
#
#   Example:
#     CPU normally runs at 20% ± 5% (mean=20, std=5)
#     Suddenly CPU hits 45%
#     Z = (45 - 20) / 5 = 5.0 → FAR above normal → ANOMALY!
#
#   ANOMALY_SIGMA = 2.0 means:
#     "Alert me if the value is more than 2 standard deviations away"
#     In statistics, 95.4% of normal values fall within ±2 std
#     So we're alerting on the unusual 4.6%
#
# ★ TODO #2 FULFILLED — Tuned from 2.5 → 2.0 (more sensitive)
#   Lower = catches more spikes (may have false alarms)
#   Higher = only catches big spikes (may miss subtle ones)
# ============================================================

ANOMALY_SIGMA = 2.0  # Trigger alert if value is 2+ std devs from mean

# Ring buffer for storing recent alert messages (shows last 5)
anomaly_log = collections.deque(maxlen=5)


def check_anomalies():
    """
    Check every channel for anomalous values.
    Returns a list of alert strings for channels that are spiking.
    
    Requires at least 20 samples before checking (need enough data
    for mean/std to be meaningful — like needing a baseline).
    """
    alerts = []
    
    for name, ch in channels.items():
        # Skip if we don't have enough history yet
        if len(ch.values) < 20:
            continue
        
        val = ch.latest()   # The most recent reading
        mean = ch.mean()    # Average of all stored readings
        std = ch.std()      # Spread of stored readings
        
        # std > 1e-6 guards against division by zero (if channel is
        # completely flat, std would be 0 and we can't divide by it)
        if std > 1e-6 and abs(val - mean) > ANOMALY_SIGMA * std:
            # Show direction: ↑ if spiking up, ↓ if crashing down
            direction = "↑" if val > mean else "↓"
            alerts.append(f"{ch.name} {direction} {val:.3f} {ch.unit}")
    
    return alerts


# ============================================================
# SPARKLINE — the mini graph in the terminal
# ============================================================
# A sparkline is a tiny bar chart made of Unicode block characters.
# Higher values → taller blocks
#
# The block characters, from empty to full:
#   " " (space) → ▁ → ▂ → ▃ → ▄ → ▅ → ▆ → ▇ → █
#   index:  0      1    2    3    4    5    6    7    8
#
# Each value is mapped to a character based on where it falls
# between the minimum and maximum value in the history.
# ============================================================

def sparkline(values, width=25):
    """Convert a list of values into a mini ASCII bar chart string."""
    
    # Unicode block chars: space through full block
    chars = " ▁▂▃▄▅▆▇█"
    
    if not values:
        return "─" * width
    
    lo = min(values)
    hi = max(values)
    
    # If all values are the same (flat line), show dashes
    if hi == lo:
        return "─" * width
    
    result = ""
    for v in values[-width:]:  # Only show last 'width' samples
        # Map value to 0.0-1.0 range, then to char index 0-8
        idx = int((v - lo) / (hi - lo) * (len(chars) - 1))
        result += chars[idx]
    
    # Pad with dashes if we have fewer samples than width
    return result.ljust(width, "─")


# ============================================================
# RICH DASHBOARD — building the live terminal display
# ============================================================
# Rich is a Python library that makes beautiful terminal output.
# We build a Table with one row per sensor channel, plus a Panel
# wrapper that shows anomaly alerts and controls at the bottom.
# ============================================================

def build_dashboard():
    """
    Construct the entire terminal dashboard as a Rich Panel.
    This function is called ~4 times per second to refresh the display.
    """
    
    # Create the main table
    t = Table(
        title="[bold]SensorLogger — Multi-Channel DAQ Dashboard[/bold]",
        box=box.ROUNDED,         # Rounded corners style
        show_header=True,
        header_style="bold cyan",
        expand=True,             # Use full terminal width
    )
    
    # Define columns
    t.add_column("Channel",   style="bold",    width=14)   # Sensor name
    t.add_column("Latest",    justify="right", width=14)   # Current reading
    t.add_column("Mean",      justify="right", width=10)   # Running average
    t.add_column("Std Dev",   justify="right", width=10)   # Variability
    t.add_column("Sparkline", width=27)                    # Mini graph
    t.add_column("Status",    width=10)                    # OK or SPIKE
    
    # Add one row per channel
    for name, ch in channels.items():
        val  = ch.latest()   # Most recent value
        mean = ch.mean()     # Average
        std  = ch.std()      # Standard deviation
        hist = ch.history()  # Last 25 values for sparkline
        spark = sparkline(hist)  # Convert to ASCII art
        
        # Check if this channel is in anomaly state
        is_anomaly = (
            std > 1e-6 and          # Not a flat line
            len(ch.values) >= 20 and # Have enough data
            abs(val - mean) > ANOMALY_SIGMA * std  # Z-score check
        )
        
        # Color the status indicator
        if is_anomaly:
            status = "[red bold]⚠ SPIKE[/red bold]"
        else:
            status = "[green]● OK[/green]"
        
        # Add the row with rich color markup
        t.add_row(
            f"[{ch.color}]{ch.name}[/{ch.color}]",
            f"[{ch.color}]{val:.4f}[/{ch.color}] [dim]{ch.unit}[/dim]",
            f"{mean:.4f}",
            f"{std:.4f}",
            f"[{ch.color}]{spark}[/{ch.color}]",
            status,
        )
    
    # Check for anomalies and update the log
    alerts = check_anomalies()
    if alerts:
        anomaly_log.extend(alerts)
    
    # Build the status bar text at the bottom of the panel
    sample_count = min(len(ch.values) for ch in channels.values())
    stats_text = (
        f"[dim]Samples: {sample_count}/{RING_BUFFER_SIZE} | "
        f"Rate: {SAMPLE_RATE_HZ} Hz | "
        f"Anomaly σ: {ANOMALY_SIGMA} | "
        f"Press 's'+Enter → CSV export | 'q'+Enter → quit[/dim]"
    )
    
    # Anomaly log — show the last 3 alerts
    if anomaly_log:
        recent = list(anomaly_log)[-3:]
        alert_text = "[red]⚠ " + " | ".join(recent) + "[/red]"
    else:
        if sample_count >= 20:
            alert_text = "[green]✓ No anomalies detected[/green]"
        else:
            alert_text = f"[yellow]⏳ Warming up... ({sample_count}/20 samples)[/yellow]"
    
    # Wrap the table in a Panel with subtitle showing status
    return Panel(
        t,
        subtitle=f"{stats_text}\n{alert_text}",
        border_style="cyan",
        padding=(0, 1),
    )


# ============================================================
# CSV EXPORT — saving data to a file
# ============================================================
# When you press 's', this creates a CSV file you can open in Excel.
# Each row = one timestamp, columns = values for all channels.
# We align by index since all channels sample at the same rate.
# ============================================================

def export_csv():
    """Export all ring buffer data to a timestamped CSV file."""
    
    # Create a filename like: sensorlog_143022.csv (hour-min-sec)
    fname = f"sensorlog_{datetime.now().strftime('%H%M%S')}.csv"
    
    with open(fname, "w", newline="") as f:
        writer = csv.writer(f)
        
        # Header row: timestamp, then one column per channel
        header = ["timestamp"] + list(channels.keys())
        writer.writerow(header)
        
        # Find the shortest channel (all should be equal, but just in case)
        min_len = min(len(ch.timestamps) for ch in channels.values())
        
        # Write one row per sample
        for i in range(min_len):
            # Use the timestamp from the first channel as the shared clock
            ts = list(list(channels.values())[0].timestamps)[i]
            
            # Collect the value from each channel at this sample index
            row = [ts] + [list(ch.values)[i] for ch in channels.values()]
            writer.writerow(row)
    
    console.print(f"\n[bold green]✓ Exported {fname} ({min_len} rows)[/bold green]")
    return fname


# ============================================================
# MAIN — the program entry point
# ============================================================
# This is where everything starts:
#   1. Print startup message
#   2. Launch all sensor reader threads
#   3. Wait for initial data to arrive
#   4. Start the live dashboard
#   5. Handle 's' (export) and 'q' (quit) commands
# ============================================================

def main():
    global running
    
    console.print("\n[bold cyan]╔══════════════════════════════════╗[/bold cyan]")
    console.print("[bold cyan]║   📊 SensorLogger — Day 20       ║[/bold cyan]")
    console.print("[bold cyan]║   Multi-Channel DAQ System       ║[/bold cyan]")
    console.print("[bold cyan]╚══════════════════════════════════╝[/bold cyan]\n")
    
    console.print("[dim]Starting sensor threads...[/dim]")
    
    # ── Launch all sensor threads ───────────────────────────
    # Each thread runs its reader function independently.
    # daemon=True means: "kill this thread when the main program exits"
    # Without daemon=True, the threads would keep running even after
    # you press Ctrl+C — your program would appear to freeze!
    # ────────────────────────────────────────────────────────
    threads = [
        threading.Thread(target=mic_reader,    daemon=True, name="MicReader"),
        threading.Thread(target=cam_reader,    daemon=True, name="CamReader"),
        threading.Thread(target=system_reader, daemon=True, name="SysReader"),
        threading.Thread(target=net_reader,    daemon=True, name="NetReader"),  # ← NEW
    ]
    
    for t in threads:
        t.start()
        console.print(f"  [green]✓[/green] Started [bold]{t.name}[/bold]")
    
    # ── Wait for initial data ───────────────────────────────
    # Threads need a moment to start producing data.
    # We wait 1.5 seconds before showing the dashboard.
    # ────────────────────────────────────────────────────────
    console.print("\n[dim]Warming up sensors (1.5s)...[/dim]")
    time.sleep(1.5)
    console.print("[green]✓ All sensors active![/green]")
    console.print("[dim]Press 's' + Enter to export CSV. 'q' + Enter or Ctrl+C to quit.[/dim]\n")
    
    # ── Input listener thread ───────────────────────────────
    # We run keyboard input on a SEPARATE thread because input() is
    # "blocking" — it freezes the program until you press Enter.
    # By isolating it in its own thread, the dashboard keeps updating
    # while we wait for your keypress.
    # ────────────────────────────────────────────────────────
    export_flag = threading.Event()  # A signal: "user wants to export"
    
    def input_listener():
        """Runs in its own thread, listens for keyboard commands."""
        global running
        while running:
            try:
                cmd = input().strip().lower()
                if cmd == 's':
                    export_flag.set()   # Raise the export flag
                elif cmd == 'q':
                    running = False     # Signal all threads to stop
                    break
            except (EOFError, OSError):
                break  # stdin was closed, stop listening
    
    input_thread = threading.Thread(target=input_listener, daemon=True)
    input_thread.start()
    
    # ── Live Dashboard ──────────────────────────────────────
    # Live() is a Rich context manager that:
    #   - Takes over the terminal
    #   - Redraws our table X times per second (refresh_per_second=4)
    #   - Cleans up properly when we exit
    #
    # refresh_per_second=4 → redraw 4x/sec to avoid flicker
    # (Higher rates cause flickering on most terminals)
    # ────────────────────────────────────────────────────────
    try:
        with Live(
            build_dashboard(),
            refresh_per_second=4,   # 4 redraws/sec avoids flicker
            console=console,
            screen=False,           # Don't take over full screen
        ) as live:
            while running:
                # Update the dashboard with fresh sensor data
                live.update(build_dashboard())
                
                # Check if user requested CSV export
                if export_flag.is_set():
                    export_csv()
                    export_flag.clear()  # Reset the flag
                
                # Sleep until next refresh
                # 0.25s = 4 updates/sec matches refresh_per_second=4
                time.sleep(0.25)
    
    except KeyboardInterrupt:
        # Ctrl+C pressed — graceful shutdown
        pass
    
    finally:
        # ── Cleanup ─────────────────────────────────────────
        # Set running=False so all threads know to stop
        running = False
        
        console.print("\n[bold]SensorLogger stopped.[/bold]")
        console.print("[dim]See you tomorrow for Day 21! 🚀[/dim]\n")


# ── Program entry point ─────────────────────────────────────
# This line means: "Only run main() if THIS file is run directly"
# (not if it's imported as a module by another file)
# ──────────────────────────────────────────────────────────────
if __name__ == "__main__":
    main()