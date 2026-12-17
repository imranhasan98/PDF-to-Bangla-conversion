import io
import os
import re
import threading
import time
from urllib.parse import quote
from collections import Counter
import html
from concurrent.futures import ThreadPoolExecutor

import pymupdf
import requests
from flask import Flask, request, jsonify, send_file

app = Flask(__name__)

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(BASE, "fonts")
MAX_PAGES = 30
BN = re.compile(r'[\u0980-\u09FF]')
TIME_BUDGET = 48                      # seconds; Vercel kills the function at 60
MAX_OUT_BYTES = 4400 * 1000           # Vercel response limit is 4.5 MB
_deadline = threading.local()
WORD = re.compile(r"\b[a-z]{2,}\b")
BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


TO_BN = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
# IP addresses, links, e-mails and model codes such as 10G or RAID5 must stay as written
KEEP = r"https?://\S+|www\.\S+|\S+@\S+|\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d+)?\b|[A-Za-z]+\d[\w.]*|\d+[A-Za-z][\w.]*"
# common names, spelled properly; other words are asked from a transliteration service
NAMES = dict(w.split(":") for w in (
    "nt:এনটি ht:এইচটি jap:জেএপি electrician:ইলেকট্রিশিয়ান imran:ইমরান abdur:আবদুর rahman:রহমান "
    "abu:আবু sayed:সাঈদ nur:নূর alom:আলম enam:এনাম bdren:বিডিরেন sabbir:সাব্বির ashraful:আশরাফুল "
    "shafiq:শফিক musa:মুসা ismail:ইসমাইল").split())


def bn_digits(text):
    parts = re.split(f"({KEEP})", text)
    return "".join(p if i % 2 else p.translate(TO_BN) for i, p in enumerate(parts))


def translit_word(word):
    """A name is written in Bangla letters, never translated by meaning."""
    known = NAMES.get(word.lower())
    if known:
        return known
    try:
        r = requests.get("https://inputtools.google.com/request",
                         params={"text": word, "itc": "bn-t-i0-und", "num": 1}, headers=UA, timeout=6)
        got = r.json()[1][0][1][0]
        if BN.search(got):
            NAMES[word.lower()] = got
            return got
    except Exception:
        pass
    return word          # better the original spelling than a wrong one


def transliterate(text):
    return bn_digits(re.sub(r"[A-Za-z]+", lambda m: translit_word(m.group()), text))


class CheckFailed(RuntimeError):
    """The checker found a problem, so no PDF is handed out."""


def numbers(text):
    text = text.translate(BN_DIGITS)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    # ordinals and "5 million" style amounts are legitimately rewritten in Bangla
    text = re.sub(r"\d+(?:\.\d+)?\s*(?:st|nd|rd|th|k|thousand|million|billion|lakh|crore)\b", " ", text, flags=re.I)
    return Counter(re.findall(r"\d+", text))


def good_translation(src, out):
    """False if the sentence is still English or a number went missing."""
    if not out or not out.strip():
        return False
    plain = re.sub(r"\S+@\S+|https?://\S+|www\.\S+", " ", src)
    if len(WORD.findall(plain)) >= 2 and not BN.search(out):
        return False
    return not (numbers(src) - numbers(out))


def split_text(t, limit):
    """Cut long text at sentence/word borders so no translator silently truncates it."""
    parts = []
    while len(t) > limit:
        cut = max(t.rfind(". ", 0, limit) + 1, 0) or t.rfind(" ", 0, limit)
        cut = cut if cut > 0 else limit
        parts.append(t[:cut].strip())
        t = t[cut:].strip()
    return parts + [t]


UA = {"User-Agent": "Mozilla/5.0"}
_ms = {"tok": None, "exp": 0}
_best = [0]


