from pathlib import Path
import sys


CORE_DIRECTORY = Path(__file__).resolve().parent / "bazar-store" / "core"
sys.path.insert(0, str(CORE_DIRECTORY))

from app import app
