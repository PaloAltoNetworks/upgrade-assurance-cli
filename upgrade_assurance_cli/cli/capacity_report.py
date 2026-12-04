"""The capacity report: one HTML file, with everything in it and nothing fetched from anywhere.

The device's details are on top, then one table per category
(Performance, Policies, Objects, Interfaces, User ID and App ID, Global Protect Client VPN) with the field, the model's
maximum, what the firewall holds and a health dot. It opens in any browser, works offline, and prints to PDF from the
browser, one firewall to a page. Several firewalls give a summary page first.

Everything that came from a device or a person is escaped before it is written, so a hostname with markup in it is
shown as text and never run.
"""

import datetime
import html

from upgrade_assurance_cli.cli.capacity_analyze import (
    ELEVATED,
    FRAME_HOURS,
    FRAME_TITLES,
    FRAMES,
    RESOURCE_KEYS,
    Analysis,
    Finding,
)

e = html.escape

INTRO = (
    "This capacity analysis report compares the current utilization of your Palo Alto Networks firewall against "
    "its maximum capabilities. The report is divided into key categories including {categories}."
)
PANORAMA_INTRO = "This report shows how busy the management plane of your Panorama was over the last 3 days: its CPU and its memory."
DOT_LABEL = {
    "ok": "Within capacity limits",
    "warning": "Approaching the limit",
    "critical": "Requires attention",
    "over": "Over capacity",
    "unknown": "No limit or reading",
}
LEGEND = (
    "ok",
    "warning",
    "critical",
)  # the dots every report explains; the others when a row uses them


def number(value, unit: str | None = None) -> str:
    """12345 -> '12,345'; None -> N/A. The unit follows the number: '150,000 cps'."""
    if value is None:
        return "N/A"
    if isinstance(value, float) and value != int(value):
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
    else:
        text = f"{int(value):,}"
    return f"{text} {unit}" if unit == "cps" else text


def percent(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.1f}%" if value < 10 else f"{value:.0f}%"


def when(moment: datetime.datetime | None) -> str:
    return moment.strftime("%m/%d/%Y %H:%M") if moment else "an unknown time"


def source_text(analysis: Analysis) -> str:
    s = analysis.snapshot
    return f"Tech support file taken {when(s.taken_at)}" + (
        f" ({s.file})" if s.file else ""
    )


def dot(status: str, label: str | None = None) -> str:
    return (
        f'<span class="dot {e(status)}" title="{e(label or DOT_LABEL[status])}"></span>'
    )


def row(f: Finding) -> str:
    unit = "cps" if f.key == "connections_per_second" else None
    tip = " ".join(f.notes)
    label = e(f.label) + (
        f' <span class="note" title="{e(tip)}">*</span>' if tip else ""
    )
    pct = percent(f.basis_percent)
    return (
        f"<tr><td>{label}</td><td>{e(number(f.limit, unit))}</td><td>{e(number(f.current))}</td>"
        f'<td class="health">{dot(f.status)}'
        + (f'<span class="pct">{e(pct)}</span>' if pct else "")
        + "</td></tr>"
    )


def category_table(title: str, findings: list[Finding]) -> str:
    head = "<tr><th>Field</th><th>Maximum Capacity</th><th>Customer Capacity</th><th>Health Status</th></tr>"
    return (
        f"<h2>{e(title)}</h2><table>{head}{''.join(row(f) for f in findings)}</table>"
    )


def proof_page(analysis: Analysis) -> str:
    """For every row: where its number came from, the rule that was applied and what was found, then where its
    maximum comes from. Anyone can check a number against the file or the command named here.
    """
    s = analysis.snapshot
    shown = f"the tech support file {s.file}" if s.file else "the tech support file"
    rows = []
    for f in analysis.findings:
        ev = f.evidence
        rows.append(
            f"<tr><td>{e(f.label)}</td><td>{e(number(f.current))}</td>"
            + (
                f"<td>{e(ev.source)}</td><td>{e(ev.how)}</td><td>{e(ev.detail)}</td>"
                if ev
                else '<td colspan="3" class="muted">Not read from this source.</td>'
            )
            + f"<td>{e(number(f.limit))}</td><td>{e(f.limit_source)}</td></tr>"
        )
    head = (
        "<tr><th>Field</th><th>Customer Capacity</th><th>Read from</th><th>How it is counted</th><th>Proof</th>"
        "<th>Maximum</th><th>Maximum comes from</th></tr>"
    )
    ds = analysis.datasheet
    source = analysis.limits_source or {}
    tail = ""
    if ds or source:
        bits = [
            f"Limits captured {source['captured']}" if source.get("captured") else "",
            f"datasheet: {ds['datasheet']}" if ds.get("datasheet") else "",
            f"for PAN-OS {ds['pan_os']}" if ds.get("pan_os") else "",
        ]
        tail = f'<p class="small">{e("; ".join(b for b in bits if b))}</p>'
    how = "".join(f"<p>{e(b)}</p>" for b in analysis.basis)
    if s.panorama:  # two figures read from one log: no table of rows
        return (
            '<section class="page proof">'
            "<h1>Where each number comes from</h1>"
            f'<p class="small">The CPU and memory figures for {e(s.hostname or s.host or "this Panorama")} were read from '
            f"{e(shown)}: the management plane monitor log (mp-monitor.log and its rotated copies). Each reading holds the "
            "average and the highest CPU over the last 180 seconds, and the memory in use. The charts and the figures under "
            "them are worked out from those readings, over the last 3 days they cover.</p>"
            f"{how}</section>"
        )
    return (
        '<section class="page proof">'
        "<h1>Where each number comes from</h1>"
        f'<p class="small">Every figure in the report for {e(s.hostname or s.host or "this firewall")} was taken '
        f"from {e(shown)}. Each row names the file and path or the command it was read from, the rule applied, and what "
        f"was found, so it can be checked by hand.</p>"
        f'<table class="proof-table">{head}{"".join(rows)}</table>{how}{tail}</section>'
    )


