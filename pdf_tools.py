"""
Kekere PDF Tools - split, rotate, protect, unlock
----------------------------------------------------
All built on pikepdf (qpdf) - same permissive-license foundation as
compressor.py, no Ghostscript/AGPL involved.
"""

import os
import re
import pikepdf


class PageSpecError(ValueError):
    """Raised when a user-supplied page range/selection string is invalid."""
    pass


def _parse_single_range(token: str, num_pages: int):
    """
    Parse one token like '3', '1-3', or '5-5' into a list of 0-indexed
    page numbers, in order. Raises PageSpecError on anything invalid.
    """
    token = token.strip()
    if not token:
        raise PageSpecError("Empty page range.")

    if "-" in token:
        parts = token.split("-")
        if len(parts) != 2:
            raise PageSpecError(f"Invalid range: '{token}'")
        start_str, end_str = parts
        if not (start_str.strip().isdigit() and end_str.strip().isdigit()):
            raise PageSpecError(f"Invalid range: '{token}'")
        start, end = int(start_str), int(end_str)
    else:
        if not token.isdigit():
            raise PageSpecError(f"Invalid page number: '{token}'")
        start = end = int(token)

    if start < 1 or end < 1 or start > num_pages or end > num_pages:
        raise PageSpecError(
            f"Page range '{token}' is out of bounds (document has {num_pages} pages)."
        )
    if start > end:
        raise PageSpecError(f"Invalid range: '{token}' (start after end).")

    return list(range(start - 1, end))  # 0-indexed


def parse_split_groups(spec: str, num_pages: int):
    """
    Parse a comma-separated spec like '1-3,4-6,9' into a list of GROUPS,
    where each group becomes one output PDF. e.g. '1-3,4-6,9' -> three
    output files: pages 1-3, pages 4-6, and page 9.
    """
    if not spec or not spec.strip():
        raise PageSpecError("Please enter at least one page range.")

    groups = []
    for token in spec.split(","):
        groups.append(_parse_single_range(token, num_pages))
    return groups


def parse_page_selection(spec: str, num_pages: int):
    """
    Parse a spec like 'all', '1,3,5-7' into a flat sorted set of 0-indexed
    page numbers to act on (e.g. which pages to rotate).
    """
    if not spec or not spec.strip() or spec.strip().lower() == "all":
        return set(range(num_pages))

    selected = set()
    for token in spec.split(","):
        selected.update(_parse_single_range(token, num_pages))
    return selected


def split_pdf(input_path: str, output_dir: str, mode: str = "each_page", ranges_spec: str = None):
    """
    Split a PDF. mode='each_page' -> one file per page.
    mode='ranges' -> uses ranges_spec (comma-separated groups, see
    parse_split_groups) to produce one file per group.

    Returns a list of dicts: [{"filename": ..., "path": ..., "bytes": ...}, ...]
    """
    os.makedirs(output_dir, exist_ok=True)
    base_name = os.path.splitext(os.path.basename(input_path))[0]

    with pikepdf.open(input_path) as src:
        num_pages = len(src.pages)

        if mode == "each_page":
            groups = [[i] for i in range(num_pages)]
        elif mode == "ranges":
            groups = parse_split_groups(ranges_spec, num_pages)
        else:
            raise ValueError(f"Unknown split mode: {mode}")

        results = []
        for idx, group in enumerate(groups, start=1):
            out_pdf = pikepdf.Pdf.new()
            for page_num in group:
                out_pdf.pages.append(src.pages[page_num])

            if mode == "each_page":
                filename = f"{base_name}_page{idx}.pdf"
            else:
                first, last = group[0] + 1, group[-1] + 1
                label = str(first) if first == last else f"{first}-{last}"
                filename = f"{base_name}_part{idx}_p{label}.pdf"

            out_path = os.path.join(output_dir, filename)
            out_pdf.save(out_path)
            out_pdf.close()

            results.append({
                "filename": filename,
                "path": out_path,
                "bytes": os.path.getsize(out_path),
            })

        return results


def rotate_pdf(input_path: str, output_path: str, angle: int, pages_spec: str = "all"):
    """
    Rotate pages by angle (must be a multiple of 90, e.g. 90, 180, 270, -90).
    pages_spec selects which pages to rotate ('all' or e.g. '1,3,5-7').
    """
    if angle % 90 != 0:
        raise ValueError("Rotation angle must be a multiple of 90.")

    with pikepdf.open(input_path) as pdf:
        num_pages = len(pdf.pages)
        selected = parse_page_selection(pages_spec, num_pages)

        for i, page in enumerate(pdf.pages):
            if i in selected:
                page.rotate(angle, relative=True)

        pdf.save(output_path)

    return {
        "pages_rotated": len(selected),
        "total_pages": num_pages,
        "bytes": os.path.getsize(output_path),
    }


def protect_pdf(input_path: str, output_path: str, password: str):
    """
    Add password protection. Same password used as both user and owner
    password for simplicity (owner password would normally allow editing
    permissions without the open-password, but a single shared password
    is the expected behavior for a simple 'lock this file' feature).
    """
    if not password:
        raise ValueError("Password cannot be empty.")

    with pikepdf.open(input_path) as pdf:
        pdf.save(
            output_path,
            encryption=pikepdf.Encryption(user=password, owner=password, R=6),
        )

    return {"bytes": os.path.getsize(output_path)}


def unlock_pdf(input_path: str, output_path: str, password: str):
    """
    Remove password protection from a PDF, given the correct password.
    Raises pikepdf.PasswordError if the password is wrong.
    """
    with pikepdf.open(input_path, password=password) as pdf:
        pdf.save(output_path)

    return {"bytes": os.path.getsize(output_path)}
