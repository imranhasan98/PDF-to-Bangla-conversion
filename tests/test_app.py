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


def test_wrapped_list_item_is_one_paragraph_and_label_is_kept():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 80), "B.  Generating the request")
    p.insert_text((50, 120), "1.")
    p.insert_text((100, 120), "Start the menu and then click on the")
    p.insert_text((100, 134), "manager icon in the list.")
    texts = [b["text"] for b in app_mod.get_blocks(d[0])]
    assert "Start the menu and then click on the manager icon in the list." in texts
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", fake)])
    assert "B." in pymupdf.open(stream=out)[0].get_text()


def test_old_underline_is_removed_but_long_rule_stays():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_text((50, 100), "Installing the certificate", fontsize=12)
    p.draw_rect(pymupdf.Rect(50, 102, 168, 102.8), fill=(0, 0, 0), width=0)
    p.draw_rect(pymupdf.Rect(50, 200, 500, 200.8), fill=(0, 0, 0), width=0)
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", fake)])
    ys = [round(x["rect"].y0) for x in pymupdf.open(stream=out)[0].get_drawings()]
    assert 200 in ys and 102 not in ys


def test_meaning_score_separates_same_and_different_meaning():
    a = "The backup server must be tested every month"
    assert app_mod.similarity(a, "Every month the backup servers must be tested") > 0.6
    assert app_mod.similarity(a, "Printer paper is available in the stationery room") < 0.1
    assert app_mod.similarity("Pay 500 taka", "Pay 900 taka") < 0.9


def test_agent_replaces_a_wrong_translation_with_a_better_one():
    src = "The backup server must be tested every single month without fail"
    bad, good = "ভুল অনুবাদ এক", "ঠিক অনুবাদ দুই"
    english = {bad: "The printer was bought for the office last week please", good: "Backup servers must be tested every month without fail"}
    final, weak, n = app_mod.meaning_agent({src: bad}, lambda xs: {x: english.get(x, x) for x in xs},
                                           lambda xs: {x: [good] for x in xs})
    assert final[src] == good and weak == [] and n == 1


def test_agent_refuses_when_nothing_matches():
    src = "The backup server must be tested every single month without fail"
    with pytest.raises(app_mod.CheckFailed, match="Meaning"):
        app_mod.meaning_agent({src: "অন্য কিছু"}, lambda xs: {x: "Completely unrelated text about cooking rice" if x != src else x for x in xs},
                              lambda xs: {x: [] for x in xs})


def test_numbers_in_other_scripts_are_compared():
    assert app_mod.numbers("٢٥ disks") == app_mod.numbers("25 disks")


def test_non_english_source_is_translated_and_checked():
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "Les sauvegardes doivent etre testees chaque mois")
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", fake)])
    assert app_mod.BN.search(pymupdf.open(stream=out)[0].get_text())
    with pytest.raises(app_mod.CheckFailed):
        app_mod.translate_pdf(d.tobytes(), engines=[("Same", lambda xs: {t: t for t in xs})])


def test_design_agent_catches_lost_picture_and_overlapping_text():
    pic = pymupdf.open()
    pic.new_page().draw_rect(pymupdf.Rect(100, 300, 400, 600), fill=(1, 0, 0), width=0)
    blank = pymupdf.open()
    blank.new_page()
    with pytest.raises(app_mod.CheckFailed, match="Design"):
        app_mod.design_agent(pic.tobytes(), blank.tobytes(), [[]])
    over = pymupdf.open()
    pg = over.new_page()
    for n in range(8):                      # eight rows, each written twice on the same spot
        y = 60 + n * 40
        pg.insert_textbox(pymupdf.Rect(50, y, 300, y + 20), f"first layer of row number {n}", fontsize=11)
        pg.insert_textbox(pymupdf.Rect(52, y + 6, 300, y + 26), f"second layer on top {n}", fontsize=11)
    with pytest.raises(app_mod.CheckFailed, match="Design"):
        app_mod.design_agent(blank.tobytes(), over.tobytes(), [[]])


def test_design_agent_accepts_a_normal_conversion():
    out, _ = app_mod.translate_pdf(table_pdf(), engines=[("Fake", fake)])
    app_mod.design_agent(table_pdf(), out, [[]])


