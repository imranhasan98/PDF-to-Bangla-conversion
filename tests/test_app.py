import io
import re
import pymupdf
import pytest
from api import index as app_mod


def sample_pdf(pages=2):
    d = pymupdf.open()
    for i in range(pages):
        p = d.new_page()
        p.insert_textbox(pymupdf.Rect(50, 50, 545, 90), f"Annual Report {i}", fontsize=18, fontname="hebo")
        p.insert_textbox(pymupdf.Rect(50, 110, 545, 170), "Backup and recovery plan for the data centre.", fontsize=12)
    return d.tobytes()


def fake(texts):  # keeps numbers, as a real translator must
    return {t: " ".join(["এটি একটি বাংলা অনুবাদ"] + re.findall(r"\d+", t)) for t in texts}


def boom(texts):
    raise RuntimeError("blocked")


def test_fonts_exist():
    import os
    for f in app_mod.FONT_FILES:
        assert os.path.exists(os.path.join(app_mod.FONT_DIR, f)), f


def test_translate_keeps_pages_and_has_bangla():
    out, used = app_mod.translate_pdf(sample_pdf(3), engines=[("Fake", fake)])
    d = pymupdf.open(stream=out, filetype="pdf")
    assert d.page_count == 3 and used == ["Fake"]
    assert any(app_mod.BN.search(p.get_text()) for p in d)


def test_falls_back_to_next_engine():
    _, used = app_mod.translate_pdf(sample_pdf(1), engines=[("Bad", boom), ("Good", fake)])
    assert used == ["Good"]


def test_all_engines_fail_gives_clear_error():
    with pytest.raises(RuntimeError, match="free translator"):
        app_mod.translate_pdf(sample_pdf(1), engines=[("A", boom), ("B", boom)])


def test_convert_route(monkeypatch):
    monkeypatch.setattr(app_mod, "ENGINES", [("Fake", fake)])
    c = app_mod.app.test_client()
    assert c.post("/api/convert").status_code == 400
    r = c.post("/api/convert", data={"pdf": (io.BytesIO(sample_pdf(1)), "a.pdf")})
    assert r.status_code == 200 and r.data[:5] == b"%PDF-" and r.headers["X-Engine"] == "Fake"


def test_health_reports_offline_parts(monkeypatch):
    monkeypatch.setattr(app_mod, "ENGINES", [("Fake", fake)])
    rep = app_mod.app.test_client().get("/api/health").get_json()
    assert rep["fonts"]["ok"] and rep["render"]["ok"]


def test_links_and_rotation_survive():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 100), "Visit our website today", fontsize=12)
    p.insert_text((500, 500), "Vertical sidebar heading", fontsize=12, rotate=90)
    p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 88, 200, 104), "uri": "https://example.com"})
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", fake)])
    pg = pymupdf.open(stream=out, filetype="pdf")[0]
    assert len(pg.get_links()) == 1
    dirs = [tuple(round(v) for v in ln["dir"]) for b in pg.get_text("dict")["blocks"] for ln in b.get("lines", [])]
    assert (0, -1) in dirs


def test_bold_label_stays_separate():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 100), "Warning:", fontname="hebo")
    p.insert_text((100, 100), " do not power off", fontname="helv")
    assert [b["bold"] for b in app_mod.get_blocks(d[0])] == [True, False]


@pytest.mark.parametrize("bad", ["still English words", "বাংলা অনুবাদ"])
def test_bad_translation_gives_no_output(bad):
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "keep the 25 spare disks")
    with pytest.raises(app_mod.CheckFailed):
        app_mod.translate_pdf(d.tobytes(), engines=[("Bad", lambda xs: {t: bad for t in xs})])


def test_long_text_is_not_truncated():
    text = "word " * 500
    parts = app_mod.split_text(text.strip(), 450)
    assert max(map(len, parts)) <= 450 and " ".join(parts) == text.strip()
