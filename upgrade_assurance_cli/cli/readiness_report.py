"""Readiness reports as files: a CSV for a spreadsheet and a PDF to hand over.

Both list, for each device, every check that ran with its result, the reason and what to do about it. The PDF is
written here directly (a small, plain document with the standard Helvetica font), so it needs nothing installed.
"""

import csv
import datetime
import io

from upgrade_assurance_cli.cli import readiness

# One device's results: {"device", "name", "model", "sw_version", "timestamp", "results": {check: {status, reason}}}
Entry = dict

COLUMNS = [
    "Device",
    "Name",
    "Check",
    "Category",
    "Priority",
    "Status",
    "Details",
    "Remediation / Best practices",
]


def rows_for(entry: Entry) -> list[dict]:
    """The checks of one device as report rows: the problems first, the most important first, then the rest."""
    order = {c["name"]: i for i, c in enumerate(readiness.CATALOG)}
    rows = []
    for name, result in entry["results"].items():
        status = readiness.presented(name, result)
        spec = readiness.BY_NAME.get(name, {})
        rows.append(
            {
                "name": name,
                "label": spec.get("label", name.replace("_", " ")),
                "category": spec.get("category", ""),
                "priority": readiness.priority_of(name),
                "status": status,
                "word": readiness.status_label(name, status),
                "details": result.get("reason", "") or "",
                "remediation": readiness.remediation_for(name, status),
            }
        )
    problem = (readiness.FAIL, readiness.ERROR, readiness.WARNING)
    rows.sort(
        key=lambda r: (
            (
                0
                if r["status"] in problem
                else 2 if r["status"] == readiness.SKIPPED else 1
            ),
            r["priority"] if r["status"] in problem else 0,
            order.get(r["name"], 999),
        )
    )
    return rows


def to_csv(entries: list[Entry]) -> bytes:
    """A CSV with a byte order mark, which is what spreadsheets need to read accents and symbols correctly."""
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    writer.writerow(COLUMNS)
    for entry in entries:
        for r in rows_for(entry):
            writer.writerow(
                [
                    entry["device"],
                    entry.get("name") or "",
                    r["label"],
                    r["category"],
                    f"P{r['priority']}",
                    r["word"],
                    r["details"],
                    r["remediation"],
                ]
            )
    return ("﻿" + out.getvalue()).encode("utf-8")


# ----------------------------------------------------------------------------------------------------------------
# PDF
# ----------------------------------------------------------------------------------------------------------------

PAGE_W, PAGE_H, MARGIN = 842.0, 595.0, 36.0  # A4, landscape
# Helvetica character widths, in thousandths of the font size, for the characters from space to tilde
_WIDTHS = (
    [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278]
    + [556] * 10
    + [278, 278, 584, 584, 584, 556, 1015]
    + [
        667,
        667,
        722,
        722,
        667,
        611,
        778,
        722,
        278,
        500,
        667,
        556,
        833,
        722,
        778,
        667,
        778,
        722,
        667,
        611,
        722,
        667,
        944,
        667,
        667,
        611,
    ]
    + [278, 278, 278, 469, 556, 333]
    + [
        556,
        556,
        500,
        556,
        556,
        278,
        556,
        556,
        222,
        222,
        500,
        222,
        833,
        556,
        556,
        556,
        556,
        333,
        500,
        278,
        556,
        500,
        722,
        500,
        500,
        500,
    ]
    + [334, 260, 334, 584]
)
COLORS = {  # status word -> fill color (r, g, b)
    "OK": (0.05, 0.55, 0.38), "BLOCKER": (0.80, 0.15, 0.15), "WARNING": (0.75, 0.45, 0.02), "NOTE": (0.15, 0.40, 0.80),
    "COULD NOT CHECK": (0.75, 0.45, 0.02), "SKIPPED": (0.50, 0.52, 0.60),
}  # fmt: skip
INK, MUTED, RULE, HEAD_FILL = (
    (0.08, 0.10, 0.22),
    (0.40, 0.44, 0.56),
    (0.80, 0.83, 0.90),
    (0.93, 0.95, 0.99),
)