def eng_microsoft(texts):
    """Microsoft Edge translator (free, batch)."""
    if time.time() > _ms["exp"]:
        r = requests.get("https://edge.microsoft.com/translate/auth", headers=UA, timeout=10)
        r.raise_for_status()
        _ms.update(tok=r.text.strip(), exp=time.time() + 480)
    out, i = {}, 0
    while i < len(texts):
        batch, size = [], 0
        while i < len(texts) and len(batch) < 50 and (not batch or size + len(texts[i]) < 8000):
            batch.append(texts[i]); size += len(texts[i]); i += 1
        r = requests.post(
            "https://api-edge.cognitive.microsofttranslator.com/translate",
            params={"to": "bn", "api-version": "3.0"},
            headers={"Authorization": "Bearer " + _ms["tok"], "Content-Type": "application/json", **UA},
            json=[{"Text": t} for t in batch], timeout=25)
        r.raise_for_status()
        for t, item in zip(batch, r.json()):
            out[t] = item["translations"][0]["text"]
    return out


def _each(fn, texts, limit):
    out, err = {}, []
    end = getattr(_deadline, "at", None)

    def w(t):
        try:
            got = []
            for part in split_text(t, limit):
                if end and time.time() > end:
                    return
                got.append(fn(part))
            if all(got):
                out[t] = " ".join(got)
        except Exception as e:
            err.append(e)

    with ThreadPoolExecutor(max_workers=6) as ex:
        list(ex.map(w, texts))
    if not out and err:
        raise err[0]
    return out


def g_gtx(t):
    r = requests.get("https://translate.googleapis.com/translate_a/single",
                     params={"client": "gtx", "sl": "auto", "tl": "bn", "dt": "t", "q": t},
                     headers=UA, timeout=15)
    r.raise_for_status()
    return "".join(seg[0] for seg in r.json()[0] if seg and seg[0])


def g_deep(t):
    from deep_translator import GoogleTranslator
    return GoogleTranslator(source="auto", target="bn").translate(t)


def lingva(t):
    last = None
    for host in ("lingva.ml", "lingva.thedaviddelta.com"):
        try:
            r = requests.get(f"https://{host}/api/v1/auto/bn/{quote(t, safe='')}", headers=UA, timeout=8)
            r.raise_for_status()
            return r.json()["translation"]
        except Exception as e:
            last = e
    raise last


def mymemory(t):
    r = requests.get("https://api.mymemory.translated.net/get",
                     params={"q": t, "langpair": "en|bn"}, headers=UA, timeout=15)
    r.raise_for_status()
    d = r.json()
    if d.get("responseStatus") != 200:
        raise RuntimeError(str(d.get("responseDetails")))
    return d["responseData"]["translatedText"]


ENGINES = [
    ("Microsoft", eng_microsoft),
    ("Google", lambda x: _each(g_gtx, x, 3500)),
    ("Google-2", lambda x: _each(g_deep, x, 4000)),
    ("Lingva", lambda x: _each(lingva, x, 800)),
    ("MyMemory", lambda x: _each(mymemory, x, 450)),
]


def translate_texts(texts, engines=None):
    """Try each free translator in turn; whatever one cannot translate goes to the next."""
    unique = [t for t in dict.fromkeys(texts) if not BN.search(t)]
    result, used, errors = {}, [], {}
    eng = engines or ENGINES
    order = eng if engines else ENGINES[_best[0]:] + ENGINES[:_best[0]]
    remaining = unique
    end = getattr(_deadline, "at", None)
    for name, fn in list(order) * 2:          # second round = automatic repair
        if not remaining or (end and time.time() > end):
            break
        try:
            got = fn(remaining)
        except Exception as e:
            errors[name] = str(e)[:120]
            continue
        got = {k: v for k, v in got.items() if k in remaining and good_translation(k, v)}
        if got:
            result.update(got)
            if name not in used:
                used.append(name)
            if not engines:
                _best[0] = [n for n, _ in ENGINES].index(name)
        remaining = [t for t in remaining if t not in result]
    if remaining:
        why = "; ".join(f"{k}: {v}" for k, v in errors.items()) or "onubad thik hoy nai"
        raise CheckFailed(f"Kono free translator kaj korche na ba vul dicche ({len(remaining)} ta line, "
                          f"jemon '{remaining[0][:60]}'). {why}")
    return result, used


LATIN = re.compile(r"([^\u0980-\u09FF\s]+(?:\s+[^\u0980-\u09FF\s]+)*)")