def picture_pdf():
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox(pymupdf.Rect(50, 40, 545, 80), "Backup plan", fontsize=14)
    img = pymupdf.open()
    ip = img.new_page(width=300, height=120)
    ip.draw_rect(ip.rect, color=None, fill=(0.9, 0.95, 1))
    ip.insert_text((20, 60), "Server", fontsize=22)
    pix = ip.get_pixmap(dpi=100)
    p.insert_image(pymupdf.Rect(100, 150, 400, 270), pixmap=pix)
    return d.tobytes()


def test_images_route_lists_pictures():
    c = app_mod.app.test_client()
    r = c.post("/api/images", data={"pdf": (io.BytesIO(picture_pdf()), "a.pdf")})
    j = r.get_json()
    assert r.status_code == 200 and len(j) == 1 and len(j[0]["rects"]) == 1


def test_text_in_picture_is_covered_and_replaced():
    ocr = [[{"text": "Server", "bbox": [120, 195, 190, 215]}]]
    out, _ = app_mod.translate_pdf(picture_pdf(), engines=[("Fake", fake)], ocr=ocr)
    d = pymupdf.open(stream=out, filetype="pdf")
    t = d[0].get_text()
    assert app_mod.BN.search(t) and "Server" not in t
    assert len(d[0].get_image_info()) == 1          # the picture itself stays


def test_two_stage_routes_work_and_agree(monkeypatch):
    monkeypatch.setattr(app_mod, "ENGINES", [("Fake", fake)])
    c = app_mod.app.test_client()
    pdf = sample_pdf(1)
    r1 = c.post("/api/translate", data={"pdf": (io.BytesIO(pdf), "a.pdf")})
    j = r1.get_json()
    assert r1.status_code == 200 and j["texts"] and r1.headers["Cache-Control"] == "no-store"
    import json
    r2 = c.post("/api/render", data={"pdf": (io.BytesIO(pdf), "a.pdf"), "texts": json.dumps(j["texts"])})
    assert r2.status_code == 200
    assert app_mod.BN.search(pymupdf.open(stream=r2.data, filetype="pdf")[0].get_text())


def test_render_refuses_missing_texts():
    c = app_mod.app.test_client()
    r = c.post("/api/render", data={"pdf": (io.BytesIO(sample_pdf(1)), "a.pdf")})
    assert r.status_code == 400


def test_type3_bold_is_found_by_ink_density():
    # no real Type3 sample is available here: the helper must at least run and return a set
    d = pymupdf.open(stream=sample_pdf(1), filetype="pdf")
    assert isinstance(app_mod.type3_bold_fonts(d[0]), set)


def test_name_column_of_settings_is_translated_but_people_are_not():
    def table(first):
        d = pymupdf.open()
        page = d.new_page()
        for y, (a, b) in enumerate([("Name", "Value"), (first, "ten")]):
            for x, t in ((50, a), (250, b)):
                page.draw_rect(pymupdf.Rect(x, 100 + y * 30, x + 200, 130 + y * 30))
                page.insert_text((x + 5, 120 + y * 30), t, fontsize=12)
        return app_mod.get_blocks(page)

    assert not any(b["name"] for b in table("Current owner"))
    assert any(b["name"] for b in table("Abu Sayed"))


def test_bullet_boxes_are_not_counted_as_overlapping_text():
    d = pymupdf.open()
    page = d.new_page()
    for i in range(10):
        page.insert_text((50, 100 + i * 6), "\u2022  ", fontsize=16)
    src = d.tobytes()
    app_mod.design_agent(src, src, [[]])


def test_numbers_only_joins_thousands_commas():
    assert app_mod.numbers("1,000 disks") == app_mod.numbers("1000 disks")
    assert app_mod.numbers("10.10.10.100:3260,1") == app_mod.numbers("10.10.10.100:3260 1")
    assert app_mod.numbers("10.10.10.100,3260") == app_mod.numbers("10.10.10.100 3260")


