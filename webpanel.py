"""Compatibility entry point for the Father PADMIN web panel.

The panel implementation lives in webpage.py; main.py imports webpanel.py.
Keep this shim so the packaged Railway deployment starts the existing panel.
"""
from webpage import app, run_webpanel, start_webpanel_thread

__all__ = ["app", "run_webpanel", "start_webpanel_thread"]