def legend_item(status: str, analysis: Analysis) -> str:
    extra = {
        "warning": f" (from {analysis.warning:g}% of the limit)",
        "critical": f" (from {analysis.critical:g}% of the limit)",
    }.get(status, "")
    return f"<li>{dot(status)} {e(DOT_LABEL[status])}{e(extra)}</li>"


def amount(value, unit: str) -> str:
    """A figure of the summary in its unit: 54.4 Mbps, 8.8 Gbps, 73,763 sessions, 1,526 cps."""
    if value is None:
        return "N/A"
    if unit == "Mbps":
        return f"{value / 1000:,.2f} Gbps" if value >= 1000 else f"{value:,.1f} Mbps"
    if unit == "%":
        return f"{value:.1f}%" if value < 10 else f"{value:.0f}%"
    return f"{round(value):,} {unit}"


def resource_card(u) -> str:
    """One load figure: its chart over time, the latest reading, and the average (with the peak) over the last hour, 24
    hours and 3 days. A figure drawn as a share of a limit (sessions, throughput, connections per second) gives its
    amounts as well as percent. A period the logs hold less of says how much they hold.
    """

    def pct(value):
        return "<1%" if u.whole and value is not None and value < 1 else percent(value)

    def said(value, exact=None):
        """A value as '5.8 Mbps (0.5%)' for a figure with a limit, else as a percent."""
        if value is None:
            return "–"
        if not u.amounts:
            return pct(value)
        shown = exact if exact is not None else value / 100 * u.amounts[0]
        return f"{amount(shown, u.amounts[1])} ({pct(value)})"

    def row(latest, frames, label=None, latest_amount=None) -> str:
        cells = [f"<th>{e(label)}</th>"] if label else []
        cells.append(f"<td><b>{e(said(latest, latest_amount))}</b></td>")
        for name in FRAMES:
            found = (frames or {}).get(name)
            short = ""
            if found and found.get("hours", FRAME_HOURS[name]) < FRAME_HOURS[name] - 1:
                hours = found["hours"]
                held = f"{hours / 24:.1f} days" if hours >= 48 else f"{hours:g} h"
                short = f"<small>covers {held}</small>"
            cells.append(
                f"<td>{e(said(found['average'], found.get('average_amount')))}"
                f"<small>peak {e(said(found['peak'], found.get('peak_amount')))}</small>{short}</td>"
                if found
                else "<td>–</td>"
            )
        return f"<tr>{''.join(cells)}</tr>"

    titles = ("Latest", *FRAME_TITLES.values())
    if u.parts:  # several resources: one row each
        heads = "<th></th>" + "".join(f"<th>{e(t)}</th>" for t in titles)
        rows = "".join(row(p["latest"], p["frames"], p["name"]) for p in u.parts)
    else:
        heads = "".join(f"<th>{e(t)}</th>" for t in titles)
        rows = (
            row(u.now_pct, u.frames, latest_amount=u.now)
            if u.amounts
            else row(u.now, u.frames)
        )
    limit = (
        f"of {amount(u.amounts[0], u.amounts[1])}: {u.limit_text}"
        if u.amounts
        else u.limit_text
    )
    notes = "".join(
        f'<p class="tile-note">{e(n)}</p>'
        for n in (*u.facts, u.also, u.since_boot)
        if n
    )
    period = u.covers or u.period
    return (
        '<div class="card">'
        f'<div class="tile-head">{dot(u.status)}<b>{e(u.title)}</b></div>'
        + (
            u.chart
            or '<p class="tile-note">The tech support file holds no readings over time for this figure.</p>'
        )
        + f'<table class="frames"><tr>{heads}</tr>{rows}</table>'
        + f'<p class="tile-limit">{e(limit)}</p>'
        + notes
        + (f'<p class="tile-note">{e(period)}.</p>' if period else "")
        + (f'<p class="tile-note">{e(u.advice)}</p>' if u.advice else "")
        + "</div>"
    )


