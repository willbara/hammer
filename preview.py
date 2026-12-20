"""Capture UI previews from a configured Hammer test copy."""

from PySide6.QtWidgets import QApplication

from app import PAGES, Hammer

app = QApplication([])
app.setStyle("Fusion")
win = Hammer()
win.show()
win.lib.config["thumbnails"] = False


def save(name):
    for _ in range(6):
        app.processEvents()
    win.grab().save("previews/" + name + ".png")


for page, _ in PAGES:
    win.go(page)
    save(page.lower().replace(" ", "-"))
win.go("Installed")
save("installed")
win.area.verticalScrollBar().setValue(win.area.verticalScrollBar().maximum())
save("disabled")
win.resize(950, 620)
win.go("Installed")
save("small")