def mix_html(text, bold):
    fam = "nsb" if bold else "ns"
    out = []
    for part in LATIN.split(text):
        if not part:
            continue
        esc = html.escape(part)
        out.append(f'<span style="font-family:{fam}">{esc}</span>' if LATIN.fullmatch(part) else esc)
    return "".join(out)


NAME_HEADER = re.compile(r"^(technician|name|assigned( to)?|responsible( person)?)$", re.I)


def table_blocks(page, name_cols):
    """One paragraph per table cell, so whole sentences reach the translator.
    Columns that hold people's names are left exactly as they are."""
    pieces, areas = [], []
    spans = [sp for b in page.get_text("dict")["blocks"] if b.get("type") == 0
             for ln in b["lines"] if ln.get("dir", (1, 0))[0] > 0.99
             for sp in ln["spans"] if sp["text"].strip()]
    for table in page.find_tables().tables:
        areas.append(pymupdf.Rect(table.bbox))
        cells = [pymupdf.Rect(c) for c in table.cells if c]
        for c in cells:                      # remember name columns (also for later pages)
            head = page.get_textbox(c).strip()
            if NAME_HEADER.match(head):
                name_cols.append((c.x0, c.x1))
        for cell in cells:
            mine = [sp for sp in spans if pymupdf.Point((sp["bbox"][0] + sp["bbox"][2]) / 2,
                                                      (sp["bbox"][1] + sp["bbox"][3]) / 2) in cell]
            is_header = NAME_HEADER.match(page.get_textbox(cell).strip())
            if not mine:
                continue
            is_name = not is_header and any(abs(cell.x0 - a) < 3 and abs(cell.x1 - b) < 3 for a, b in name_cols)
            lines = []
            for sp in sorted(mine, key=lambda x: (round(x["origin"][1]), x["bbox"][0])):
                if lines and abs(sp["origin"][1] - lines[-1][-1]["origin"][1]) < sp["size"] * 0.5:
                    lines[-1].append(sp)
                else:
                    lines.append([sp])
            para = None
            for ln in lines:
                text = "".join(x["text"] for x in ln).strip()
                rect = pymupdf.Rect(ln[0]["bbox"])
                for x in ln[1:]:
                    rect |= pymupdf.Rect(x["bbox"])
                new = para is None or not is_name and (re.match(r"^([•▪●\-–]|\d+[.)])\s", text) or (
                    para["last"].endswith((".", ":")) and para["end"] < cell.x0 + cell.width * 0.6))
                if new:
                    first = ln[0]
                    bold = sum(len(x["text"]) for x in ln if x["flags"] & 16 or "bold" in x["font"].lower())
                    para = {"text": text, "rect": rect, "rects": [rect], "size": first["size"],
                            "color": first["color"], "bold": bold * 2 > len(text), "rotate": 0,
                            "align": "left", "cell": cell, "name": is_name}
                    pieces.append(para)
                else:
                    para["text"] += ("\n" if is_name else " ") + text   # names keep their lines
                    para["rect"] |= rect
                    para["rects"].append(rect)
                para["last"], para["end"] = text, rect.x1
    for i, pc in enumerate(pieces):          # each paragraph may use its cell down to the next one
        cell, r = pc["cell"], pc["rect"]
        below = [o["rect"].y0 for o in pieces[i + 1:] if o["cell"] == cell]
        first = not any(o["cell"] == cell for o in pieces[:i])   # the first one may start at the cell top
        up, down = pc["size"] * 0.55, pc["size"] * 0.1   # Bangla line boxes are taller than the glyphs
        pc["box"] = pymupdf.Rect(r.x0, cell.y0 - up if first else r.y0 - 1, cell.x1 - 1,
                                 below[0] if below else cell.y1 + down)
    return pieces, areas


