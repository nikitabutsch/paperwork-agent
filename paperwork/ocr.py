import os
import shutil
import subprocess
from typing import Optional


class OcrProvider:
    def __init__(self, name: str = "stub"):
        self.name = name

    def make_searchable_pdf(self, src_pdf: str, dst_pdf: str) -> Optional[str]:
        os.makedirs(os.path.dirname(dst_pdf), exist_ok=True)
        if self.name == "ocrmypdf" and shutil.which("ocrmypdf"):
            try:
                subprocess.run([
                    "ocrmypdf",
                    "--skip-text",
                    "--force-ocr",
                    "--output-type", "pdf",
                    src_pdf,
                    dst_pdf,
                ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return dst_pdf
            except subprocess.CalledProcessError:
                pass
        # Fallback stub: simple copy
        with open(src_pdf, "rb") as s, open(dst_pdf, "wb") as d:
            d.write(s.read())
        return dst_pdf