def _text(value: str) -> str:
    """Only what the standard font can draw: other characters become a close ASCII one or a question mark."""
    swaps = {
        "–": "-",
        "—": "-",
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "·": "-",
        "•": "-",
        "…": "...",
    }
    value = "".join(swaps.get(c, c) for c in str(value))
    return "".join(
        c if c == "\n" or 32 <= ord(c) < 127 or 160 <= ord(c) < 256 else "?"
        for c in value
    )


def _width(text: str, size: float, bold: bool = False) -> float:
    total = sum(_WIDTHS[ord(c) - 32] if 32 <= ord(c) < 127 else 556 for c in text)
    return total * size / 1000 * (1.07 if bold else 1)


def _wrap(text: str, width: float, size: float, bold: bool = False) -> list[str]:
    lines: list[str] = []
    for paragraph in _text(text).split("\n"):
        line = ""
        for word in paragraph.split(" "):
            while (
                _width(word, size, bold) > width and len(word) > 1
            ):  # a word longer than the cell is cut
                fit = len(word)
                while fit > 1 and _width(word[:fit], size, bold) > width:
                    fit -= 1
                if line:
                    lines.append(line)
                    line = ""
                lines.append(word[:fit])
                word = word[fit:]
            candidate = f"{line} {word}".strip() if line else word
            if _width(candidate, size, bold) <= width:
                line = candidate
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines or [""]