def utilization_tiles(analysis: Analysis) -> str:
    """The utilization figures at the top of a firewall's section of the report: sessions, throughput and connections per second, then the
    load of the processors and memory. Each is a card with a chart over time."""
    traffic = [
        resource_card(u) for u in analysis.utilization if u.key not in RESOURCE_KEYS
    ]
    cards = [resource_card(u) for u in analysis.utilization if u.key in RESOURCE_KEYS]
    return (
        f'<h2>Utilization</h2><div class="cards">{"".join(traffic)}</div>'
        if traffic
        else ""
    ) + (
        f'<h2>CPU and memory</h2><div class="cards">{"".join(cards)}</div>'
        if cards
        else ""
    )


def device_page(analysis: Analysis, generated: datetime.datetime) -> str:
    s = analysis.snapshot
    details = [
        ("Hostname", s.hostname),
        ("Panorama Model" if s.panorama else "Firewall Model", s.model),
        ("Serial Number", s.serial),
        ("IP Address", s.host),
        ("PAN-OS", s.sw_version),
        ("Data", source_text(analysis)),
    ]
    lines = "".join(
        f"<p><b>{e(name)}:</b> {e(str(value))}</p>" for name, value in details if value
    )
    categories: dict[str, list[Finding]] = {}
    for f in analysis.findings:
        categories.setdefault(f.category, []).append(f)
    used = {f.status for f in analysis.findings}
    legend = "".join(
        legend_item(status, analysis)
        for status in ("ok", "warning", "critical", "over", "unknown")
        if status in LEGEND or status in used
    )
    notes = "".join(f"<li>{e(n)}</li>" for n in analysis.notes)
    return (
        '<section class="page">'
        f'<div class="generated">Generated on: {e(generated.strftime("%m/%d/%Y"))}</div>'
        "<h1>Capacity Analysis Report</h1>"
        f"{lines}"
        f"{utilization_tiles(analysis)}"
        f'<p class="intro">{e(PANORAMA_INTRO if s.panorama else INTRO.format(categories=", ".join(categories)))}</p>'
        f'<ul class="legend">{legend}</ul>'
        + "".join(category_table(name, rows) for name, rows in categories.items())
        + (f'<ul class="notes">{notes}</ul>' if notes else "")
        + "</section>"
        + proof_page(analysis)
    )


# the widths of the summary's columns: hostname, model, serial, address, data, rows to look at, health, what to do
SUMMARY_COLUMNS = (
    "<colgroup>"
    + "".join(
        f'<col style="width:{w}%">' for w in (10, 7.5, 14.5, 13, 15, 5.5, 6, 28.5)
    )
    + "</colgroup>"
)


def next_step(analysis: Analysis) -> str:
    """What to do about a firewall, for the summary: nothing, or to look at the yellow and red items and, when the load of
    a processor or memory is high, that a Palo Alto Networks Support case may be needed before the upgrade.
    """
    high_load = [u for u in analysis.utilization if u.status in ELEVATED and u.advice]
    flagged = [u for u in analysis.utilization if u.status in ELEVATED] + [
        f for f in analysis.findings if f.status in ELEVATED
    ]
    if not flagged:
        return "Nothing to do."
    text = "See the yellow and red items on this report."
    if high_load:
        return (
            text
            + " A high CPU or memory figure may need a Palo Alto Networks Support (TAC) case for further "
            "investigation before you go ahead with the PAN-OS upgrade."
        )
    return text + " Review them before you go ahead with the PAN-OS upgrade."


def summary_page(analyses: list[Analysis], generated: datetime.datetime) -> str:
    rows = []
    for a in analyses:
        s = a.snapshot
        needing = a.counts["warning"] + a.counts["critical"] + a.counts["over"]
        needing += sum(1 for u in a.utilization if u.status in ELEVATED)
        status = {
            "critical": "critical",
            "attention": "warning",
            "unknown": "unknown",
        }.get(a.verdict, "ok")
        rows.append(
            f"<tr><td>{e(s.hostname or s.host or s.file or '')}</td><td>{e(s.model or '')}</td>"
            f"<td>{e(s.serial or '')}</td><td>{e(s.host or '')}</td><td>{e(source_text(a))}</td>"
            f'<td>{needing}</td><td class="health">{dot(status)}</td>'
            f'<td class="next">{e(next_step(a))}</td></tr>'
        )
    head = (
        "<tr><th>Hostname</th><th>Firewall Model</th><th>Serial Number</th><th>IP Address</th><th>Data</th>"
        "<th>Rows to look at</th><th>Health Status</th><th>What to do</th></tr>"
    )
    return (
        '<section class="page">'
        f'<div class="generated">Generated on: {e(generated.strftime("%m/%d/%Y"))}</div>'
        "<h1>Capacity Analysis Report</h1>"
        f'<table class="summary">{SUMMARY_COLUMNS}{head}{"".join(rows)}</table></section>'
    )