def get_blocks(page, name_cols=None):
    """Text pieces of a page. Table cells / columns on the same line are kept apart;
    only consecutive single-column lines are merged into one paragraph."""
    cells, tables = table_blocks(page, [] if name_cols is None else name_cols)
    pieces = []
    for blk in page.get_text("dict")["blocks"]:
        if blk.get("type") != 0:
            continue
        prev_single = None
        for ln in blk["lines"]:
            dx, dy = ln.get("dir", (1, 0))
            rotate = {(1, 0): 0, (0, -1): 90, (-1, 0): 180, (0, 1): 270}.get((round(dx, 2), round(dy, 2)))
            if rotate is None:      # slanted text (usually a watermark) is left as it is
                continue
            runs = []
            for sp in ln["spans"]:
                if not sp["text"].strip():
                    continue
                r = pymupdf.Rect(sp["bbox"])
                if any((r.tl + r.br) / 2 in t for t in tables):
                    continue
                bold = bool(sp["flags"] & 16) or "bold" in sp["font"].lower() or "black" in sp["font"].lower()
                n = len(sp["text"].strip())
                last = runs[-1] if runs else None
                label = last and last["bold_n"] == last["n"] and not bold and last["text"].rstrip().endswith(":")
                if last and not rotate and not label and r.x0 - last["rect"].x1 <= sp["size"] * 1.5:
                    last["text"] += sp["text"]
                    last["rect"] |= r
                elif last and rotate:
                    last["text"] += sp["text"]
                    last["rect"] |= r
                else:
                    runs.append({"text": sp["text"], "rect": r, "size": sp["size"], "color": sp["color"],
                                 "rotate": rotate, "n": 0, "bold_n": 0})
                runs[-1]["n"] += n
                runs[-1]["bold_n"] += n if bold else 0
            for run in runs:
                run["text"] = run["text"].strip()
                run["bold"] = run["bold_n"] * 2 > run["n"]
            if len(runs) == 1 and prev_single is not None and not rotate and not prev_single["rotate"]:
                run, pr = runs[0], prev_single
                if abs(run["rect"].x0 - pr["rect"].x0) < 3 and -pr["size"] * 0.5 <= run["rect"].y0 - pr["rect"].y1 < pr["size"] * 0.8:
                    pr["text"] += " " + run["text"]
                    pr.setdefault("rects", [pymupdf.Rect(pr["rect"])]).append(run["rect"])
                    pr["rect"] |= run["rect"]
                    continue
            prev_single = runs[0] if len(runs) == 1 else None
            pieces.extend(runs)
    out = []
    for pc in pieces:
        if pc["text"] and re.search(r"[^\W_]", pc["text"]):      # skip symbols only
            pc["size"] = max(pc["size"], 6)
            out.append(pc)
    cells = [c for c in cells if re.search(r"[^\W_]", c["text"])]
    W, H = page.rect.width, page.rect.height
    for pc in out:
        r = pc["rect"]
        if pc["rotate"]:
            pc["box"], pc["align"] = pymupdf.Rect(r), "left"
            continue
        limit = H - 20
        for o in out:  # nearest text below that overlaps horizontally
            if o is not pc and o["rect"].y0 >= r.y1 - 1 and min(r.x1, o["rect"].x1) - max(r.x0, o["rect"].x0) > 0.3 * r.width:
                limit = min(limit, o["rect"].y0 - 1)
        grow = max(r.height, pc["size"] * 1.5)
        up = pc["size"] * 0.35  # Bangla glyphs sit lower than Latin ones
        pc["box"] = pymupdf.Rect(r.x0, r.y0 - up, r.x1 + 1, max(r.y1 + 2, min(r.y1 + grow, limit)))
        centered = abs((r.x0 + r.x1) / 2 - W / 2) < 4 and r.width < 0.7 * W and r.height < pc["size"] * 1.8
        pc["align"] = "center" if centered else "left"
    return out + cells


def verify(out, n_pages, pages, mapping, links, images):
    """Checker: every page must pass, otherwise nothing is handed out."""
    d = pymupdf.open(stream=out, filetype="pdf")
    if d.page_count != n_pages:
        raise CheckFailed(f"Output check failed: page count {d.page_count} != {n_pages}")
    for i, (pg, blocks) in enumerate(zip(d, pages)):
        need_bangla = any(BN.search(mapping.get(b["text"], "")) for b in blocks)
        if need_bangla and not BN.search(pg.get_text()):
            raise CheckFailed(f"Output check failed: page {i + 1} has no Bangla text")
        if len(pg.get_links()) < links[i]:
            raise CheckFailed(f"Output check failed: page {i + 1} lost a link")
        if len(pg.get_image_info()) < images[i]:
            raise CheckFailed(f"Output check failed: page {i + 1} lost an image")
    if len(out) > MAX_OUT_BYTES:
        raise CheckFailed("Output check failed: ei tukro 4 MB er beshi boro")


