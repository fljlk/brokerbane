"""Tests. Run from the repository folder with:  python -m unittest -v

Everything runs in a temporary folder with made-up people and brokers. Nothing is sent and nothing is downloaded.
"""
import sys
from pathlib import Path

# The tests run on a plain download, with nothing installed: the tool's code is in src/.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
