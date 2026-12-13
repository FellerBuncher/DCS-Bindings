import os
import sys
import tempfile
import traceback
from pathlib import Path


def selftest(report: Path) -> int:
    """Check a packaged build: read this PC's DCS setup and render into a temp folder.

    Nothing is written to DCS folders or to the user's settings.
    """
    lines, status = [], 0
    with tempfile.TemporaryDirectory() as temp:
        os.environ["DCSKB_HOME"] = str(Path(temp) / "home")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            import ssl

            from PySide6.QtCore import QBuffer
            from PySide6.QtPdf import QPdfDocument
            from PySide6.QtWidgets import QApplication

            from dcskb.core.service import KneeboardService
            from dcskb.ui.main_window import MainWindow

            app = QApplication.instance() or QApplication(sys.argv[:1])
            ssl.create_default_context()              # picture downloads need this
            service = KneeboardService()
            service.config["output_dir"] = str(Path(temp) / "out")
            service.config["reminder_dir"] = str(Path(temp) / "desktop")
            window = MainWindow(service)
            if window.logo.pixmap().isNull() or window.windowIcon().pixmap(32).isNull():
                raise RuntimeError("bundled logo or icon missing")
            lines.append(f"window ok; hardware entries: {len(service.hardware.components)}")
            installations = service.detect()
            lines.append(f"installations: {[i.label for i in installations]}")
            if installations:
                messages: list[str] = []
                scan = service.run_scan(installations[0], log=messages.append)
                defaults = sum(b.source == "default" for m in scan.modules
                               for items in m.bindings.values() for b in items)
                problems = [m for m in messages if "unavailable" in m or "unreadable" in m]
                lines.append(f"modules: {len(scan.modules)}; devices: {len(scan.devices)}; "
                             f"default bindings: {defaults}; default-profile problems: {problems}")
                if scan.modules:
                    results = service.generate(scan.modules[:2], log=messages.append)
                    lines.append(f"pages generated: {sum(len(r.files) for r in results)}")
                    reminders = list(Path(temp, "desktop").glob("*.pdf"))
                    lines.append(f"grip reminder PDF: {bool(reminders)}")
                    if reminders:                     # PDF import must be able to read one
                        data = QBuffer()              # in memory: a loaded file stays locked
                        data.setData(reminders[0].read_bytes())
                        data.open(QBuffer.ReadOnly)
                        document = QPdfDocument()
                        document.load(data)
                        if document.pageCount() < 1:
                            raise RuntimeError("PDF reader cannot open a PDF")
                        lines.append(f"PDF reader ok: {document.pageCount()} page(s)")
                        document.close()
                    lines += [m for m in messages if m.startswith("ERROR")]
            app.processEvents()
            lines.append("RESULT: OK")
        except Exception:
            lines.append(traceback.format_exc())
            lines.append("RESULT: FAILED")
            status = 1
    report.write_text("\n".join(lines), encoding="utf-8")
    return status


def main() -> int:
    if "--buttonbox" in sys.argv[1:]:             # the button box tool, started from the app
        from dcskb.ui.box_tool import run as run_box_tool
        return run_box_tool(sys.argv[1:])
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        return selftest(Path(sys.argv[2]))
    from dcskb.ui.main_window import run
    return run()


if __name__ == "__main__":
    sys.exit(main())