def audit(source, out):
    """Second checker. It does not trust translate_pdf or verify(): it only compares
    the original PDF with the finished one, so it can catch what they missed."""
    a = pymupdf.open(stream=source, filetype="pdf")
    b = pymupdf.open(stream=out, filetype="pdf")
    if a.page_count != b.page_count:
        raise CheckFailed("Second check: page sonkhya mile nai")
    for i, (old, new) in enumerate(zip(a, b), 1):
        if old.rect != new.rect:
            raise CheckFailed(f"Second check: page {i} er size bodle geche")
        flat = " ".join(new.get_text().split())
        for blk in old.get_text("dict")["blocks"]:
            for ln in blk.get("lines", []):
                text = " ".join("".join(sp["text"] for sp in ln["spans"]).split())
                if (ln["dir"][0] > 0.99 or abs(ln["dir"][1]) > 0.99) and \
                        len(WORD.findall(re.sub(r"\S+@\S+|https?://\S+|www\.\S+", " ", text))) >= 4 and text in flat:
                    raise CheckFailed(f"Second check: page {i} e Ingreji theke geche: '{text[:60]}'")
        lost = numbers(old.get_text()) - numbers(new.get_text())
        if lost:
            raise CheckFailed(f"Second check: page {i} theke sonkhya hariye geche: {', '.join(list(lost)[:5])}")


def checker_selftest():
    """Checks the checkers: hand them broken results, both must refuse."""
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "keep the 25 spare disks in the rack")
    src = d.tobytes()
    blank = pymupdf.open()
    blank.new_page()
    page = [[{"text": "x"}]]
    for name, check in (("page", lambda: verify(blank.tobytes(), 1, page, {"x": "বাংলা"}, [0], [0])),
                        ("english", lambda: audit(src, src)),
                        ("number", lambda: audit(src, blank.tobytes()))):
        try:
            check()
        except CheckFailed:
            continue
        raise RuntimeError(f"checker '{name}' vul dhorte pare nai")


def translate_pdf(pdf_bytes, engines=None):
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    if doc.page_count > MAX_PAGES:
        raise ValueError(f"PDF-e {doc.page_count} page ache. Ekbare maximum {MAX_PAGES} page dewa jabe.")

    name_cols = []
    pages = [get_blocks(p, name_cols) for p in doc]
    links = [len(p.get_links()) for p in doc]
    images = [len(p.get_image_info()) for p in doc]
    every = [b for blocks in pages for b in blocks]
    words = [b["text"] for b in every if not b.get("name") and re.search(r"[^\W\d_]", b["text"])]
    mapping, used = translate_texts(words, engines)
    for b in every:
        src = b["text"]
        if b.get("name"):
            mapping[src] = transliterate(src)
        else:
            out_text = bn_digits(mapping.get(src, src))
            if re.search(r"redundan", src, re.I):         # IT term the translators get wrong
                out_text = out_text.replace("অপ্রয়োজনীয়", "রিডানড্যান্ট")
            mapping[src] = out_text
    archive = pymupdf.Archive(FONT_DIR)

    for page, blocks in zip(doc, pages):
        if not blocks:
            continue
        old_links = page.get_links()
        for b in blocks:
            for r in b.get("rects", [b["rect"]]):
                # only the middle band of each line, so neighbouring lines are not touched
                cut = r.height * 0.25 if not b["rotate"] else 0.8
                page.add_redact_annot(pymupdf.Rect(r.x0 + 0.5, r.y0 + cut, r.x1 - 0.5, r.y1 - cut), fill=False)
        # remove old text only, keep images and drawings
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        for b in blocks:
            r, g, bl = ((b["color"] >> 16) & 255, (b["color"] >> 8) & 255, b["color"] & 255)
            css = (
                "@font-face{font-family:bn;src:url(NotoSansBengali-Regular.ttf);}"
                "@font-face{font-family:bnb;src:url(NotoSansBengali-Bold.ttf);}"
                "@font-face{font-family:ns;src:url(NotoSans-Regular.ttf);}"
                "@font-face{font-family:nsb;src:url(NotoSans-Bold.ttf);}"
                f"*{{font-family:{'bnb' if b['bold'] else 'bn'};font-size:{b['size']:.1f}pt;"
                f"color:rgb({r},{g},{bl});line-height:{1.0 if 'cell' in b else 1.2};margin:0;padding:0;text-align:{b['align']};}}"
            )
            spare, _ = page.insert_htmlbox(
                b["box"],
                f"<p>{mix_html(mapping.get(b['text'], b['text']), b['bold']).replace(chr(10), '<br>')}</p>",
                css=css, archive=archive, scale_low=0, rotate=b["rotate"],
            )
            if spare < 0:
                raise CheckFailed(f"Output check failed: lekha bosano jay nai: '{b['text'][:60]}'")
        kept = [pymupdf.Rect(x["from"]) for x in page.get_links()]
        for link in old_links:          # redaction removes links: put them back
            if pymupdf.Rect(link["from"]) not in kept:
                page.insert_link({k: v for k, v in link.items() if k not in ("xref", "id")})

    try:
        doc.subset_fonts()  # keep every chunk small (needs fonttools)
    except Exception:
        pass
    n_pages = doc.page_count
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    verify(out, n_pages, pages, mapping, links, images)   # never hand back a broken PDF
    audit(pdf_bytes, out)                                 # second, independent check
    return out, used


