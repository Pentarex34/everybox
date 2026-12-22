# /// script
# requires-python = ">=3.9"
# dependencies = ["pillow", "pypdf", "pypdfium2", "opencv-python-headless", "numpy"]
# ///
"""everybox: turn a blank form into the same page with every box numbered and explained.

  everybox.py prepare FORM [FORM ...] --out WORK     pages as PNG + the boxes found on them
  everybox.py crop PAGE.png X0 Y0 X1 Y1 --out Z.png  enlarged view with page-pixel rulers
  everybox.py render WORK/boxes.json                 check nothing was skipped, then draw
"""
import argparse, base64, html, io, json, sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

LONG_SIDE = 2000
KINDS = {  # colour, sign drawn in the marker (so colour is never the only cue), default label
    "fill": ("#0B7A4B", "", "Fill in"),
    "skip": ("#6B7280", "-", "Leave empty"),
    "sign": ("#C81E1E", "!", "Sign / commits you"),
    "ask": ("#B45309", "?", "Ask the office"),
}


def die(msg):
    sys.exit("everybox: " + msg)


# ---------- prepare ----------

def pdf_pages(path):
    """Yield (image, field_rects, notes) for each page. Rects are in image pixels."""
    import pypdf
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(path))
    doc.init_forms()  # without this, tick boxes drawn by the PDF form itself are invisible
    reader = pypdf.PdfReader(str(path))
    for i in range(len(doc)):
        page = doc[i]
        w, h = page.get_size()
        scale = LONG_SIDE / max(w, h)
        img = page.render(scale=scale).to_pil().convert("RGB")
        rects, notes = [], []
        for ref in reader.pages[i].get("/Annots") or []:
            a = ref.get_object()
            if a.get("/Subtype") != "/Widget":
                if a.get("/Contents"):
                    notes.append(str(a["/Contents"]).strip())
                continue
            node, ftype = a, None
            while node is not None and ftype is None:  # /FT may sit on a parent field
                ftype = node.get("/FT")
                node = node["/Parent"].get_object() if "/Parent" in node else None
            is_push_button = ftype == "/Btn" and int(a.get("/Ff", 0)) & (1 << 16)
            if is_push_button or int(a.get("/F", 0)) & 2:  # 2 = hidden
                continue
            x0, y0, x1, y1 = (float(v) for v in a["/Rect"])
            pts = [page_to_px(page, img.size, x, y) for x, y in ((x0, y0), (x1, y1))]
            xs, ys = sorted(p[0] for p in pts), sorted(p[1] for p in pts)
            if xs[1] - xs[0] >= 3 and ys[1] - ys[0] >= 3:
                rects.append([xs[0], ys[0], xs[1], ys[1]])
        yield img, rects, notes


def page_to_px(page, size, x, y):
    """PDF point to bitmap pixel; PDFium handles page rotation and crop box."""
    import ctypes
    import pypdfium2.raw as raw
    px, py = ctypes.c_int(), ctypes.c_int()
    raw.FPDF_PageToDevice(page, 0, 0, size[0], size[1], 0, x, y, px, py)
    return px.value, py.value


def photo_page(path):
    try:
        import pillow_heif  # optional: iPhone photos
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    try:
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    except Exception as e:
        die(f"cannot open {path}: {e}. For .heic photos: pip install pillow-heif, or send a JPG.")
    k = LONG_SIDE / max(img.size)
    return img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)


