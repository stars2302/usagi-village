"""PyInstaller 진입점."""
import sys
import traceback

from sdvpack.__main__ import main

if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        from sdvpack import core
        (core.data_dir() / "crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