class _Pdf:
    """Collects drawing instructions page by page, then writes them as a PDF file."""

    def __init__(self):
        self.pages: list[list[str]] = [[]]
        self.y = PAGE_H - MARGIN

    @property
    def ops(self) -> list[str]:
        return self.pages[-1]

    def new_page(self):
        self.pages.append([])
        self.y = PAGE_H - MARGIN

    def room(self, height: float) -> bool:
        return self.y - height >= MARGIN + 14

    def text(
        self,
        x: float,
        y: float,
        value: str,
        size: float = 9,
        bold: bool = False,
        color=INK,
    ):
        escaped = (
            _text(value).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        )
        r, g, b = color
        self.ops.append(
            f"BT /{'F2' if bold else 'F1'} {size} Tf {r} {g} {b} rg {x:.2f} {y:.2f} Td ({escaped}) Tj ET"
        )

    def rect(self, x: float, y: float, w: float, h: float, fill):
        r, g, b = fill
        self.ops.append(f"{r} {g} {b} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")

    def line(self, x1: float, y1: float, x2: float, y2: float, color=RULE):
        r, g, b = color
        self.ops.append(
            f"{r} {g} {b} RG 0.5 w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def build(self, footer: str) -> bytes:
        objects: list[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        add(b"<< /Type /Catalog /Pages 2 0 R >>")  # 1
        add(b"")  # 2: the page list, filled in below
        add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        )  # 3
        add(
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
        )  # 4
        page_ids = []
        total = len(self.pages)
        for number, ops in enumerate(self.pages, 1):
            label = f"{footer}   Page {number} of {total}"
            r, g, b = MUTED
            body = "\n".join(
                ops
                + [
                    f"BT /F1 8 Tf {r} {g} {b} rg {MARGIN} 20 Td ({_text(label).replace('(', '[').replace(')', ']')}) Tj ET"
                ]
            )
            stream = body.encode("cp1252", "replace")
            content = add(
                b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
            )
            page_ids.append(
                add(
                    f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] /Contents {content} 0 R "
                    f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>".encode()
                )
            )
        objects[1] = (
            "<< /Type /Pages /Kids ["
            + " ".join(f"{i} 0 R" for i in page_ids)
            + f"] /Count {len(page_ids)} >>"
        ).encode()
        out = bytearray(b"%PDF-1.4\n")
        offsets = []
        for number, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        for offset in offsets:
            out += f"{offset:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def to_pdf(
    entries: list[Entry], title: str = "Readiness report", subtitle: str = ""
) -> bytes:
    pdf = _Pdf()
    usable = PAGE_W - 2 * MARGIN
    pdf.text(MARGIN, pdf.y - 14, title, 18, True)
    pdf.y -= 26
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    pdf.text(
        MARGIN,
        pdf.y - 8,
        " - ".join(x for x in (subtitle, f"Created {stamp}") if x),
        9,
        color=MUTED,
    )
    pdf.y -= 24

    # a line for each device first, so the whole picture fits on the first page
    summary = []
    for entry in entries:
        counts = readiness.summarize(entry["results"])
        summary.append((entry, counts))
    cols = [
        ("Device", 260),
        ("Result", 90),
        ("Blockers", 70),
        ("Warnings", 70),
        ("Notes", 60),
        ("Checks passed", 90),
    ]
    x = MARGIN
    pdf.rect(MARGIN, pdf.y - 16, sum(w for _, w in cols), 16, HEAD_FILL)
    for label, w in cols:
        pdf.text(x + 4, pdf.y - 11, label, 8, True, MUTED)
        x += w
    pdf.y -= 16
    verdict_word = {"ready": "Ready", "review": "Review", "not_ready": "Not ready"}
    verdict_color = {
        "ready": COLORS["OK"],
        "review": COLORS["WARNING"],
        "not_ready": COLORS["BLOCKER"],
    }
    for entry, info in summary:
        if not pdf.room(16):
            pdf.new_page()
        label = entry["device"] + (f"  {entry['name']}" if entry.get("name") else "")
        values = [
            label,
            verdict_word[info["verdict"]],
            str(info["blockers"]),
            str(info["warnings"]),
            str(info["advisories"]),
            str(info["counts"][readiness.SUCCESS]),
        ]
        x = MARGIN
        for i, ((_, w), value) in enumerate(zip(cols, values)):
            shown = _wrap(value, w - 8, 9)[0]
            pdf.text(
                x + 4,
                pdf.y - 11,
                shown,
                9,
                i == 1,
                verdict_color[info["verdict"]] if i == 1 else INK,
            )
            x += w
        pdf.line(MARGIN, pdf.y - 16, MARGIN + sum(w for _, w in cols), pdf.y - 16)
        pdf.y -= 16
    pdf.y -= 14

    widths = [44, 92, 150, 78, 205, usable - 44 - 92 - 150 - 78 - 205]
    heads = [
        "Priority",
        "Category",
        "Check",
        "Status",
        "Details",
        "Remediation / Best practices",
    ]

    def header_row():
        pdf.rect(MARGIN, pdf.y - 16, usable, 16, HEAD_FILL)
        x = MARGIN
        for label, w in zip(heads, widths):
            pdf.text(x + 4, pdf.y - 11, label, 8, True, MUTED)
            x += w
        pdf.y -= 16

    for entry, info in summary:
        rows = rows_for(entry)
        details = [
            entry["device"] + (f"  {entry['name']}" if entry.get("name") else "")
        ]
        meta = " - ".join(
            x
            for x in (
                entry.get("model"),
                f"PAN-OS {entry['sw_version']}" if entry.get("sw_version") else None,
                f"checked {entry['timestamp']}" if entry.get("timestamp") else None,
            )
            if x
        )
        if not pdf.room(60):
            pdf.new_page()
        pdf.text(MARGIN, pdf.y - 12, details[0], 12, True)
        pdf.text(
            MARGIN + _width(details[0], 12, True) + 10,
            pdf.y - 12,
            f"{verdict_word[info['verdict']]}",
            10,
            True,
            verdict_color[info["verdict"]],
        )
        pdf.y -= 18
        if meta:
            pdf.text(MARGIN, pdf.y - 8, meta, 8, color=MUTED)
            pdf.y -= 14
        header_row()
        for r in rows:
            cells = [
                f"P{r['priority']}",
                r["category"],
                r["label"],
                r["word"],
                r["details"] or "-",
                r["remediation"] or "-",
            ]
            wrapped = [
                _wrap(c, w - 8, 8.5, i == 3)
                for i, (c, w) in enumerate(zip(cells, widths))
            ]
            height = max(len(lines) for lines in wrapped) * 10.5 + 6
            if not pdf.room(height):
                pdf.new_page()
                header_row()
            x = MARGIN
            for i, (lines, w) in enumerate(zip(wrapped, widths)):
                color = COLORS.get(r["word"], INK) if i == 3 else INK
                for n, line in enumerate(lines):
                    pdf.text(x + 4, pdf.y - 11 - n * 10.5, line, 8.5, i == 3, color)
                x += w
            pdf.line(MARGIN, pdf.y - height, MARGIN + usable, pdf.y - height)
            pdf.y -= height
        pdf.y -= 18
    return pdf.build(title)
