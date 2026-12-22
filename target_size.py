"""
Kekere target size engine
-------------------------
Shrinks a PDF to a requested size whatever it costs in quality, and reports
those costs in plain language so the user can decide if the result is usable.

It works from the gentlest step to the harshest and stops at the first one
that fits:

  1. Tidy up        remove hidden extras, repack everything tightly
  2. Vector trim    round path coordinates far finer than the eye can see
  3. Images         progressively lower image quality and resolution
  4. Attachments    remove files embedded inside the PDF
  5. Flatten pages  turn pages into pictures, heaviest first, so light text
                    pages stay sharp and selectable as long as possible
  6. Flatten all    every page a picture, at lower and lower resolution

Pages are rendered with PDFium through pypdfium2 (BSD / Apache licensed), so
there is still no Ghostscript or AGPL code in the product.
"""

import io
import math
import os
import re
import shutil
import tempfile
import threading
import zlib
from collections import Counter

import pikepdf
import pypdfium2 as pdfium
from PIL import Image, ImageChops, ImageFilter

from compressor import _recompress_images, _save, _saved_pct

# Decimal megabytes on purpose. Upload portals disagree on whether 1 MB is
# 1,000,000 or 1,048,576 bytes, and the smaller figure passes both checks.
MB = 1_000_000

# (jpeg_quality, max_dimension_px)
IMAGE_STEPS = [(85, 2000), (70, 1600), (50, 1200), (38, 1000)]

GENTLE_IMAGE_STEP = 1  # last step whose softening is hard to notice

# (mode, dpi, jpeg_quality). "mono" is crisp black and white for text pages;
# photo pages at a mono step use a small grey JPEG instead.
PAGE_STEPS = [
    ("color", 150, 55), ("color", 125, 45), ("color", 105, 38),
    ("mono", 150, 32), ("mono", 130, 30), ("mono", 112, 28),
    ("mono", 96, 25), ("mono", 82, 22), ("mono", 70, 20),
    ("mono", 58, 18), ("mono", 48, 15), ("mono", 38, 12),
    ("mono", 28, 10), ("mono", 18, 8), ("mono", 10, 5),
]

MAX_RENDER_PX = 5000  # keeps poster sized pages from exhausting memory
_pdfium_lock = threading.Lock()  # PDFium is not thread safe


# --- Step 2: vector trim ---------------------------------------------------

_TOKEN = re.compile(
    rb"""(?P<skip>%[^\r\n]*|\((?:[^()\\]|\\.|\((?:[^()\\]|\\.)*\))*\)
         |<<|>>|<[0-9A-Fa-f\s]*>|/[^\s()<>\[\]{}/%]*|[\[\]])
       |(?P<num>[+-]?(?:\d+\.?\d*|\.\d+)(?=[\s()<>\[\]{}/%]|$))
       |(?P<op>[A-Za-z'"][A-Za-z0-9*'"]*)
       |(?P<bad>[^\s])""",
    re.X | re.S,
)
_PATH_OPS = {b"m", b"l", b"c", b"v", b"y", b"re"}


def _trim_path_numbers(data: bytes):
    """
    Round path coordinates to about 0.01pt on the page. Tracks the current
    scale so content drawn in tiny units is not damaged. Returns None when the
    stream holds anything this simple scanner should not touch.
    """
    out, nums, stack = [], [], []
    ctm = (1.0, 0.0, 0.0, 1.0)
    pos = 0
    for tok in _TOKEN.finditer(data):
        kind = tok.lastgroup
        if kind == "num":
            nums.append(tok)
            continue
        if kind == "bad":
            return None
        if kind == "op":
            op = tok.group()
            if op == b"BI":
                return None  # inline image: binary data follows
            if op == b"q":
                stack.append(ctm)
            elif op == b"Q" and stack:
                ctm = stack.pop()
            elif op == b"cm" and len(nums) >= 6:
                a, b, c, d = (float(n.group()) for n in nums[-6:-2])
                A, B, C, D = ctm
                ctm = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D)
            elif op in _PATH_OPS:
                scale = max(math.hypot(*ctm[:2]), math.hypot(*ctm[2:]), 1e-6)
                places = min(6, max(0, math.ceil(math.log10(scale / 0.02))))
                for n in nums:
                    text = n.group()
                    if b"." not in text:
                        continue
                    short = b"%.*f" % (places, float(text))
                    if b"." in short:
                        short = short.rstrip(b"0").rstrip(b".")
                    if short in (b"-0", b""):
                        short = b"0"
                    if len(short) < len(text):
                        out.append(data[pos:n.start()])
                        out.append(short)
                        pos = n.end()
        nums = []
    out.append(data[pos:])
    return b"".join(out)