def test_technical_cli_lines_stay_verbatim_but_prose_translates():
    tech = [
        "# vi /etc/iscsi/initiatorname.iscsi",
        "node.session.timeo.replacement_timeout = 30",
        "mpathb (32033001378901d00) dm-3 Qsan,p600-d316",
        "no_path_retry 5",
        "lrwxrwxrwx 1 root root 7 jul 28 18:34 qsan -> ../dm-3",
        "LAN0 => MAC 00:13:78:xx:xx:xx Addr:192.168.x.x Mask:255.255.0.0",
        "group_by_serial",
    ]
    for line in tech:
        assert app_mod.is_technical(line), line
    prose = [
        "These settings will go into the configuration file - /etc/exports on TrioNAS LX HA.",
        "Edit /etc/multipath.conf, and insert the WWN of local disk into the blacklist.",
        "reset_network: Reset all of network ports to factory default setting.",
        "Keep the 25 spare disks in the rack.",
    ]
    for line in prose:
        assert not app_mod.is_technical(line), line
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((50, 80), "# vi /etc/iscsi/iscsid.conf", fontsize=11)
    pg.insert_text((50, 120), "Restart the service after saving.", fontsize=11)
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", fake)])
    txt = pymupdf.open(stream=out)[0].get_text()
    assert "# vi /etc/iscsi/iscsid.conf" in txt and app_mod.BN.search(txt)


def test_engine_404_and_503_cooldown(monkeypatch):
    class Resp:
        def __init__(self, code):
            self.status_code = code

    class Err(Exception):
        def __init__(self, code):
            self.response = Resp(code)

    monkeypatch.setattr(app_mod, "DEAD", {})
    assert app_mod.is_exhausted(Err(404))
    app_mod._mark_dead("Dead404", Err(404))
    app_mod._mark_dead("Down503", Err(503))
    assert "Dead404" in app_mod.dead_names() and "Down503" in app_mod.dead_names()
    assert app_mod.DEAD["Dead404"] > app_mod.DEAD["Down503"]


def test_split_span_by_cells_splits_merged_columns():
    cells = [pymupdf.Rect(100, 100, 200, 120), pymupdf.Rect(200, 100, 300, 120)]
    sp = {"text": "Version Owner ", "bbox": (155, 104, 245, 116), "size": 10}
    words = [(155, 104, 195, 116, "Version"), (205, 104, 245, 116, "Owner")]
    parts = app_mod._split_span_by_cells(sp, cells, words)
    assert [p["text"] for p in parts] == ["Version", "Owner"]


def test_model_lines_are_not_merged():
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((300, 100), "TrioNAS LX U400HA", fontsize=12)
    pg.insert_text((300, 116), "TrioNAS LX U600HA", fontsize=12)
    texts = [b["text"] for b in app_mod.get_blocks(pg)]
    assert "TrioNAS LX U400HA" in texts and "TrioNAS LX U600HA" in texts


def test_dari_after_latin_uses_bangla_font():
    out = app_mod.mix_html("যোগ করুন TIP।", False)
    assert '<span style="font-family:ns">TIP</span>।' in out


def test_audit_skips_labeled_technical_line():
    d = pymupdf.open()
    d.new_page().insert_text((50, 100), "A. |-+- policy='round-robin 0' prio=1 status=undef")
    src = d.tobytes()
    app_mod.audit(src, src)


def test_hardware_spec_strings_stay_verbatim():
    for s in ("SATA 6Gb/s.", "SATA 3Gb/s.", "SATA 1.5Gb/s.", "SAS 6Gb/s."):
        assert app_mod.is_technical(s), s
    assert not app_mod.is_technical("Use a SATA 6Gb/s drive for better speed.")


def test_expanded_engines_include_independent_backends():
    names = [n for n, _ in app_mod.ENGINES]
    assert len(names) >= 10
    for expected in ("Google", "DuckDuckGo", "Yandex", "Mozhi-Google", "MyMemory", "Google-4", "Google-5", "Google-6", "Google-7"):
        assert expected in names, expected


def test_brand_models_and_toc_dots_do_not_fail():
    assert app_mod.only_model_names("TrioNAS LX HA")
    assert app_mod.only_model_names("vSphere ESXi 4/4.1/5.x/6.0")
    assert not app_mod.only_model_names("Storage Pool")
    assert not app_mod.only_model_names("Technical Support")
    line = "TECHNICAL SUPPORT " + "." * 80 + " 3"
    seen = []
    out, _ = app_mod.translate_texts([line], engines=[("Fake", lambda xs: (seen.extend(xs), {t: "প্রযুক্তিগত সহায়তা" for t in xs})[1])])
    assert seen == ["TECHNICAL SUPPORT"]
    assert out[line].startswith("প্রযুক্তিগত সহায়তা") and out[line].endswith(" 3")


