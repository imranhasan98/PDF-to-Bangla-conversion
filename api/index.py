import io
import os
import re
import html
from concurrent.futures import ThreadPoolExecutor

import pymupdf
from flask import Flask, request, jsonify, send_file

app = Flask(__name__)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(BASE, "fonts")
MAX_PAGES = 30


def translate_one(text):
    """Google Translate (free) -> Bangla. If it fails, keep the original text."""
    from deep_translator import GoogleTranslator
    try:
        return GoogleTranslator(source="auto", target="bn").translate(text[:4500]) or text
    except Exception:
        return text


def translate_many(texts):
    unique = list(dict.fromkeys(texts))
    with ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(translate_one_fn, unique))
    return dict(zip(unique, results))


translate_one_fn = translate_one  # replaceable (used for testing)


def get_blocks(page):
    """Text blocks of a page with position, font size and colour."""
    blocks = []
    for b in page.get_text("dict")["blocks"]:
        if b.get("type") != 0:
            continue
        lines, sizes, color = [], [], 0
        for ln in b["lines"]:
            t = "".join(s["text"] for s in ln["spans"]).strip()
            if t:
                lines.append(t)
            for s in ln["spans"]:
                if s["text"].strip():
                    sizes.append(s["size"])
                    color = s["color"]
        text = " ".join(lines).strip()
        if not text or not re.search(r"[^\W\d_]", text):  # skip numbers/symbols only
            continue
        blocks.append({
            "rect": pymupdf.Rect(b["bbox"]),
            "text": text,
            "size": max(sum(sizes) / len(sizes), 6) if sizes else 10,
            "color": color,
        })
    return blocks


def translate_pdf(pdf_bytes):
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    if doc.page_count > MAX_PAGES:
        raise ValueError(f"PDF-e {doc.page_count} page ache. Ekbare maximum {MAX_PAGES} page dewa jabe.")

    pages = [get_blocks(p) for p in doc]
    mapping = translate_many([b["text"] for blocks in pages for b in blocks])
    archive = pymupdf.Archive(FONT_DIR)

    for page, blocks in zip(doc, pages):
        if not blocks:
            continue
        pix = page.get_pixmap(dpi=72, alpha=False)
        for b in blocks:
            # copy the background colour next to the text so coloured boxes stay intact
            x = min(max(int(b["rect"].x0) - 1, 0), pix.width - 1)
            y = min(max(int(b["rect"].y0) - 1, 0), pix.height - 1)
            b["bg"] = tuple(c / 255 for c in pix.pixel(x, y)[:3])
            page.add_redact_annot(b["rect"], fill=b["bg"])
        # remove old text only, keep images and drawings
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)
        for b in blocks:
            r, g, bl = ((b["color"] >> 16) & 255, (b["color"] >> 8) & 255, b["color"] & 255)
            css = (
                "@font-face{font-family:bn;src:url(NotoSansBengali-Regular.ttf);}"
                f"*{{font-family:bn;font-size:{b['size']:.1f}pt;color:rgb({r},{g},{bl});line-height:1.25;margin:0;}}"
            )
            page.insert_htmlbox(
                b["rect"] + (0, 0, 0, b["size"] * 0.6),
                f"<p>{html.escape(mapping.get(b['text'], b['text']))}</p>",
                css=css, archive=archive, scale_low=0,
            )

    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


@app.route("/api/health")
def health():
    return jsonify({"ok": True})


@app.route("/api/convert", methods=["POST"])
@app.route("/convert", methods=["POST"])
def convert():
    f = request.files.get("pdf")
    if not f or not f.filename:
        return jsonify({"error": "Kono PDF file dewa hoy nai."}), 400
    try:
        out = translate_pdf(f.read())
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Convert korte somossa hoyeche: {e}"}), 500
    return send_file(io.BytesIO(out), mimetype="application/pdf",
                     as_attachment=True, download_name="bangla.pdf")
