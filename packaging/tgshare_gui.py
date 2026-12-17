"""Punto de entrada para PyInstaller (el ejecutable `tgshare.exe` sin consola)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from tgshare.client.gui.app import main

    sys.exit(main())