def test_failed_engine_is_never_retried_and_next_uses_new_api(monkeypatch):
    calls = []

    def bad_engine(texts):
        calls.append("Bad")
        raise RuntimeError("timeout")

    def partial_engine(texts):
        calls.append("Partial")
        return {t: t for t in texts}

    def good_engine(texts):
        calls.append("Good")
        return fake(texts)

    monkeypatch.setattr(app_mod, "DEAD", {})
    monkeypatch.setattr(app_mod, "ENGINES", [("Bad", bad_engine), ("Partial", partial_engine), ("Good", good_engine)])
    import json
    c = app_mod.app.test_client()
    pdf = sample_pdf(1)

    r1 = c.post("/api/translate", data={"pdf": (io.BytesIO(pdf), "a.pdf")})
    j1 = r1.get_json()
    assert r1.status_code == 200
    assert calls == ["Bad", "Partial", "Good"]
    assert j1["dead"] == ["Bad"]
    assert set(j1["failed"]) == {"Bad", "Partial"}
    assert j1["used"] == ["Good"]

    calls.clear()
    r2 = c.post("/api/translate", data={
        "pdf": (io.BytesIO(pdf), "a.pdf"),
        "skip": json.dumps(["Bad", "Partial"]),
    })
    assert r2.status_code == 200
    assert calls == ["Good"]

    calls.clear()
    r3 = c.post("/api/translate", data={
        "pdf": (io.BytesIO(pdf), "a.pdf"),
        "skip": json.dumps(["Bad", "Partial", "Good"]),
    })
    j3 = r3.get_json()
    assert r3.status_code == 422 and j3["allSkipped"] is True and calls == []


def test_meaning_alternatives_skip_already_used_engine(monkeypatch):
    seen = []
    monkeypatch.setattr(app_mod, "_deadline", type("D", (), {"used": ["UsedEng"], "skip": set(), "client_dead": set()})())
    monkeypatch.setattr(app_mod, "DEAD", {})
    monkeypatch.setattr(app_mod, "ENGINES", [
        ("UsedEng", lambda xs, to="bn": (seen.append("UsedEng"), {t: "পুরোনো বাংলা" for t in xs})[1]),
        ("NewEng", lambda xs, to="bn": (seen.append("NewEng"), {t: "নতুন বাংলা" for t in xs})[1]),
    ])
    alts = app_mod.alternatives_from_engines(["hello world test sentence"])
    assert seen == ["NewEng"]
    assert alts["hello world test sentence"] == ["নতুন বাংলা"]


def test_right_aligned_and_short_metadata_lines_keep_format():
    d = pymupdf.open()
    pg = d.new_page(width=595, height=842)
    pg.insert_text((56, 300), "Main Heading", fontsize=14, fontname="hebo")
    w_m = pymupdf.get_text_length("Models :", fontname="hebo", fontsize=14)
    w_t = pymupdf.get_text_length("TrioNAS LX U400HA", fontname="hebo", fontsize=14)
    pg.insert_text((542 - w_m, 375), "Models :", fontsize=14, fontname="hebo")
    pg.insert_text((542 - w_t, 392), "TrioNAS LX U400HA", fontsize=14, fontname="hebo")
    pg.insert_text((56, 700), "Version 1.1.0", fontsize=14, fontname="hebo")
    pg.insert_text((56, 717), "August 2015", fontsize=14, fontname="hebo")
    blocks = {b["text"]: b for b in app_mod.get_blocks(pg)}
    assert "Version 1.1.0" in blocks and "August 2015" in blocks
    assert blocks["Models :"]["align"] == "right"
    assert blocks["TrioNAS LX U400HA"]["align"] == "right"
    assert blocks["Models :"]["box"].height >= 14 * 2.0
    assert blocks["TrioNAS LX U400HA"]["box"].height >= 14 * 2.0


def test_centered_title_stays_inside_drawn_frame():
    d = pymupdf.open()
    pg = d.new_page(width=595, height=842)
    pg.draw_rect(pymupdf.Rect(150, 200, 445, 400), color=(0, 0, 0), width=1)
    w = pymupdf.get_text_length("User Guide", fontname="hebo", fontsize=16)
    pg.insert_text((297.5 - w / 2, 290), "User Guide", fontsize=16, fontname="hebo")
    b = [x for x in app_mod.get_blocks(pg) if x["text"] == "User Guide"][0]
    assert b["align"] == "center"
    assert b["box"].x0 >= 155 and b["box"].x1 <= 440


