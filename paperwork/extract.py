import os
import shutil
import subprocess


def extract_text(src_pdf: str, dst_txt: str, provider: str = "stub") -> str:
    os.makedirs(os.path.dirname(dst_txt), exist_ok=True)
    if provider == "pdftotext" and shutil.which("pdftotext"):
        try:
            subprocess.run(["pdftotext", "-layout", src_pdf, dst_txt], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            return dst_txt
        except subprocess.CalledProcessError:
            pass
    # Fallback stub
    with open(dst_txt, "w", encoding="utf-8") as f:
        f.write("[placeholder text extracted from %s]\n" % os.path.basename(src_pdf))
    return dst_txt


