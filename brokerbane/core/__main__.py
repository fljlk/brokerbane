"""python -m brokerbane.core"""
import sys

from .cli import main

sys.exit(main() or 0)
