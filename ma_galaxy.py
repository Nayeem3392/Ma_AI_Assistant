"""Ma AI Assistant launcher (kept for backward compatibility).

The assistant now lives in the `ma` package. This file simply starts it:
    python ma_galaxy.py            -> Jarvis HUD
    python ma_galaxy.py --text     -> terminal chat
    python ma_galaxy.py --voice    -> microphone mode
"""
import sys

from ma.cli import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["--hud"]))