def find_boxes(img):
    """Printed boxes and table cells, found from their outlines. Works on tilted photos."""
    import cv2
    import numpy as np
    gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
    ink = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, tree = cv2.findContours(ink, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    found = []
    for i, c in enumerate(contours):
        if tree[0][i][3] < 0:  # keep holes only: the white inside of an outline
            continue
        x, y, w, h = cv2.boundingRect(c)
        area = cv2.contourArea(c)
        (_, (rw, rh), _) = cv2.minAreaRect(c)
        if min(rw, rh) < 14 or area > gray.size * 0.25 or area < 0.8 * rw * rh:
            continue
        # Letters such as O or D also have a hole; a small real box has four corners.
        if max(rw, rh) < 24 and len(cv2.approxPolyDP(c, 0.06 * cv2.arcLength(c, True), True)) != 4:
            continue
        if gray[y:y + h, x:x + w].mean() < 90:
            continue
        found.append([x, y, x + w, y + h])
    return found


def merge_combs(rects):
    """Join one-letter cells standing side by side (N|A|M|E) into a single answer box."""
    out = []
    for r in sorted(rects):
        h, w = r[3] - r[1], r[2] - r[0]
        for p in reversed(out):
            ph = p[3] - p[1]
            same_line = abs((r[1] + r[3]) - (p[1] + p[3])) < 0.5 * min(h, ph)
            if (same_line and w < 1.6 * h and p[4] < 1.6 * ph and 0.7 < h / ph < 1.4
                    and -4 <= r[0] - p[2] <= 0.35 * h):
                p[:4] = min(p[0], r[0]), min(p[1], r[1]), max(p[2], r[2]), max(p[3], r[3])
                break
        else:
            out.append(list(r) + [w])
    return sorted((r[:4] for r in out), key=lambda r: (round((r[1] + r[3]) / 24), r[0]))


def prepare(args):
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pages = []
    for src in map(Path, args.forms):
        if not src.is_file():
            die(f"file not found: {src}")
        items = pdf_pages(src) if src.suffix.lower() == ".pdf" else [(photo_page(src), [], [])]
        for img, fields, notes in items:
            name = f"page-{len(pages) + 1}.png"
            img.save(out / name)
            source = "pdf-fields" if fields else "outlines"
            rects = merge_combs(fields or find_boxes(img))
            pages.append({"image": name, "size": list(img.size), "source": source, "found": rects})
            if rects:
                number_found(img, rects).save(out / f"page-{len(pages)}-found.png")
            print(f"{name}  {img.width}x{img.height}  {len(rects)} boxes found ({source})")
            for note in notes:  # sticky notes: only an icon is visible on the page
                print(f"  note attached to this page: {note}")
    (out / "found.json").write_text(json.dumps({"pages": pages}), encoding="utf-8")


def number_found(img, rects):
    """The page with an id on each box found, so boxes.json can name a box instead of measuring it."""
    img = img.copy()
    d, f = ImageDraw.Draw(img), font(15)
    for i, r in enumerate(rects, 1):
        d.rectangle(r, outline="#D6006C", width=2)
        d.text((r[0] + 2, r[1] + 1), str(i), fill="white", font=f, stroke_width=3, stroke_fill="#D6006C")
    return img


# ---------- crop ----------

def crop(args):
    img = Image.open(args.page).convert("RGB")
    x0, y0 = max(0, args.x0), max(0, args.y0)
    x1, y1 = min(img.width, args.x1), min(img.height, args.y1)
    if x1 - x0 < 10 or y1 - y0 < 10:
        die("crop area is empty")
    k = min(1500 / max(x1 - x0, y1 - y0), 4)
    view = img.crop((x0, y0, x1, y1)).resize((round((x1 - x0) * k), round((y1 - y0) * k)), Image.LANCZOS)
    m = 44
    sheet = Image.new("RGB", (view.width + m, view.height + m), "white")
    sheet.paste(view, (m, m))
    d, f = ImageDraw.Draw(sheet), font(17)
    step = next(s for s in (10, 20, 50, 100, 200, 500) if s * k >= 60)
    for v in range(-(-x0 // step) * step, x1, step):
        d.line([(m + (v - x0) * k, m - 10), (m + (v - x0) * k, m)], fill="black", width=2)
        d.text((m + (v - x0) * k, m - 13), str(v), fill="black", font=f, anchor="ms")
    for v in range(-(-y0 // step) * step, y1, step):
        d.line([(m - 8, m + (v - y0) * k), (m, m + (v - y0) * k)], fill="black", width=2)
        d.text((m - 10, m + (v - y0) * k), str(v), fill="black", font=f, anchor="rm")
    sheet.save(args.out)
    print(f"{args.out}  rulers show page pixels")


# ---------- render ----------

def font(size):
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", size)
    except OSError:
        return ImageFont.load_default(size)


def center_in(inner, outer, pad=6):
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    return outer[0] - pad <= cx <= outer[2] + pad and outer[1] - pad <= cy <= outer[3] + pad


def is_rect(r, size):
    return (isinstance(r, list) and len(r) == 4 and all(isinstance(v, (int, float)) for v in r)
            and -5 <= r[0] < r[2] <= size[0] + 5 and -5 <= r[1] < r[3] <= size[1] + 5)


def resolve(entry, rects):
    """Turn "found": [3, "7-9"] into the ids it names, and into a rect if none was given."""
    ids = []
    for v in entry.get("found") or []:
        a, _, b = str(v).partition("-")
        ids += range(int(a), int(b or a) + 1)
    if any(not 1 <= i <= len(rects) for i in ids):
        raise ValueError
    hit = [rects[i - 1] for i in ids]
    if hit and "rect" not in entry:
        entry["parts"] = hit  # drawn one by one, so labels between them stay clear
        entry["rect"] = [f(r[k] for r in hit) for k, f in enumerate((min, min, max, max))]
    return set(ids)


def check(doc, found):
    """Every problem that would make the result wrong or incomplete."""
    errors = []
    if not str(doc.get("title", "")).strip():
        errors.append("'title' is empty")
    if len(doc.get("pages", [])) != len(found["pages"]):
        return errors + [f"boxes.json has {len(doc.get('pages', []))} pages, the form has {len(found['pages'])}"]
    for n, (page, ref) in enumerate(zip(doc["pages"], found["pages"]), 1):
        good, named = [], set()
        for i, b in enumerate(page.get("boxes", []), 1):
            where = f"page {n}, box {i} ({b.get('label', '?')})"
            try:
                named |= resolve(b, ref["found"])
            except ValueError:
                errors.append(f"{where}: 'found' names an id that is not on this page (1-{len(ref['found'])})")
                continue
            if not is_rect(b.get("rect"), ref["size"]):
                errors.append(f"{where}: needs 'found' ids, or a rect [x0, y0, x1, y1] inside the page {ref['size']}")
                continue
            good.append(b["rect"])
            if b.get("kind") not in KINDS:
                errors.append(f"{where}: kind must be one of {', '.join(KINDS)}")
            for key in ("label", "means", "write"):
                if not str(b.get(key, "")).strip():
                    errors.append(f"{where}: '{key}' is empty")
        for ig in page.get("not_boxes", []):
            try:
                ids = resolve(ig, ref["found"])
            except ValueError:
                ids = set()
            if not str(ig.get("why", "")).strip() or not (ids or is_rect(ig.get("rect"), ref["size"])):
                errors.append(f"page {n}: each not_boxes entry needs valid 'found' ids or a rect, and a 'why'")
            elif ids:  # only the ids it names: their union could hide a real box in between
                named |= ids
            else:
                good.append(ig["rect"])
        missed = [(i, r) for i, r in enumerate(ref["found"], 1)
                  if i not in named and not any(center_in(r, g) for g in good)]
        errors += [f"page {n}: nothing explains found box {i} at {r}" for i, r in missed[:25]]
        if len(missed) > 25:
            errors.append(f"page {n}: ... and {len(missed) - 25} more unexplained boxes")
    return errors


def place_markers(img, boxes):
    """(x, y, radius) for each marker: on blank paper inside its own box, clear of the others."""
    import cv2
    import numpy as np
    gray = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2GRAY)
    ink = cv2.adaptiveThreshold(gray, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    total = cv2.integral(ink)

    def printed(x, y, r):
        x0, y0 = max(0, int(x - r)), max(0, int(y - r))
        x1, y1 = min(img.width, int(x + r)), min(img.height, int(y + r))
        return float(total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0]) / (4 * r * r)

    placed = []
    for b in boxes:
        parts = b.get("parts") or [b["rect"]]
        ax, ay = parts[0][:2]
        full = min(20, max(12, (parts[0][3] - ay) * 0.48))
        spots = []
        for r in (full, 10):  # the small size is for boxes already full of print
            for x0, y0, x1, y1 in parts:
                w, h, cy = x1 - x0, y1 - y0, (y0 + y1) / 2
                if w >= 3.4 * r:  # room for a number and still for an answer
                    ys = [cy] if h < 4 * r else [y0 + r * 1.2, y0 + r * 2.4, cy]
                    near = [(x, y) for y in ys for x in np.arange(x0 + r * 1.1, x1 - r, r / 2)]
                else:  # a tick box: beside it, never on it
                    near = [(x0 - r * 1.1, cy), (x1 + r * 1.1, cy), ((x0 + x1) / 2, y0 - r * 1.1),
                            ((x0 + x1) / 2, y1 + r * 1.1), (x0 - r, y0 - r * 0.6), (x1 + r, y1 + r * 0.6)]
                spots += [(min(max(x, r), img.width - r), min(max(y, r), img.height - r), r) for x, y in near]

        def cost(p):
            x, y, r = p
            hidden = max((r + q[2] + 1 - ((x - q[0]) ** 2 + (y - q[1]) ** 2) ** 0.5 for q in placed), default=0)
            away = (abs(x - ax) + abs(y - ay)) / (b["rect"][2] - b["rect"][0] + 5 * full)
            return max(0, hidden) * 10 + printed(x, y, r) * 8 + away + (0.6 if r < full else 0)
        placed.append(min(spots, key=cost))
    return placed


def draw_page(img, boxes, first):
    ss = 2  # draw at double size so circles are smooth
    big = img.resize((img.width * ss, img.height * ss), Image.LANCZOS)
    veil = Image.new("RGBA", big.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(veil)
    spots = place_markers(img, boxes)
    for b in boxes:
        rgb = tuple(int(KINDS[b["kind"]][0][i:i + 2], 16) for i in (1, 3, 5))
        for part in b.get("parts") or [b["rect"]]:
            d.rounded_rectangle([v * ss for v in part], 6, fill=rgb + (46,), outline=rgb + (255,), width=2 * ss)
    for i, (b, (cx, cy, radius)) in enumerate(zip(boxes, spots)):
        colour, sign, _ = KINDS[b["kind"]]
        text = f"{first + i}{sign}"
        R = radius * ss
        d.ellipse([cx * ss - R, cy * ss - R, cx * ss + R, cy * ss + R], fill=colour, outline="white", width=2 * ss)
        d.text((cx * ss, cy * ss), text, fill="white", anchor="mm",
               font=font(int(R * {1: 1.2, 2: 1.05, 3: 0.82}.get(len(text), 0.64))))
    big = Image.alpha_composite(big.convert("RGBA"), veil).convert("RGB")
    return big.resize(img.size, Image.LANCZOS)


CSS = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;font:17px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans",sans-serif;color:#17202a;background:#eef1f4}
header{padding:28px clamp(16px,4vw,48px) 20px;background:#fff;border-bottom:1px solid #d5dbe1}
h1{margin:0 0 6px;font-size:clamp(24px,3vw,34px);line-height:1.2;text-wrap:balance}
header p{margin:0;max-width:75ch}
.key{display:flex;flex-wrap:wrap;gap:8px 20px;margin:16px 0 0;padding:0;list-style:none;font-weight:600}
.key li{display:flex;align-items:center;gap:7px}.key i{display:grid;place-items:center;width:22px;height:22px;border-radius:50%;color:#fff;font:700 14px/1 system-ui}
.gather{margin:16px 0 0;padding:14px 18px;background:#f4f7fa;border-radius:10px;max-width:80ch}
.gather h2{margin:0 0 4px;font-size:17px}.gather ul{margin:0;padding-inline-start:20px}
section{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(320px,1fr);gap:24px;padding:24px clamp(16px,4vw,48px);align-items:start}
.page{position:sticky;top:16px;direction:ltr}.page>div{position:relative}.page img{display:block;width:100%;background:#fff}
.wide{grid-template-columns:minmax(0,1fr)}.wide .page{position:static}
.hit{position:absolute;border-radius:6px}.hit:focus-visible,.hit.on{outline:4px solid #17202a;outline-offset:1px}
ol{list-style:none;margin:0;padding:0;display:grid;gap:10px}
.wide ol{grid-template-columns:repeat(auto-fill,minmax(min(330px,100%),1fr))}
li.box{display:grid;grid-template-columns:44px minmax(0,1fr);gap:12px;padding:12px 14px;background:#fff;border-radius:10px;scroll-margin:16px}
li.box.on,li.box:target{outline:3px solid #17202a}
.n{display:grid;place-items:center;width:44px;height:44px;border-radius:50%;color:#fff;font-weight:700}
.label{margin:0;font-size:15px;color:#4a5663;overflow-wrap:anywhere}.means{margin:0;font-weight:650}
.write,.note{margin:4px 0 0}.eg{display:inline-block;margin-top:6px;padding:2px 9px;background:#eef1f4;border-radius:6px;font-family:ui-monospace,Consolas,monospace;overflow-wrap:anywhere}
.note{color:#8a3b06}footer{padding:8px clamp(16px,4vw,48px) 36px;color:#4a5663;font-size:15px}
@media(max-width:900px){section{grid-template-columns:minmax(0,1fr)}.page{position:static}}
@media print{body{background:#fff;font-size:11pt}section{display:block;padding:0}.page{position:static;break-after:page}.page img{max-height:96vh;width:auto;max-width:100%}.hit{display:none}ol,.wide ol{display:block;columns:2}li.box{break-inside:avoid;margin-bottom:8px;border:1px solid #d5dbe1}*{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""
JS = """
const on=(n,s)=>document.querySelectorAll('[data-n="'+n+'"]').forEach(e=>e.classList.toggle('on',s));
document.querySelectorAll('[data-n]').forEach(e=>{const n=e.dataset.n;
for(const t of['mouseenter','focusin'])e.addEventListener(t,()=>on(n,true));
for(const t of['mouseleave','focusout'])e.addEventListener(t,()=>on(n,false))});
"""


def e(s):
    return html.escape(str(s), quote=True)


def page_html(doc, images):
    ui = doc.get("ui", {})
    used = [k for k in KINDS if any(b["kind"] == k for p in doc["pages"] for b in p["boxes"])]
    h = [f'<!doctype html><html lang="{e(doc.get("lang", "en"))}" dir="{"rtl" if doc.get("dir") == "rtl" else "ltr"}">'
         f'<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
         f'<title>{e(doc["title"])}</title><style>{CSS}</style><header><h1>{e(doc["title"])}</h1>']
    if doc.get("summary"):
        h.append(f'<p>{e(doc["summary"])}</p>')
    h.append('<ul class="key">' + "".join(
        f'<li><i style="background:{KINDS[k][0]}">{KINDS[k][1]}</i>{e(ui.get(k) or KINDS[k][2])}</li>' for k in used) + "</ul>")
    if doc.get("gather"):
        h.append(f'<div class="gather"><h2>{e(ui.get("gather") or "Have these ready")}</h2><ul>'
                 + "".join(f"<li>{e(g)}</li>" for g in doc["gather"]) + "</ul></div>")
    h.append("</header><main>")
    n = 0
    for p, img in zip(doc["pages"], images):
        if not p["boxes"]:
            continue
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        hits, items = [], []
        for b in p["boxes"]:
            n += 1
            colour, sign, _ = KINDS[b["kind"]]
            tip = e(f"{n}. {b['means']}")
            for k, (x0, y0, x1, y1) in enumerate(b.get("parts") or [b["rect"]]):
                pos = (f"left:{x0 / img.width:.4%};top:{y0 / img.height:.4%};"
                       f"width:{(x1 - x0) / img.width:.4%};height:{(y1 - y0) / img.height:.4%}")
                once = f'aria-label="{tip}"' if k == 0 else 'tabindex="-1" aria-hidden="true"'
                hits.append(f'<a class="hit" data-n="{n}" href="#b{n}" style="{pos}" {once} title="{tip}"></a>')
            items.append(
                f'<li class="box" id="b{n}" data-n="{n}"><span class="n" style="background:{colour}">{n}{sign}</span><div>'
                f'<p class="means">{e(b["means"])}</p><p class="label" dir="auto">{e(b["label"])}</p>'
                + (f'<p class="write">{e(b["write"])}</p>' if b.get("write") else "")
                + (f'<span class="eg" dir="auto">{e(b["example"])}</span>' if b.get("example") else "")
                + (f'<p class="note">{e(b["note"])}</p>' if b.get("note") else "") + "</div></li>")
        data = base64.b64encode(buf.getvalue()).decode()
        h.append(f'<section{" class=wide" if img.width > img.height else ""}><div class="page"><div>'
                 f'<img alt="" src="data:image/jpeg;base64,{data}">' + "".join(hits)
                 + "</div></div><ol>" + "".join(items) + "</ol></section>")
    foot = ui.get("footer") or ("Made by an AI, so it can be wrong. For anything with legal, tax or immigration "
                                "consequences, check with the office that gave you the form.")
    h.append(f"</main><footer>{e(foot)}</footer><script>{JS}</script></html>")
    return "".join(h)


def render(args):
    path = Path(args.boxes)
    work = path.parent
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        found = json.loads((work / "found.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        die(f"cannot read the work files: {err}")
    errors = check(doc, found)
    if errors:
        die("not exported, fix these first:\n  - " + "\n  - ".join(errors))
    out = Path(args.out) if args.out else work / "result"
    out.mkdir(parents=True, exist_ok=True)
    images, count = [], 0
    for i, (p, ref) in enumerate(zip(doc["pages"], found["pages"]), 1):
        p.setdefault("boxes", [])
        images.append(draw_page(Image.open(work / ref["image"]).convert("RGB"), p["boxes"], count + 1))
        if p["boxes"]:
            images[-1].save(out / f"form-page-{i}.png")
        count += len(p["boxes"])
    result = out / "form-explained.html"
    result.write_text(page_html(doc, images), encoding="utf-8")
    checked = sum(len(p["found"]) for p in found["pages"])
    print(f"{count} boxes explained; all {checked} boxes found by the scan are covered. "
          f"Look at the page for any it did not find.\n{result}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(required=True)
    p = sub.add_parser("prepare")
    p.add_argument("forms", nargs="+")
    p.add_argument("--out", required=True)
    p.set_defaults(run=prepare)
    p = sub.add_parser("crop")
    p.add_argument("page")
    for a in ("x0", "y0", "x1", "y1"):
        p.add_argument(a, type=int)
    p.add_argument("--out", required=True)
    p.set_defaults(run=crop)
    p = sub.add_parser("render")
    p.add_argument("boxes")
    p.add_argument("--out")
    p.set_defaults(run=render)
    args = ap.parse_args()
    args.run(args)


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8")
    main()