def test_small_header_stays_above_horizontal_rule():
    d = pymupdf.open()
    pg = d.new_page(width=595, height=842)
    pg.insert_text((56, 52), "e-Cert (Server) User Guide - Microsoft IIS 7.0", fontsize=9)
    pg.draw_line((56, 56), (540, 56), color=(0, 0, 0), width=1)
    b = [x for x in app_mod.get_blocks(pg) if "User Guide" in x["text"]][0]
    assert b["box"].y1 <= 55.5


def test_toc_dot_leader_aligns_page_numbers_on_right():
    d = pymupdf.open()
    pg = d.new_page(width=595, height=400)
    pg.insert_text((56, 80), "A.  Guidelines for Applicant " + "." * 65 + " 3", fontsize=11)
    pg.insert_text((56, 102), "B.  Generating CSR " + "." * 80 + " 14", fontsize=11)
    out, _ = app_mod.translate_pdf(d.tobytes(), engines=[("Fake", lambda xs: {t: "শর্ট শিরোনাম" for t in xs})])
    od = pymupdf.open(stream=out, filetype="pdf")
    num_words = [w for w in od[0].get_text("words") if w[4] in ("৩", "১৪")]
    assert len(num_words) == 2
    assert abs(num_words[0][2] - num_words[1][2]) < 3


def test_partial_translations_are_returned_and_reused_on_retry(monkeypatch):
    import json
    d = pymupdf.open()
    p = d.new_page()
    p.insert_textbox(pymupdf.Rect(50, 50, 545, 90), "First heading line", fontsize=16)
    p.insert_textbox(pymupdf.Rect(50, 120, 545, 160), "Second body sentence here.", fontsize=12)
    pdf = d.tobytes()

    seen = []

    def first_eng(texts):
        return {texts[0]: "প্রথম শিরোনাম"}

    def second_eng(texts):
        seen.extend(texts)
        return {t: "দ্বিতীয় বাক্য এখানে।" for t in texts}

    monkeypatch.setattr(app_mod, "DEAD", {})
    monkeypatch.setattr(app_mod, "ENGINES", [("First", first_eng)])
    c = app_mod.app.test_client()
    r1 = c.post("/api/translate", data={"pdf": (io.BytesIO(pdf), "a.pdf")})
    j1 = r1.get_json()
    assert r1.status_code == 422
    assert j1["partial"] == {"First heading line": "প্রথম শিরোনাম"}

    monkeypatch.setattr(app_mod, "ENGINES", [("Second", second_eng)])
    r2 = c.post("/api/translate", data={
        "pdf": (io.BytesIO(pdf), "a.pdf"),
        "partial": json.dumps(j1["partial"]),
    })
    j2 = r2.get_json()
    assert r2.status_code == 200
    assert seen == ["Second body sentence here."]
    assert j2["texts"]["First heading line"] == "প্রথম শিরোনাম"
    assert j2["texts"]["Second body sentence here."] == "দ্বিতীয় বাক্য এখানে।"


def test_fresh_retry_clears_temporary_and_rate_limit_but_keeps_hard_dead(monkeypatch):
    class Resp:
        def __init__(self, code):
            self.status_code = code

    class Err(Exception):
        def __init__(self, code):
            self.response = Resp(code)

    monkeypatch.setattr(app_mod, "DEAD", {})
    app_mod._mark_dead("Hard404", Err(404))
    app_mod._mark_dead("Rate429", Err(429))
    app_mod._mark_dead("Temp503", Err(503))

    assert {"Hard404", "Rate429", "Temp503"} <= app_mod.dead_names()
    assert app_mod.DEAD["Hard404"] > app_mod.DEAD["Rate429"] > app_mod.DEAD["Temp503"]

    ttls = app_mod.dead_ttls()
    assert ttls["Hard404"] > app_mod.RATE_FOR
    assert ttls["Temp503"] <= app_mod.DOWN_FOR

    monkeypatch.setattr(app_mod, "ENGINES", [("Temp503", fake)])
    c = app_mod.app.test_client()
    pdf = sample_pdf(1)
    r = c.post("/api/translate", data={"pdf": (io.BytesIO(pdf), "a.pdf"), "fresh": "1"})
    assert r.status_code == 200
    assert "Hard404" in app_mod.dead_names()
    assert "Rate429" not in app_mod.dead_names()
    assert "Temp503" not in app_mod.dead_names()


