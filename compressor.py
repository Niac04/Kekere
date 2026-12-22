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
import os
import shutil
import zlib

import pikepdf
from pikepdf import PdfImage
from PIL import Image

# Quality presets: (jpeg_quality, max_dimension_px)
PRESETS = {
    "light":     (85, 2000),
    "balanced":  (70, 1600),
    "aggressive": (50, 1200),
}


def _save(pdf, output_path, linearize=False):
    pdf.save(
        output_path,
        compress_streams=True,
        object_stream_mode=pikepdf.ObjectStreamMode.generate,
        recompress_flate=True,
        linearize=linearize,
    )
    return os.path.getsize(output_path)


def _recompress_images(pdf, jpeg_quality: int, max_dim: int) -> int:
    """
    Downsample and re-encode every image in the document as JPEG, including
    images nested inside form XObjects. An image is only replaced when the
    new version is actually smaller. Returns how many were replaced.
    """
    images, masks = [], set()
    for obj in pdf.objects:
        if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image":
            images.append(obj)
            for key in ("/SMask", "/Mask"):
                if isinstance(obj.get(key), pikepdf.Stream):
                    masks.add(obj[key].objgen)

    replaced = 0
    for obj in images:
        try:
            if obj.get("/ImageMask") or "/Decode" in obj:
                continue
            is_mask = obj.objgen in masks
            smask = obj.get("/SMask")
            if "/Matte" in obj or (smask is not None and "/Matte" in smask):
                continue  # image and mask must keep identical dimensions
            if isinstance(obj.get("/Mask"), pikepdf.Array):
                continue  # colour key masks need exact pixel values

            img = PdfImage(obj).as_pil_image()
            if img.mode in ("1", "P"):
                continue  # line art does not suit JPEG
            if is_mask and img.mode != "L":
                continue
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")

            w, h = img.size
            if max(w, h) > max_dim:
                scale = max_dim / max(w, h)
                img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)

            old_len = len(obj.read_raw_bytes())
            if is_mask:
                # Transparency stays lossless; it only gets downsampled.
                data, filt = zlib.compress(img.tobytes(), 9), "/FlateDecode"
            else:
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
                data, filt = buf.getvalue(), "/DCTDecode"
            if len(data) >= old_len:
                continue

            obj.write(data, filter=pikepdf.Name(filt))
            obj["/Width"], obj["/Height"] = img.width, img.height
            obj["/ColorSpace"] = pikepdf.Name("/DeviceGray" if img.mode == "L" else "/DeviceRGB")
            obj["/BitsPerComponent"] = 8
            replaced += 1
        except Exception:
            continue  # leave anything we cannot safely touch
    return replaced


def compress_pdf(input_path: str, output_path: str, preset: str = "balanced") -> dict:
    """
    Compress a single PDF file. Returns a stats dict.
    """
    if preset not in PRESETS:
        preset = "balanced"
    before_size = os.path.getsize(input_path)

    with pikepdf.open(input_path) as pdf:
        images_processed = _recompress_images(pdf, *PRESETS[preset])
        after_size = _save(pdf, output_path, linearize=True)

    if after_size >= before_size:
        # Already as tight as this preset gets; never hand back a bigger file.
        shutil.copyfile(input_path, output_path)
        after_size, images_processed = before_size, 0

    return {
        "before_bytes": before_size,
        "after_bytes": after_size,
        "saved_pct": _saved_pct(before_size, after_size),
        "images_processed": images_processed,
    }


def _saved_pct(before, after):
    return round((1 - after / before) * 100, 1) if before else 0


def merge_pdfs(input_paths: list, output_path: str) -> dict:
    """
    Merge multiple PDFs into one, in the given order.
    """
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
