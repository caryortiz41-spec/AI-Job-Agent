from pathlib import Path
from pypdf import PdfReader

BASE_DIR = Path(__file__).resolve().parent.parent
RESUME_FILE = BASE_DIR / "resumes" / "Cary_Ortiz_General_IT_Resume_2026.pdf"
OUTPUT_FILE = BASE_DIR / "data" / "master_resume.txt"

def read_resume():
    if not RESUME_FILE.is_file():
        print(f"Resume not found: {RESUME_FILE}")
        return

    reader = PdfReader(str(RESUME_FILE))

    text = "\n".join(
        page.extract_text() or ""
        for page in reader.pages
    )

    if not text.strip():
        print("No readable text found in the PDF.")
        return

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(text, encoding="utf-8")

    print("Master resume imported successfully!")
    print(f"Pages: {len(reader.pages)}")
    print(f"Characters extracted: {len(text)}")
    print(f"Saved to: {OUTPUT_FILE}")

if __name__ == "__main__":
    read_resume()