def test_safe_box_recovers_from_inverted_or_collapsed_rects():
    page_rect = pymupdf.Rect(0, 0, 595, 842)
    fallback = pymupdf.Rect(50, 100, 150, 120)
    fixed = app_mod._safe_box(pymupdf.Rect(100, 100, 90, 95), fallback, page_rect)
    assert fixed.width > 2 and fixed.height > 2
    assert fixed in page_rect
    # valid box stays untouched (e.g. header clamped above a horizontal line)
    valid = pymupdf.Rect(56, 35, 300, 54)
    assert app_mod._safe_box(valid, fallback, page_rect) == valid


def test_unchanged_model_heading_stays_verbatim_and_aligned_with_tagline():
    d = pymupdf.open()
    pg = d.new_page(width=600, height=300)
    pg.draw_rect(pymupdf.Rect(0, 120, 600, 260), fill=(0.88, 0.0, 0.08), width=0)
    pg.insert_text((30, 210), "VC520", fontsize=44, color=(1, 1, 1), fontname="helv")
    pg.insert_text((30, 230), "Enterprise Grade Conference System for Mid-to-Large Rooms", fontsize=11, color=(1, 1, 1), fontname="helv")
    orig_vc = [ln["bbox"] for b in pg.get_text("dict")["blocks"] if b["type"] == 0
               for ln in b["lines"] if "VC520" in "".join(s["text"] for s in ln["spans"])][0]
    out, _ = app_mod.translate_pdf(
        d.tobytes(),
        engines=[("Fake", lambda xs: {t: "মাঝারি থেকে বড় রুমের জন্য এন্টারপ্রাইজ গ্রেড কনফারেন্স সিস্টেম" for t in xs})],
    )
    od = pymupdf.open(stream=out, filetype="pdf")
    lines = [ln for b in od[0].get_text("dict")["blocks"] if b["type"] == 0 for ln in b["lines"]]
    vc_ln = [ln for ln in lines if "VC520" in "".join(s["text"] for s in ln["spans"])][0]
    bn_ln = [ln for ln in lines if any(app_mod.BN.search(s["text"]) for s in ln["spans"])][0]
    # unchanged model title keeps exact original position, font and color
    assert abs(vc_ln["bbox"][1] - orig_vc[1]) < 0.5
    assert abs(vc_ln["bbox"][3] - orig_vc[3]) < 0.5
    assert vc_ln["spans"][0]["color"] == 0xFFFFFF
    assert bn_ln["spans"][0]["color"] == 0xFFFFFF
    # Bangla tagline stays close to its original vertical baseline (no big drop)
    assert abs(bn_ln["bbox"][3] - 233.3) < 3.0


def test_recover_fg_color_restores_white_text_on_dark_banner():
    d = pymupdf.open()
    pg = d.new_page(width=400, height=150)
    pg.draw_rect(pymupdf.Rect(0, 20, 400, 120), fill=(0.88, 0.0, 0.08), width=0)
    pg.insert_text((20, 75), "Enterprise Grade System", fontsize=14, color=(1, 1, 1))
    pix = pg.get_pixmap(dpi=72, alpha=False)
    assert app_mod._recover_fg_color(pix, pymupdf.Rect(18, 58, 220, 82), 0x000000) == 0xFFFFFF

    d2 = pymupdf.open()
    p2 = d2.new_page(width=300, height=100)
    p2.insert_text((20, 50), "Normal black text", fontsize=12, color=(0, 0, 0))
    pix2 = p2.get_pixmap(dpi=72, alpha=False)
    assert app_mod._recover_fg_color(pix2, pymupdf.Rect(18, 38, 150, 55), 0x000000) == 0x000000


def test_spec_acronym_lists_and_bare_domains_stay_verbatim():
    keep = [
        "YUV, YUY2, MJPEG",
        "• YUV, YUY2, MJPEG",
        "AAC-LC",
        "• AAC-LC",
        "AC 100V ~ 240V, 50/60 Hz",
        "• AC 100V ~ 240V, 50/60 Hz",
        "WDR, HDR",
        "RTSP, RTMP",
        "averusa.com",
    ]
    for s in keep:
        assert app_mod.is_technical(s), s
    translate = [
        "TECHNICAL SUPPORT",
        "START NOW",
        "Zoom: 36X* total zoom (12X optical zoom)",
        "Network protocol: RTSP, RTMP",
        "keep the 25 spare disks in the rack",
        "©Copyright 2024, AVer Information Inc. All rights reserved.",
        "14/12/2026",
    ]
    for s in translate:
        assert not app_mod.is_technical(s), s


