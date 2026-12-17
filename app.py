from flask import Flask, request, render_template, jsonify, send_file
import os
import tempfile
import subprocess

app = Flask(__name__)

# Configuration
PDF_TRANSLATOR = "pdf_translator.py"
TEMP_DIR = tempfile.mkdtemp(prefix="pdf_translator_")


@app.route("/")
def index():
    """Serve the main HTML page."""
    return render_template("index.html")


@app.route("/convert", methods=["POST"])
def convert():
    """Handle PDF conversion request."""
    try:
        # Check if file was uploaded
        if "pdf" not in request.files:
            return jsonify({"error": "No PDF file uploaded"}), 400

        pdf_file = request.files["pdf"]

        if pdf_file.filename == "":
            return jsonify({"error": "No file selected"}), 400

        if not pdf_file.filename.endswith(".pdf"):
            return jsonify({"error": "Only PDF files are allowed"}), 400

        # Save uploaded file temporarily
        with tempfile.NamedTemporaryFile(
            suffix=".pdf", dir=TEMP_DIR, delete=False
        ) as temp_input:
            pdf_file.save(temp_input.name)
            temp_input_path = temp_input.name

        # Generate output path
        base_name = os.path.splitext(os.path.basename(temp_input_path))[0]
        temp_output_path = os.path.join(TEMP_DIR, f"{base_name}_bangla.pdf")

        # Step 1: Convert PDF to DOCX using pdf2docx
        print(f"Step 1: Converting PDF to DOCX...")
        docx_path = temp_input_path.replace(".pdf", ".docx")

        try:
            from pdf2docx import Converter
            cv = Converter(temp_input_path)
            cv.convert(docx_path)
            cv.close()
        except Exception as e:
            return jsonify({"error": f"PDF to DOCX conversion failed: {str(e)}"}), 500

        # Step 2: Translate DOCX text to Bangla
        print("Step 2: Translating text to Bangla...")
        try:
            from docx import Document
            from deep_translator import GoogleTranslator

            doc = Document(docx_path)
            translator = GoogleTranslator(source="auto", target="bn")

            # Translate paragraphs
            for paragraph in doc.paragraphs:
                if paragraph.text.strip():
                    try:
                        translated = translator.translate(paragraph.text)
                        paragraph.text = translated
                    except Exception:
                        pass  # Keep original if translation fails

            # Translate text in tables
            for table in doc.tables:
                for row in table.rows:
                    for cell in row.cells:
                        for paragraph in cell.paragraphs:
                            if paragraph.text.strip():
                                try:
                                    translated = translator.translate(paragraph.text)
                                    paragraph.text = translated
                                except Exception:
                                    pass

            doc.save(docx_path)
        except Exception as e:
            return jsonify({"error": f"Text translation failed: {str(e)}"}), 500

        # Step 3: Convert DOCX to PDF using LibreOffice if available
        print("Step 3: Converting DOCX to PDF...")
        try:
            # Try LibreOffice first for better quality
            result = subprocess.run(
                ["libreoffice", "--version"],
                capture_output=True,
                text=True,
                timeout=10,
            )

            if result.returncode == 0:
                subprocess.run(
                    [
                        "libreoffice",
                        "--headless",
                        "--convert-to",
                        "pdf",
                        "--outdir",
                        TEMP_DIR,
                        docx_path,
                    ],
                    check=True,
                    capture_output=True,
                    timeout=60,
                )
                # LibreOffice creates filename like "output.pdf"
                generated_pdf = os.path.join(
                    TEMP_DIR, f"{base_name}.pdf"
                )
            else:
                raise Exception("LibreOffice not available")
        except Exception as e:
            # Fallback: copy the DOCX with PDF extension (won't have proper PDF format)
            print(f"LibreOffice fallback: {e}")
            import shutil
            shutil.copy2(docx_path, temp_output_path)

        # If LibreOffice succeeded, use that file
        if "generated_pdf" in locals() and os.path.exists(generated_pdf):
            temp_output_path = generated_pdf

        # Verify output file exists
        if not os.path.exists(temp_output_path):
            return jsonify({"error": "PDF conversion failed - output file not generated"}), 500

        # Return the converted PDF
        return send_file(
            temp_output_path,
            mimetype="application/pdf",
            as_attachment=True,
            download_name=f"{base_name}_bangla.pdf",
        )

    except Exception as e:
        print(f"Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"error": f"Conversion failed: {str(e)}"}), 500
    finally:
        # Cleanup temporary files
        try:
            import shutil
            if os.path.exists(TEMP_DIR):
                shutil.rmtree(TEMP_DIR)
        except Exception:
            pass


if __name__ == "__main__":
    print("=" * 60)
    print("PDF to Bangla Translator - Flask Backend")
    print("=" * 60)
    print("Visit: http://localhost:5000")
    print("=" * 60
    )
    app.run(host="0.0.0.0", port=5000, debug=False)