CSS = """
body { font-family: Helvetica, Arial, sans-serif; color: #333; margin: 0; background: #fff; }
.page { max-width: 900px; margin: 0 auto; padding: 40px 48px; position: relative; }
h1 { color: #b5341b; font-weight: 400; font-size: 34px; text-align: center; margin: 8px 0 30px; }
h2 { color: #b5341b; font-weight: 400; font-size: 24px; text-align: center; margin: 44px 0 20px; }
p { font-size: 18px; margin: 10px 0; }
.intro { color: #555; font-size: 17px; line-height: 1.45; margin: 26px 0; }
.generated { position: absolute; right: 48px; top: 40px; color: #777; font-size: 15px; }
.legend { list-style: none; padding: 0; margin: 30px 0 10px; color: #555; font-size: 17px; }
.legend li { margin: 12px 0; }
table { width: 100%; border-collapse: collapse; font-size: 16px; }
th { background: #b5341b; color: #fff; font-weight: 400; padding: 14px 10px; border: 1px solid #b5341b; }
td { text-align: center; padding: 11px 10px; border: 1px solid #ddd; }
tr:nth-child(even) td { background: #fafafa; }
.dot { display: inline-block; width: 20px; height: 20px; border-radius: 50%; vertical-align: middle; margin-right: 8px; }
.legend .dot { width: 22px; height: 22px; }
.ok { background: #28a745; } .warning { background: #f0ad4e; } .critical, .over { background: #dc3545; }
.unknown { background: #aaa; }
.health .dot { margin: 0 6px 0 0; }
.pct { color: #777; font-size: 13px; }
.note { color: #b5341b; cursor: help; }
.notes { color: #666; font-size: 14px; margin-top: 30px; }
.tile-head { font-size: 15px; margin-bottom: 8px; }
.tile-limit, .tile-note { font-size: 12px; color: #666; margin: 6px 0 0; }
.summary { table-layout: fixed; width: 100%; }
.summary td { overflow-wrap: anywhere; font-size: 13px; }
.summary td.next { text-align: left; font-size: 12.5px; }
.cards { display: grid; grid-template-columns: repeat(2, 1fr); gap: 14px; margin-bottom: 10px; }
.card { border: 1px solid #ddd; border-top: 4px solid #b5341b; padding: 12px 14px; font-size: 14px; }
.frames { width: 100%; font-size: 13px; margin-top: 6px; border-collapse: collapse; }
.frames th { background: none; color: #555; border: 0; padding: 3px 4px; text-align: right; font-weight: 600; }
.frames tr th:first-child:not(:only-child) { text-align: left; white-space: nowrap; }
.frames td { border: 0; border-top: 1px solid #eee; padding: 4px; text-align: right; background: none !important; }
.frames small { display: block; color: #888; font-size: 11px; }
.proof { max-width: 1250px; }
.proof h1 { font-size: 28px; }
.small { font-size: 14px; color: #555; }
.muted { color: #888; }
.proof-table { font-size: 12px; }
.proof-table th { padding: 8px 6px; font-size: 12px; }
.proof-table td { text-align: left; padding: 7px 6px; vertical-align: top; word-break: break-word; }
.proof-table td:nth-child(1) { min-width: 120px; word-break: normal; font-weight: 600; }
.proof-table td:nth-child(2), .proof-table td:nth-child(6) { white-space: nowrap; }
.proof-table td:nth-child(3), .proof-table td:nth-child(5) { overflow-wrap: anywhere; }
@media print {
  .page { page-break-after: always; padding: 24px 32px; }
  .page:last-child { page-break-after: auto; }
  tr { page-break-inside: avoid; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
"""


def render_report(
    analyses: list[Analysis], generated: datetime.datetime | None = None
) -> str:
    generated = generated or datetime.datetime.now()
    pages = [device_page(a, generated) for a in analyses]
    if len(analyses) > 1:
        pages.insert(0, summary_page(analyses, generated))
    title = "Capacity Analysis Report" + (
        f" - {analyses[0].snapshot.hostname}"
        if len(analyses) == 1 and analyses[0].snapshot.hostname
        else ""
    )
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{e(title)}</title><style>{CSS}</style></head><body>{''.join(pages)}</body></html>"
    )