def _trim_vectors(pdf) -> int:
    changed = 0
    for page in pdf.pages:
        contents = page.obj.get("/Contents")
        if contents is None:
            continue
        parts = [contents] if isinstance(contents, pikepdf.Stream) else list(contents)
        try:
            old = sum(len(p.read_raw_bytes()) for p in parts)
            if old < 15_000:
                continue
            new = _trim_path_numbers(b"\n".join(p.read_bytes() for p in parts))
        except Exception:
            continue
        if new is None or len(zlib.compress(new, 9)) >= old * 0.97:
            continue
        page.obj["/Contents"] = pdf.make_stream(new)
        changed += 1
    return changed


# --- Steps 1 and 4: hidden extras ------------------------------------------

def _strip_extras(pdf):
    for key in ("/Metadata", "/StructTreeRoot", "/MarkInfo", "/PieceInfo"):
        if key in pdf.Root:
            del pdf.Root[key]
    for page in pdf.pages:
        for key in ("/Thumb", "/PieceInfo", "/Metadata"):
            if key in page.obj:
                del page.obj[key]


def _remove_attachments(pdf) -> int:
    count = len(pdf.attachments)
    names = pdf.Root.get("/Names")
    if names is not None and "/EmbeddedFiles" in names:
        del names["/EmbeddedFiles"]
    if "/AF" in pdf.Root:
        del pdf.Root["/AF"]
    return count


# --- Steps 5 and 6: pages as pictures --------------------------------------

def _page_weights(pdf):
    """Approximate bytes each page is responsible for. Shared items are split."""
    used, sizes = [], {}
    for page in pdf.pages:
        seen, streams = set(), set()
        todo = [page.obj.get(k) for k in ("/Contents", "/Annots")] + [page.resources]
        while todo:
            obj = todo.pop()
            if not isinstance(obj, pikepdf.Object):
                continue
            if obj.is_indirect:
                if obj.objgen in seen:
                    continue
                seen.add(obj.objgen)
            if isinstance(obj, pikepdf.Stream):
                streams.add(obj.objgen)
                if obj.objgen not in sizes:
                    sizes[obj.objgen] = len(obj.read_raw_bytes())
            if isinstance(obj, (pikepdf.Stream, pikepdf.Dictionary)):
                if obj.get("/Type") == "/Page":
                    continue
                todo += [obj[k] for k in obj.keys() if k not in ("/Parent", "/P", "/Dest", "/A")]
            elif isinstance(obj, pikepdf.Array):
                todo += list(obj)
        used.append(streams)
    share = Counter(s for streams in used for s in streams)
    return [sum(sizes[s] / share[s] for s in streams) for streams in used]


