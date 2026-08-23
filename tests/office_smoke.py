"""Manual smoke test for the installed Microsoft Office conversion backend."""

import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pythoncom
import win32com.client

from pdf2pic.core import RenderOptions, convert_document


def create_word(path: Path) -> None:
    app = win32com.client.DispatchEx("Word.Application")
    document = None
    try:
        app.Visible = False
        app.DisplayAlerts = 0
        document = app.Documents.Add()
        document.Content.Text = "PDF2Pic Word smoke test"
        document.SaveAs2(str(path), 16)
    finally:
        if document is not None:
            document.Close(False)
        try:
            app.Quit()
        except Exception:
            pass


def create_powerpoint(path: Path) -> None:
    app = win32com.client.DispatchEx("PowerPoint.Application")
    presentation = None
    try:
        presentation = app.Presentations.Add(WithWindow=False)
        slide = presentation.Slides.Add(1, 12)
        text_box = slide.Shapes.AddTextbox(1, 40, 40, 500, 100)
        text_box.TextFrame.TextRange.Text = "PDF2Pic PowerPoint smoke test"
        presentation.SaveAs(str(path), 24)
    finally:
        if presentation is not None:
            presentation.Close()
        try:
            app.Quit()
        except Exception:
            pass


def main() -> None:
    pythoncom.CoInitialize()
    try:
        with tempfile.TemporaryDirectory(prefix="pdf2pic-office-test-") as directory:
            root = Path(directory)
            # Spaces before the extension previously produced an output
            # directory ending in a space on Windows.
            word = root / "word .docx"
            powerpoint = root / "slides .pptx"
            create_word(word)
            create_powerpoint(powerpoint)
            for source in (word, powerpoint):
                result = convert_document(source, root / "output", RenderOptions(dpi=72), "office")
                images = list(result.output_dir.glob("*.png"))
                if result.page_count != 1 or len(images) != 1:
                    raise RuntimeError(f"Unexpected output for {source.name}")
                print(f"OK: {source.name} -> {images[0].name}")
    finally:
        pythoncom.CoUninitialize()


if __name__ == "__main__":
    main()
