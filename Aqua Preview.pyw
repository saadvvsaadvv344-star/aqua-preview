"""Double-click to open Aqua Preview (no console window). You can also drop a folder or an HTML file onto this file."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import preview_app

if __name__ == "__main__":
    sys.exit(preview_app.main(sys.argv[1:]))
