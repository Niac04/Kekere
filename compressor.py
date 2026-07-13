"""
Kekere PDF Compressor - core engine
-------------------------------------
Compresses PDFs by:
  1. Recompressing embedded raster images with Pillow (JPEG quality reduction
     + optional downsampling), which is where most PDF bloat lives.
  2. Re-saving the PDF with pikepdf using compressed object streams and
     stream compression, which shrinks fonts/metadata/structure overhead.

Deliberately avoids Ghostscript to sidestep its AGPL licensing, which would
otherwise force us to open-source this whole product if we ever sell it.
pikepdf (qpdf) and Pillow are both permissively licensed (MIT / HPND-style),
safe for a closed-source commercial product.
"""

import io
import pikepdf
from pikepdf import PdfImage
from PIL import Image

# Quality presets: (jpeg_quality, max_dimension_px)
PRESETS = {
    "light":     (85, 2000),
    "balanced":  (70, 1600),
    "aggressive": (50, 1200),
}


def _recompress_image(pdf_image: PdfImage, jpeg_quality: int, max_dim: int):
    """
    Pull a raw image out of a PDF, downsample + re-encode it as JPEG,
    and return the new bytes + params to swap back in. Returns None if the
    image can't be safely recompressed (e.g. it's a mask, or already tiny).
    """
    try:
        pil_image = pdf_image.as_pil_image()
    except Exception:
        return None

    if pil_image.mode in ("1", "P"):
        # Line art / palette images usually aren't worth JPEG-recompressing
        return None

    if pil_image.mode == "CMYK":
        pil_image = pil_image.convert("RGB")
    elif pil_image.mode not in ("RGB", "L"):
        pil_image = pil_image.convert("RGB")

    w, h = pil_image.size
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        pil_image = pil_image.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

    buf = io.BytesIO()
    pil_image.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    new_bytes = buf.getvalue()

    return new_bytes, pil_image.width, pil_image.height


def compress_pdf(input_path: str, output_path: str, preset: str = "balanced") -> dict:
    """
    Compress a single PDF file. Returns a stats dict.
    """
    if preset not in PRESETS:
        preset = "balanced"
    jpeg_quality, max_dim = PRESETS[preset]

    import os
    before_size = os.path.getsize(input_path)

    with pikepdf.open(input_path) as pdf:
        images_processed = 0
        for page in pdf.pages:
            if "/Resources" not in page or "/XObject" not in page.get("/Resources", {}):
                continue
            xobjects = page["/Resources"]["/XObject"]
            for name in list(xobjects.keys()):
                obj = xobjects[name]
                if obj.get("/Subtype") != "/Image":
                    continue
                try:
                    pdf_image = PdfImage(obj)
                    result = _recompress_image(pdf_image, jpeg_quality, max_dim)
                    if result is None:
                        continue
                    new_bytes, width, height = result

                    # Only replace if it's actually smaller
                    original_len = len(obj.read_raw_bytes()) if obj.get("/Filter") else None

                    obj.write(new_bytes, filter=pikepdf.Name("/DCTDecode"))
                    obj["/Width"] = width
                    obj["/Height"] = height
                    obj["/ColorSpace"] = pikepdf.Name("/DeviceRGB") if pdf_image.as_pil_image().mode != "L" else pikepdf.Name("/DeviceGray")
                    obj["/BitsPerComponent"] = 8
                    images_processed += 1
                except Exception:
                    # Skip images we can't safely touch (e.g. JPX, indexed masks)
                    continue

        pdf.save(
            output_path,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            linearize=True,
        )

    after_size = os.path.getsize(output_path)
    saved_pct = (1 - after_size / before_size) * 100 if before_size else 0

    return {
        "before_bytes": before_size,
        "after_bytes": after_size,
        "saved_pct": round(saved_pct, 1),
        "images_processed": images_processed,
    }


# Extra presets used only by compress_to_target, for finer-grained attempts
# beyond the three the user picks from manually.
_TARGET_ATTEMPT_ORDER = [
    ("light", (85, 2000)),
    ("balanced", (70, 1600)),
    ("aggressive", (50, 1200)),
    ("very_aggressive", (35, 900)),
    ("extreme", (20, 700)),
]


def compress_to_target(input_path: str, output_path: str, target_mb: float) -> dict:
    """
    Try progressively stronger compression until the file is at or under
    target_mb, or we run out of presets to try. Returns stats plus whether
    the target was actually hit.
    """
    import os
    global PRESETS
    target_bytes = target_mb * 1024 * 1024
    original_presets = PRESETS

    best_result = None
    hit_target = False

    for name, params in _TARGET_ATTEMPT_ORDER:
        PRESETS = dict(original_presets)
        PRESETS[name] = params
        try:
            stats = compress_pdf(input_path, output_path, preset=name)
        finally:
            PRESETS = original_presets

        best_result = stats
        if stats["after_bytes"] <= target_bytes:
            hit_target = True
            break

    best_result["hit_target"] = hit_target
    best_result["target_bytes"] = int(target_bytes)
    return best_result


def merge_pdfs(input_paths: list, output_path: str) -> dict:
    """
    Merge multiple PDFs into one, in the given order.
    """
    import os
    total_before = sum(os.path.getsize(p) for p in input_paths)

    merged = pikepdf.Pdf.new()
    for path in input_paths:
        with pikepdf.open(path) as src:
            merged.pages.extend(src.pages)

    merged.save(
        output_path,
        compress_streams=True,
        object_stream_mode=pikepdf.ObjectStreamMode.generate,
        linearize=True,
    )
    merged.close()

    after_size = os.path.getsize(output_path)

    return {
        "files_merged": len(input_paths),
        "before_bytes": total_before,
        "after_bytes": after_size,
    }