FONT_FILES = ["NotoSansBengali-Regular.ttf", "NotoSansBengali-Bold.ttf", "NotoSans-Regular.ttf", "NotoSans-Bold.ttf"]


def _probe(item):
    name, fn = item
    t = time.time()
    try:
        got = fn(["Hello, how are you?"])
        txt = next(iter(got.values()), "")
        return {"name": name, "ok": bool(BN.search(txt)), "ms": int((time.time() - t) * 1000)}
    except Exception as e:
        return {"name": name, "ok": False, "ms": int((time.time() - t) * 1000), "error": str(e)[:100]}


@app.route("/api/health")
def health():
    rep = {"version": "10.0"}
    missing = [f for f in FONT_FILES if not os.path.exists(os.path.join(FONT_DIR, f))]
    rep["fonts"] = {"ok": not missing, "missing": missing}
    try:  # offline self-test: render a Bangla page and verify it
        d = pymupdf.open()
        d.new_page().insert_textbox(pymupdf.Rect(50, 50, 400, 100), "Health check", fontsize=14)
        translate_pdf(d.tobytes(), engines=[("self", lambda x: {t: "বাংলা পরীক্ষা" for t in x})])
        rep["render"] = {"ok": True}
    except Exception as e:
        rep["render"] = {"ok": False, "error": str(e)[:150]}
    try:
        checker_selftest()
        rep["checker"] = {"ok": True}
    except Exception as e:
        rep["checker"] = {"ok": False, "error": str(e)[:150]}
    with ThreadPoolExecutor(max_workers=len(ENGINES)) as ex:  # live test of every free translator
        rep["engines"] = list(ex.map(_probe, ENGINES))
    rep["ok"] = rep["fonts"]["ok"] and rep["render"]["ok"] and rep["checker"]["ok"] and any(e["ok"] for e in rep["engines"])
    return jsonify(rep), (200 if rep["ok"] else 503)


@app.route("/api/convert", methods=["POST"])
@app.route("/convert", methods=["POST"])
def convert():
    f = request.files.get("pdf")
    if not f or not f.filename:
        return jsonify({"error": "Kono PDF file dewa hoy nai."}), 400
    _deadline.at = time.time() + TIME_BUDGET
    try:
        out, used = translate_pdf(f.read())
    except CheckFailed as e:
        return jsonify({"error": str(e)}), 422
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Convert korte somossa hoyeche: {e}"}), 500
    finally:
        _deadline.at = None
    resp = send_file(io.BytesIO(out), mimetype="application/pdf",
                     as_attachment=True, download_name="bangla.pdf")
    resp.headers["Cache-Control"] = "no-store"      # nothing is kept anywhere
    resp.headers["X-Engine"] = "+".join(used) or "none"
    return resp