def test_collateral_redaction_preserves_callout_digits(monkeypatch):
    # Simulate a table cell whose redaction rect overlaps an orphan callout digit span
    # that was not included in any translated block's text.
    d = pymupdf.open()
    pg = d.new_page(width=400, height=200)
    for y in (50, 100):
        pg.draw_rect(pymupdf.Rect(50, y, 300, y + 0.5), fill=(0, 0, 0), width=0)
    for x in (50, 300):
        pg.draw_rect(pymupdf.Rect(x, 50, x + 0.5, 100.5), fill=(0, 0, 0), width=0)
    pg.insert_text((55, 78), "3", fontsize=9)
    pg.insert_text((80, 78), "Micro HDMI port", fontsize=9)
    pdf = d.tobytes()

    orig_get_blocks = app_mod.get_blocks

    def fake_get_blocks(page, name_cols=None):
        blks = [b for b in orig_get_blocks(page, name_cols) if "Micro HDMI" in b["text"]]
        # Force the translated block's rect to overlap the orphan "3" callout
        for b in blks:
            wide = pymupdf.Rect(50, b["rect"].y0, b["rect"].x1, b["rect"].y1)
            b["rect"] = wide
            b["rects"] = [wide]
        return blks

    monkeypatch.setattr(app_mod, "get_blocks", fake_get_blocks)
    out, _ = app_mod.translate_pdf(pdf, engines=[("Fake", lambda xs: {t: "মাইক্রো HDMI পোর্ট" for t in xs})])
    od = pymupdf.open(stream=out, filetype="pdf")
    assert "3" in app_mod.numbers(od[0].get_text())


def test_collateral_redaction_preserves_multi_callout_without_english_dup(monkeypatch):
    # Blue circle "3" overlaps a translated "Chargeable USB 3.0 port" span;
    # "3" must survive and "Chargeable USB 3.0" must NOT be restored in English.
    d = pymupdf.open()
    pg = d.new_page(width=450, height=260)
    for i, label in enumerate(("DC jack", "Chargeable USB 3.0 port", "Micro HDMI port", "Wired LAN port", "Memory card slot"), 1):
        y = 50 + i * 32
        pg.draw_rect(pymupdf.Rect(40, y - 14, 380, y + 14), color=(0, 0, 0), width=0.5)
        pg.insert_text((48, y + 3), str(i), fontsize=9)
        pg.insert_text((72, y + 3), label, fontsize=9)
    pdf = d.tobytes()

    orig_get_blocks = app_mod.get_blocks

    def fake_get_blocks(page, name_cols=None):
        blks = [b for b in orig_get_blocks(page, name_cols) if len(b["text"]) > 2]
        for b in blks:
            wide = pymupdf.Rect(42, b["rect"].y0, b["rect"].x1, b["rect"].y1)
            b["rect"] = wide
            b["rects"] = [wide]
        return blks

    def fake_tr(xs):
        return {
            t: ("চার্জযোগ্য USB ৩.০ পোর্ট" if "3.0" in t else "বাংলা লেবেল")
            for t in xs
        }

    monkeypatch.setattr(app_mod, "get_blocks", fake_get_blocks)
    out, _ = app_mod.translate_pdf(pdf, engines=[("Fake", fake_tr)])
    od = pymupdf.open(stream=out, filetype="pdf")
    txt = od[0].get_text()
    assert "Chargeable" not in txt
    nums = app_mod.numbers(txt)
    assert nums["1"] >= 1 and nums["2"] >= 1 and nums["3"] >= 2 and nums["4"] >= 1 and nums["5"] >= 1


