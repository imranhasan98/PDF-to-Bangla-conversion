"""Run after deploy: convert a real PDF on the live site and check the result."""
import re
import sys
import time

import pymupdf
import requests

url = sys.argv[1].rstrip("/")
d = pymupdf.open()
p = d.new_page()
p.insert_text((50, 80), "The backup plan must be tested every month.", fontsize=12)
p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 66, 300, 86), "uri": "https://example.com"})

error = "?"
for attempt in range(3):
    try:
        health = requests.get(url + "/api/health", timeout=90).json()
        assert health.get("ok"), f"health failed: {health}"
        r = requests.post(url + "/api/convert", files={"pdf": ("t.pdf", d.tobytes(), "application/pdf")}, timeout=90)
        assert r.status_code == 200, f"convert failed: {r.status_code} {r.text[:300]}"
        out = pymupdf.open(stream=r.content, filetype="pdf")
        assert re.search(r"[\u0980-\u09FF]", out[0].get_text()), "no Bangla in output"
        assert out[0].get_links(), "link lost"
        print("Live check passed")
        sys.exit(0)
    except Exception as e:
        error = e
        print(f"Attempt {attempt + 1}: {e}")
        time.sleep(30)
sys.exit(f"Live check FAILED: {error}")
