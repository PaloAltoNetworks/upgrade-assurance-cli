"""A capacity report as a PDF to hand over, for one device or for many.

It is made from what a capacity run saved for each device (`capacity_analyze.stored_form`), so a PDF can be made at
any time, also for a result whose HTML report has been removed. A summary of the devices comes first when there is more
than one, then a section for each device with its utilization and every limit that was checked.
"""

import datetime

from upgrade_assurance_cli.cli.readiness_report import (
    HEAD_FILL,
    INK,
    MARGIN,
    MUTED,
    PAGE_W,
    _Pdf,
    _wrap,
)

OK, WARN, BAD, GREY = (
    (0.05, 0.55, 0.38),
    (0.75, 0.45, 0.02),
    (0.80, 0.15, 0.15),
    (0.50, 0.52, 0.60),
)
STATUS = {  # the state of a row -> the word shown and its color
    "ok": ("OK", OK), "warning": ("Warning", WARN), "critical": ("Critical", BAD), "over": ("Over the limit", BAD),
    "unknown": ("No limit known", GREY),
}  # fmt: skip
VERDICT = {  # the verdict of a device -> the word shown and its color
    "healthy": ("Healthy", OK), "attention": ("Attention", WARN), "warning": ("Attention", WARN),
    "critical": ("Critical", BAD), "unknown": ("No limit known", GREY),
}  # fmt: skip
USABLE = PAGE_W - 2 * MARGIN


def _number(value, unit: str | None = None) -> str:
    """A figure as a person would write it: thousands separated, no needless decimals, with its unit."""
    if value is None or value == "":
        return "-"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    text = f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}".rstrip("0")
    return (
        f"{text} {unit}".strip()
        if unit and unit != "%"
        else text + ("%" if unit == "%" else "")
    )


def _table(pdf: _Pdf, columns: list[tuple[str, float]], rows: list[list], colors=None):
    """A table that goes on to a new page, with its header again, when it runs out of room.
    A row is a list of texts; `colors` gives a color for the cells of the same position, or None.
    """

    def header():
        pdf.rect(MARGIN, pdf.y - 16, sum(w for _, w in columns), 16, HEAD_FILL)
        x = MARGIN
        for label, width in columns:
            pdf.text(x + 4, pdf.y - 11, label, 8, True, MUTED)
            x += width
        pdf.y -= 16

    if not pdf.room(48):
        pdf.new_page()
    header()
    for number, row in enumerate(rows):
        wrapped = [
            _wrap(str(value), width - 8, 8.5) for value, (_, width) in zip(row, columns)
        ]
        height = max(len(lines) for lines in wrapped) * 11 + 6
        if not pdf.room(height):
            pdf.new_page()
            header()
        x = MARGIN
        for index, ((_, width), lines) in enumerate(zip(columns, wrapped)):
            color = (colors[number][index] if colors else None) or INK
            for n, line in enumerate(lines):
                pdf.text(x + 4, pdf.y - 11 - n * 11, line, 8.5, color is not INK, color)
            x += width
        pdf.line(
            MARGIN, pdf.y - height, MARGIN + sum(w for _, w in columns), pdf.y - height
        )
        pdf.y -= height


def _name(data: dict) -> str:
    device = data.get("device") or {}
    return (
        device.get("hostname") or device.get("host") or device.get("file") or "device"
    )


def _summary(pdf: _Pdf, entries: list[dict]):
    pdf.text(MARGIN, pdf.y - 12, "Summary", 13, True)
    pdf.y -= 24
    columns = [("Device", 150), ("Address", 95), ("Model", 85), ("Serial", 125), ("Data from", 110), ("Result", 80),
               ("Critical", 55), ("Warnings", USABLE - 700)]  # fmt: skip
    rows, colors = [], []
    for data in entries:
        device, counts = data.get("device") or {}, data.get("counts") or {}
        word, color = VERDICT.get(data.get("verdict"), ("-", INK))
        rows.append([
            _name(data), device.get("host") or "", device.get("model") or "", device.get("serial") or "",
            (device.get("taken_at") or "").replace("T", " "), word,
            str((counts.get("critical") or 0) + (counts.get("over") or 0)), str(counts.get("warning") or 0),
        ])  # fmt: skip
        colors.append([None, None, None, None, None, color, None, None])
    _table(pdf, columns, rows, colors)