class _Renderer:
    """Renders pages of the original upload, so quality loss never stacks up."""

    def __init__(self, path):
        self.doc = pdfium.PdfDocument(path)
        try:
            self.doc.init_forms()
        except Exception:
            pass
        self._photo = {}

    def close(self):
        self.doc.close()

    def has_text(self, index):
        page = self.doc[index]
        text = page.get_textpage()
        try:
            return bool(text.get_text_bounded().strip())
        finally:
            text.close()
            page.close()

    def _bitmap(self, index, dpi):
        page = self.doc[index]
        try:
            size = page.get_size()
            scale = min(dpi / 72, MAX_RENDER_PX / max(size))
            return page.render(scale=scale).to_pil().convert("RGB"), size
        finally:
            page.close()

    def _is_photo(self, index):
        if index not in self._photo:
            hist = self._bitmap(index, 40)[0].convert("L").histogram()
            self._photo[index] = sum(hist[50:215]) > 0.35 * sum(hist)
        return self._photo[index]

    def encode(self, index, step):
        """Returns (data, kind, pixel_width, pixel_height, page_size_pt)."""
        mode, dpi, quality = step
        photo = mode == "mono" and self._is_photo(index)
        img, size = self._bitmap(index, dpi)
        if mode == "mono":
            img = img.convert("L")
            if not photo:
                return _fax_encode(img) + (img.width, img.height, size)
        elif not any(hi > 12 for _, hi in ImageChops.difference(
                img, img.convert("L").convert("RGB")).getextrema()):
            img = img.convert("L")  # nothing coloured here, so grey is free
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True, progressive=True)
        kind = "gray" if img.mode == "L" else "rgb"
        return buf.getvalue(), kind, img.width, img.height, size


