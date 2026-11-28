"""Re-exports the production slider captcha solver from repository root."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from captcha_slider import *  # noqa: F401,F403,E402