def _device(pdf: _Pdf, data: dict, new_page: bool = True):
    device = data.get("device") or {}
    if new_page:
        pdf.new_page()
    pdf.text(MARGIN, pdf.y - 14, _name(data), 15, True)
    pdf.y -= 24
    word, color = VERDICT.get(data.get("verdict"), ("-", INK))
    meta = " - ".join(
        x
        for x in (
            device.get("model"),
            device.get("host"),
            f"serial {device['serial']}" if device.get("serial") else None,
            f"PAN-OS {device['sw_version']}" if device.get("sw_version") else None,
            (
                f"data from {device['taken_at'].replace('T', ' ')}"
                if device.get("taken_at")
                else None
            ),
        )
        if x
    )
    pdf.text(MARGIN, pdf.y - 8, meta, 9, color=MUTED)
    pdf.y -= 16
    pdf.text(MARGIN, pdf.y - 8, word, 11, True, color)
    if data.get("basis"):
        pdf.text(MARGIN + 110, pdf.y - 8, str(data["basis"]), 9, color=MUTED)
    pdf.y -= 24

    utilization = data.get("utilization") or []
    if utilization:
        pdf.text(MARGIN, pdf.y - 10, "Utilization", 11, True)
        pdf.y -= 20
        columns = [
            ("Resource", 220),
            ("Now", 90),
            ("Average", 90),
            ("Highest", 90),
            ("Limit", 100),
            ("Status", USABLE - 590),
        ]
        rows, colors = [], []
        for u in utilization:
            unit = u.get("unit")
            word, shade = STATUS.get(u.get("status"), STATUS["unknown"])
            rows.append([u.get("title") or u.get("key") or "", _number(u.get("now"), unit), _number(u.get("average"), unit),
                         _number(u.get("peak"), unit), _number(u.get("limit"), unit), word])  # fmt: skip
            colors.append([None] * 5 + [shade])
        _table(pdf, columns, rows, colors)
        pdf.y -= 12

    findings = data.get("findings") or []
    categories: dict[str, list[dict]] = {}
    for f in findings:
        categories.setdefault(f.get("category") or "Other", []).append(f)
    for category, items in categories.items():
        if not pdf.room(70):
            pdf.new_page()
        pdf.text(MARGIN, pdf.y - 10, category, 11, True)
        pdf.y -= 20
        columns = [
            ("Item", 250),
            ("Current", 100),
            ("Limit", 100),
            ("Of the limit", 80),
            ("Status", 100),
            ("Notes", USABLE - 630),
        ]
        rows, colors = [], []
        for f in items:
            word, shade = STATUS.get(f.get("status"), STATUS["unknown"])
            percent = (
                f.get("basis_percent")
                if f.get("basis_percent") is not None
                else f.get("percent")
            )
            rows.append([f.get("label") or f.get("key") or "", _number(f.get("current")), _number(f.get("limit")),
                         f"{percent:.0f}%" if isinstance(percent, (int, float)) else "-", word,
                         "; ".join(f.get("notes") or [])])  # fmt: skip
            colors.append([None] * 4 + [shade, None])
        _table(pdf, columns, rows, colors)
        pdf.y -= 12

    for note in data.get("notes") or []:
        for line in _wrap(note, USABLE, 8.5):
            if not pdf.room(12):
                pdf.new_page()
            pdf.text(MARGIN, pdf.y - 9, line, 8.5, color=MUTED)
            pdf.y -= 11


def to_pdf(
    entries: list[dict], title: str = "Capacity analysis report", subtitle: str = ""
) -> bytes:
    """`entries`: what was saved for each device. One device: its section. Several: a summary, then a section each."""
    pdf = _Pdf()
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
    if len(entries) > 1:
        _summary(pdf, entries)
    for data in entries:
        _device(pdf, data, new_page=len(entries) > 1)  # one device goes under the title
    return pdf.build("PAN-OS Upgrade Assurance - Capacity analysis")
