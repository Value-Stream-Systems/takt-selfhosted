"""Shared test setup: keep planner pins out of the real data directory."""
import os
import tempfile

# focus.py persists pins next to the planner settings; tests get a throwaway file
os.environ["TAKT_PINS_FILE"] = os.path.join(tempfile.mkdtemp(prefix="takt-tests-"), "takt_pins.json")
