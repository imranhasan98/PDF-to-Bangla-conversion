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


def table_pdf():
    d = pymupdf.open()
    p = d.new_page()
    for y in (50, 70, 130):          # borders as thin filled bars, the way Word writes them
        p.draw_rect(pymupdf.Rect(50, y, 500.5, y + 0.5), fill=(0, 0, 0), width=0)
    for x in (50, 300, 500):
        p.draw_rect(pymupdf.Rect(x, 50, x + 0.5, 130.5), fill=(0, 0, 0), width=0)
    p.insert_text((55, 65), "Work Details")
    p.insert_text((305, 65), "Technician")
    p.insert_text((55, 85), "Prepare a recovery plan for the")
    p.insert_text((55, 99), "storage server and test it.")
    p.insert_text((305, 85), "NT Enam")
    return d.tobytes()


def test_table_cell_is_one_sentence_names_and_lines_stay(monkeypatch):
    # fix the cell positions, so the test checks our handling and not table detection
    class Table:
        bbox = (50, 50, 500, 130)
        cells = [(50, 50, 300, 70), (300, 50, 500, 70), (50, 70, 300, 130), (300, 70, 500, 130)]

    class Found:
        tables = [Table]

    monkeypatch.setattr(pymupdf.Page, "find_tables", lambda self, **kw: Found)
    d = pymupdf.open(stream=table_pdf(), filetype="pdf")
    texts = [b["text"] for b in app_mod.get_blocks(d[0])]
    assert "Prepare a recovery plan for the storage server and test it." in texts
    assert "NT Enam" in texts
    out, _ = app_mod.translate_pdf(table_pdf(), engines=[("Fake", fake)])
    pg = pymupdf.open(stream=out, filetype="pdf")[0]
    assert "Enam" not in pg.get_text() and len(pg.get_drawings()) == 6
    pix = pg.get_pixmap()
    assert all(min(pix.pixel(x, 69)[0], pix.pixel(x, 70)[0]) < 200 for x in range(52, 498))   # border not painted over


def test_second_checker_catches_leftover_english_and_lost_number():
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "keep the 25 spare disks in the rack")
    blank = pymupdf.open()
    blank.new_page()
    with pytest.raises(app_mod.CheckFailed, match="Ingreji"):
        app_mod.audit(d.tobytes(), d.tobytes())
    with pytest.raises(app_mod.CheckFailed, match="25"):
        app_mod.audit(d.tobytes(), blank.tobytes())


def test_checker_selftest_notices_a_broken_checker(monkeypatch):
    app_mod.checker_selftest()
    monkeypatch.setattr(app_mod, "audit", lambda *a: None)
    with pytest.raises(RuntimeError):
        app_mod.checker_selftest()


def test_digits_become_bangla_but_codes_and_addresses_stay():
    assert app_mod.bn_digits("09/12/26, 30-year, 5") == "০৯/১২/২৬, ৩০-year, ৫"
    for keep in ("192.168.1.10", "10G", "RAID5", "https://a.com/2026"):
        assert app_mod.bn_digits(keep) == keep


def test_names_are_written_in_bangla_letters():
    assert app_mod.transliterate("NT Abdur Rahman") == "এনটি আবদুর রহমান"


def test_number_only_text_is_converted_without_a_translator():
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "14/12/2026")
    out, used = app_mod.translate_pdf(d.tobytes(), engines=[("Bad", boom)])
    assert used == [] and "2026" not in pymupdf.open(stream=out)[0].get_text()
