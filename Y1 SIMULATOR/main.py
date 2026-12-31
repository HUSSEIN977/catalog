"""Start the Y1 Simulator."""
import sys

from PySide6.QtWidgets import QApplication

from y1.window import Window


def main() -> int:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Catalog.Y1Simulator")
    app = QApplication(sys.argv)
    app.setApplicationName("Y1 Simulator")
    window = Window()
    window.show()
    window.load()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
