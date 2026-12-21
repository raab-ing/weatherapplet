"""PyInstaller entry: Weather.exe [--settings|--test-window|--fetch lat lon]"""
import sys
from weather.__main__ import main

if __name__ == "__main__":
    sys.exit(main(sys.argv))