def test_get_blocks_does_not_merge_different_rows_or_sizes(monkeypatch):
    # Mimic PyMuPDF emitting "Left view", diagram digits "1 2 3 4 5", and
    # "About the chargeable USB port" inside a single line entry.
    d = pymupdf.open()
    pg = d.new_page(width=792, height=612)
    fake_dict = {
        "blocks": [{
            "type": 0,
            "lines": [{
                "dir": (1.0, 0.0),
                "spans": [
                    {"text": "Left view", "bbox": (40, 75, 110, 92), "size": 14, "color": 0x804030, "flags": 16, "font": "Helvetica-Bold"},
                    {"text": "1", "bbox": (120, 195, 126, 205), "size": 9, "color": 0xFFFFFF, "flags": 16, "font": "Helvetica-Bold"},
                    {"text": "2", "bbox": (140, 195, 146, 205), "size": 9, "color": 0xFFFFFF, "flags": 16, "font": "Helvetica-Bold"},
                    {"text": "About the chargeable USB port", "bbox": (40, 260, 220, 274), "size": 11, "color": 0x000000, "flags": 16, "font": "Helvetica-Bold"},
                ],
            }],
        }]
    }
    orig_get_text = pymupdf.Page.get_text

    def patched_get_text(self, option="text", *a, **kw):
        if option == "dict":
            return fake_dict
        return orig_get_text(self, option, *a, **kw)

    monkeypatch.setattr(pymupdf.Page, "get_text", patched_get_text)
    monkeypatch.setattr(pymupdf.Page, "find_tables", lambda self, **kw: type("F", (), {"tables": []})())
    texts = [b["text"] for b in app_mod.get_blocks(pg)]
    assert "Left view" in texts
    assert "About the chargeable USB port" in texts
    assert not any("Left view" in t and "About" in t for t in texts)


def test_table_blocks_avoid_inline_icons_and_keep_vertical_center(monkeypatch):
    d = pymupdf.open()
    pg = d.new_page(width=500, height=250)
    # Cell 1: centered text with icon to the right
    pg.draw_rect(pymupdf.Rect(50, 50, 220, 110), color=(0, 0, 0), width=0.5)
    pg.insert_text((70, 83), "DC jack", fontsize=10, fontname="hebo")
    pg.draw_rect(pymupdf.Rect(140, 72, 165, 86), fill=(0.2, 0.2, 0.2), width=0)  # right-side icon
    # Cell 2: text with logo drawing directly below it
    pg.draw_rect(pymupdf.Rect(50, 110, 220, 165), color=(0, 0, 0), width=0.5)
    pg.insert_text((70, 128), "Micro HDMI port", fontsize=10, fontname="hebo")
    pg.draw_rect(pymupdf.Rect(70, 140, 130, 152), fill=(0.1, 0.1, 0.1), width=0)  # HDMI logo below

    class Table:
        bbox = (50, 50, 220, 165)
        cells = [(50, 50, 220, 110), (50, 110, 220, 165)]

    monkeypatch.setattr(pymupdf.Page, "find_tables", lambda self, **kw: type("F", (), {"tables": [Table]})())
    blks = {b["text"]: b for b in app_mod.get_blocks(pg)}
    assert blks["DC jack"]["box"].x1 <= 139
    assert blks["DC jack"]["box"].y0 > 60  # stayed centered instead of jumping to cell top (50)
    assert blks["Micro HDMI port"]["box"].y1 <= 139.5


def test_fake_table_cell_does_not_merge_heading_digits_and_section(monkeypatch):
    # Reproduce PyMuPDF find_tables() returning one giant fake cell around
    # "Left view" (brown, 14pt), diagram digits "1 2 3 4 5" (white, 9pt),
    # and "About the chargeable USB port" (black, 11pt).
    d = pymupdf.open()
    pg = d.new_page(width=792, height=612)
    pg.insert_text((40, 88), "Left view", fontsize=14, color=(0.5, 0.25, 0.2), fontname="hebo")
    img = pymupdf.open()
    ip = img.new_page(width=200, height=80)
    ip.draw_rect(ip.rect, fill=(0.9, 0.9, 0.9))
    pg.insert_image(pymupdf.Rect(60, 110, 260, 190), pixmap=ip.get_pixmap())
    for k in range(1, 6):
        pg.insert_text((80 + k * 25, 198), str(k), fontsize=9, color=(1, 1, 1), fontname="hebo")
    pg.insert_text((40, 270), "About the chargeable USB port", fontsize=11, color=(0, 0, 0), fontname="hebo")

    class FakeTable:
        bbox = (20, 60, 320, 300)
        cells = [(20, 60, 320, 300)]

    monkeypatch.setattr(pymupdf.Page, "find_tables", lambda self, **kw: type("F", (), {"tables": [FakeTable]})())
    blks = {b["text"]: b for b in app_mod.get_blocks(pg)}
    assert "Left view" in blks
    assert "About the chargeable USB port" in blks
    assert not any("Left view" in t and "About" in t for t in blks)
    # Brown heading keeps its color and stops above the laptop diagram (y=110)
    assert blks["Left view"]["color"] != 0x000000
    assert blks["Left view"]["box"].y1 <= 110
    # Lower heading stays below the diagram
    assert blks["About the chargeable USB port"]["box"].y0 >= 250

