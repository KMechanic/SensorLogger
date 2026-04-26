#!/bin/bash
# ============================================================
# setup.sh — One-click environment setup for Day 20
# Run this ONCE before running the sensor logger.
# Usage: bash setup.sh
# ============================================================

echo "🚀 Setting up Day 20 SensorLogger..."
echo ""

# Step 1: Create virtual environment
# A venv is an isolated Python sandbox — packages installed here
# don't affect your system Python or other projects
echo "📦 Creating virtual environment (venv/)..."
python3 -m venv venv

# Step 2: Activate the virtual environment
# After this, 'python' and 'pip' point to the venv versions
source venv/bin/activate
echo "✅ venv activated"

# Step 3: Upgrade pip (Python package installer) to latest
pip install --upgrade pip --quiet

# Step 4: Install mediapipe (required version: 0.10.33)
echo ""
echo "📥 Installing mediapipe 0.10.33..."
pip install mediapipe==0.10.33

# Step 5: Install all other project dependencies
echo ""
echo "📥 Installing sensor libraries..."
pip install \
    psutil \
    numpy \
    opencv-python \
    rich

# Step 6: Install pyaudio (microphone library)
# On Mac, pyaudio needs portaudio (C library) installed first via Homebrew
echo ""
echo "📥 Installing pyaudio (microphone support)..."
pip install pyaudio 2>/dev/null || {
    echo "⚠️  pyaudio direct install failed. Trying with portaudio..."
    echo "   (This requires Homebrew — installing portaudio first)"
    brew install portaudio 2>/dev/null && pip install pyaudio
}

echo ""
echo "✅ All done! Now run:"
echo "   source venv/bin/activate    ← activate venv (if not already)"
echo "   python main.py"
echo ""
echo "Controls once running:"
echo "   's' + Enter → export CSV"
echo "   'q' + Enter → quit"
echo "   Ctrl+C      → force quit"