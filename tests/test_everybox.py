"""Run: python tests/test_everybox.py"""
import json, subprocess, sys, tempfile
from pathlib import Path

from PIL import Image, ImageDraw

SCRIPT = Path(__file__).parents[1] / "skills/everybox/scripts/everybox.py"


def run(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, encoding="utf-8")


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    # A slightly tilted form: two answer boxes, a tick box, and a name written in ten letter cells.
    form = Image.new("RGB", (1500, 2000), "white")
    d = ImageDraw.Draw(form)
    d.rectangle((200, 300, 1200, 380), outline="black", width=3)
    d.rectangle((200, 500, 1200, 580), outline="black", width=3)
    d.rectangle((200, 700, 240, 740), outline="black", width=3)
    for i in range(10):
        d.rectangle((200 + i * 50, 900, 250 + i * 50, 960), outline="black", width=3)
    form.rotate(1.5, fillcolor="white").save(tmp / "form.jpg")

    work = tmp / "work"
    r = run("prepare", tmp / "form.jpg", "--out", work)
    assert r.returncode == 0, r.stderr
    found = json.loads((work / "found.json").read_text())["pages"][0]["found"]
    assert len(found) == 4, f"expected 4 boxes (letter cells joined), got {found}"

    box = lambda **k: {"kind": "fill", "label": "Name", "means": "Your name", "write": "It <b>", **k}
    doc = {"title": "Test", "pages": [{"boxes": [box(found=["1-2"]), box(found=[3])]}]}
    save = lambda: (work / "boxes.json").write_text(json.dumps(doc), encoding="utf-8")

    save()
    r = run("render", work / "boxes.json")
    assert r.returncode and "found box 4" in r.stderr, "a box without explanation must block the export"
    assert not (work / "result").exists()

    doc["pages"][0]["not_boxes"] = [{"found": [4]}]
    save()
    assert run("render", work / "boxes.json").returncode, "not_boxes needs a reason"

    doc["pages"][0]["not_boxes"] = [{"found": [4], "why": "test"}]
    doc["pages"][0]["boxes"].append(box(found=[9]))
    save()
    assert run("render", work / "boxes.json").returncode, "unknown ids must be refused"

    doc["pages"][0]["boxes"][-1] = box(rect=[300, 1200, 900, 1260], kind="sign")
    save()
    r = run("render", work / "boxes.json")
    assert r.returncode == 0, r.stderr
    page = (work / "result/form-explained.html").read_text(encoding="utf-8")
    assert page.count('<li class="box"') == 3 and "It &lt;b&gt;" in page, "3 entries, text escaped"
    assert Image.open(work / "result/form-page-1.png").size == (1500, 2000)
print("everybox: all checks passed")