def _fax_encode(gray):
    """Black and white with CCITT Group 4, the classic format for scanned text."""
    # Dark pixels turn black, and so does anything clearly darker than its
    # surroundings, which rescues pale grey or coloured text.
    around = gray.filter(ImageFilter.BoxBlur(max(3, gray.width // 60)))
    darker = ImageChops.subtract(around, gray).point(lambda v: 255 if v > 28 else 0)
    dark = gray.point(lambda v: 255 if v < 128 else 0)
    page = ImageChops.invert(ImageChops.lighter(dark, darker)).convert("1", dither=Image.Dither.NONE)
    buf = io.BytesIO()
    page.save(buf, format="TIFF", compression="group4", tiffinfo={278: page.height})
    raw = buf.getvalue()
    tags = Image.open(io.BytesIO(raw)).tag_v2
    data = b"".join(raw[o:o + n] for o, n in zip(tags[273], tags[279]))
    return data, "mono_flipped" if tags[262] == 1 else "mono"


def _place_picture(pdf, page, picture):
    data, kind, w, h, (pt_w, pt_h) = picture
    obj = page.obj
    image = pikepdf.Stream(pdf, data)
    image["/Type"], image["/Subtype"] = pikepdf.Name.XObject, pikepdf.Name.Image
    image["/Width"], image["/Height"] = w, h
    image["/ColorSpace"] = pikepdf.Name("/DeviceRGB" if kind == "rgb" else "/DeviceGray")
    if kind.startswith("mono"):
        image["/BitsPerComponent"] = 1
        image["/Filter"] = pikepdf.Name("/CCITTFaxDecode")
        image["/DecodeParms"] = pikepdf.Dictionary(
            K=-1, Columns=w, Rows=h, BlackIs1=(kind == "mono_flipped"))
    else:
        image["/BitsPerComponent"] = 8
        image["/Filter"] = pikepdf.Name("/DCTDecode")

    for key in ("/Annots", "/Group", "/StructParents", "/Tabs", "/B", "/AA",
                "/BleedBox", "/TrimBox", "/ArtBox"):
        if key in obj:
            del obj[key]
    box = pikepdf.Array([0, 0, round(pt_w, 2), round(pt_h, 2)])
    obj["/MediaBox"] = box
    obj["/CropBox"] = box
    obj["/Rotate"] = 0  # the picture is already the right way up
    obj["/Resources"] = pikepdf.Dictionary(XObject=pikepdf.Dictionary(I=pdf.make_indirect(image)))
    obj["/Contents"] = pdf.make_stream(b"q %.2f 0 0 %.2f 0 0 cm /I Do Q" % (pt_w, pt_h))


def _write_flattened(base_path, output_path, pictures):
    with pikepdf.open(base_path) as pdf:
        for index, picture in pictures.items():
            _place_picture(pdf, pdf.pages[index], picture)
        if len(pictures) == len(pdf.pages):
            for key in ("/AcroForm", "/Names", "/OpenAction", "/AA"):
                if key in pdf.Root:
                    del pdf.Root[key]
        return _save(pdf, output_path)


def _flatten_to_fit(renderer, base_path, output_path, target, steps):
    """
    Returns (size, step, pictures), or None if none of these steps fit. Tries each page step in turn; within a
    step it flattens as few pages as it can.
    """
    base_size = os.path.getsize(base_path)
    with pikepdf.open(base_path) as pdf:
        weights = _page_weights(pdf)
    total = len(weights)
    order = sorted(range(total), key=lambda i: -weights[i])
    sample = sorted({order[int(k * (total - 1) / 7)] for k in range(8)})

    for step in steps:
        last = step == PAGE_STEPS[-1]
        cache = {}

        def picture(i):
            if i not in cache:
                cache[i] = renderer.encode(i, step)
            return cache[i]

        # Quick forecast from a few pages, so hopeless steps are skipped.
        typical = sum(len(picture(i)[0]) for i in sample) / len(sample)
        best_case = base_size - sum(max(0, weights[i] - typical) for i in order)
        if best_case <= target * 1.25:
            chosen, estimate, tries = {}, base_size, 0
            for i in order:
                gain = weights[i] - len(picture(i)[0]) - 400
                if gain <= 0:
                    if weights[i] < typical * 0.5:
                        break  # everything after this is lighter still
                    continue
                chosen[i] = picture(i)
                estimate -= gain
                if estimate <= target * 0.995:
                    size = _write_flattened(base_path, output_path, chosen)
                    if size <= target:
                        return size, step, chosen
                    estimate, tries = size, tries + 1
                    if tries == 6:
                        break

        if last or typical * total <= target * 1.3:
            chosen, running = {}, 0
            for i in range(total):
                chosen[i] = picture(i)
                running += len(chosen[i][0])
                if running > target and not last:
                    break
            else:
                size = _write_flattened(base_path, output_path, chosen)
                if size <= target or last:
                    return size, step, chosen
    return None


# --- Telling the user what it cost -----------------------------------------

def _page_list(indexes):
    """[0, 1, 2, 6] becomes '1 to 3, 7'."""
    runs = []
    for n in sorted(i + 1 for i in indexes):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    text = [str(a) if a == b else f"{a} to {b}" for a, b in runs]
    return ", ".join(text[:12]) + (" and others" if len(text) > 12 else "")


def _describe_costs(state, total_pages):
    """Returns (severity, cons). Severity: none, mild, strong or extreme."""
    cons, severity = [], "none"

    if state["image_step"] is not None and state["images"]:
        quality, _ = IMAGE_STEPS[state["image_step"]]
        if quality <= 50:
            severity = "strong"
            cons.append("Photos, logos and scanned images are visibly softer. Small print inside them may be hard to read.")
        else:
            severity = "mild"
            cons.append("Photos and scanned images are slightly softer. Most people will not notice unless they zoom in.")

    if state["attachments"]:
        severity = "strong"
        n = state["attachments"]
        cons.append(f"{n} file{'s' if n != 1 else ''} attached inside this PDF had to be removed. Keep the original if you need them.")

    if state["pictures"]:
        mode, dpi, _ = state["page_step"]
        pages = state["pictures"]
        whole = len(pages) == total_pages
        where = "Every page is" if whole else (
            f"Page {_page_list(pages)} is" if len(pages) == 1
            else f"{len(pages)} of {total_pages} pages ({_page_list(pages)}) are")
        now = "now a picture" if whole or len(pages) == 1 else "now pictures"
        cons.append(f"{where} {now}. Links and form fields there no longer work, and zooming in will look blurry.")
        severity = "strong"

        if state["text_lost"]:
            n = state["text_lost"]
            cons.append(f"Text can no longer be selected, searched or copied on {n} page{'s' if n != 1 else ''}.")
        if mode == "mono":
            cons.append("Those pages lost their colour. Coloured stamps, signatures, highlights and pale watermarks may look different or disappear.")
        if dpi < 60:
            severity = "extreme"
            cons.append("Resolution is so low that much of the text on those pages will be hard or impossible to read. Check it before you send it anywhere.")
        elif dpi < 100:
            severity = "extreme"
            cons.append("Resolution is low. Small text, figures and account numbers may be hard to read, so check them carefully.")
        elif dpi < 125:
            cons.append("Fine print on those pages may look rough. Check small figures before you send it.")

    if state["signed"]:
        severity = "strong" if severity in ("none", "mild") else severity
        cons.append("This PDF was digitally signed. Changing the file breaks that signature, so apps will show it as invalid.")
    if state["tagged"]:
        severity = "mild" if severity == "none" else severity
        cons.append("Accessibility tags were removed, so screen readers may read the pages less smoothly.")
    return severity, cons


# --- Public entry point ----------------------------------------------------

def compress_to_target(input_path: str, output_path: str, target_mb: float) -> dict:
    """
    Shrink input_path to at most target_mb, whatever it costs, and report the
    costs. hit_target is False only when the target is physically impossible,
    in which case the smallest achievable file is returned.
    """
    before = os.path.getsize(input_path)
    target = int(target_mb * MB)
    state = {"image_step": None, "images": 0, "attachments": 0, "pictures": {},
             "page_step": None, "text_lost": 0, "signed": False, "tagged": False}

    def result(size, total_pages, sharp_bytes=None):
        severity, cons = _describe_costs(state, total_pages)
        return {
            "before_bytes": before,
            "after_bytes": size,
            "saved_pct": _saved_pct(before, size),
            "target_bytes": target,
            "hit_target": size <= target,
            "severity": severity,
            "cons": cons,
            "pages_flattened": len(state["pictures"]),
            # Smallest size that kept every page as real text, when we went past it
            "sharp_bytes": sharp_bytes,
        }

    if before <= target:
        shutil.copyfile(input_path, output_path)
        with pikepdf.open(input_path) as pdf:
            return result(before, len(pdf.pages))

    with tempfile.TemporaryDirectory() as tmp:
        base = os.path.join(tmp, "base.pdf")
        with pikepdf.open(input_path) as pdf:
            total_pages = len(pdf.pages)
            state["tagged"] = "/StructTreeRoot" in pdf.Root
            form = pdf.Root.get("/AcroForm")
            state["signed"] = form is not None and bool(int(form.get("/SigFlags", 0)) & 1)
            _strip_extras(pdf)
            _trim_vectors(pdf)
            size = _save(pdf, base)
        if size <= target:
            shutil.copyfile(base, output_path)
            return result(size, total_pages)

        tidy = os.path.join(tmp, "tidy.pdf")
        gentle = os.path.join(tmp, "gentle.pdf")
        gentle_images = 0
        os.replace(base, tidy)
        for number, (quality, max_dim) in enumerate(IMAGE_STEPS):
            with pikepdf.open(tidy) as pdf:
                state["images"] = _recompress_images(pdf, quality, max_dim)
                state["image_step"] = number
                size = _save(pdf, base)
            if size <= target:
                shutil.copyfile(base, output_path)
                return result(size, total_pages)
            if number <= GENTLE_IMAGE_STEP:
                shutil.copyfile(base, gentle)
                gentle_images = state["images"]
            if not state["images"]:
                break

        with pikepdf.open(base, allow_overwriting_input=True) as pdf:
            state["attachments"] = _remove_attachments(pdf)
            if state["attachments"]:
                size = _save(pdf, base)
        if size <= target:
            shutil.copyfile(base, output_path)
            return result(size, total_pages)

        sharp = size
        with _pdfium_lock:
            renderer = _Renderer(input_path)
            try:
                # Full colour pages with lightly compressed photos look best, so
                # try that pairing before settling for the harsher images.
                fit = None
                if not state["attachments"]:
                    fit = _flatten_to_fit(renderer, gentle, output_path, target, PAGE_STEPS[:1])
                if fit:
                    state["images"] = gentle_images
                    state["image_step"] = min(state["image_step"], GENTLE_IMAGE_STEP)
                else:
                    fit = _flatten_to_fit(renderer, base, output_path, target, PAGE_STEPS)
                size, state["page_step"], state["pictures"] = fit
                state["text_lost"] = sum(renderer.has_text(i) for i in state["pictures"])
            finally:
                renderer.close()
        if len(state["pictures"]) == total_pages:
            state["images"] = 0  # the image step no longer shows in the result
        return result(size, total_pages, sharp_bytes=sharp)
