from __future__ import annotations

from dataclasses import dataclass
import textwrap
from typing import Any


PAGE_WIDTH = 595.28
PAGE_HEIGHT = 841.89
MARGIN_LEFT = 50
MARGIN_RIGHT = 50
MARGIN_TOP = 50
MARGIN_BOTTOM = 50


FONT_RESOURCES = {
    "regular": ("F1", "Helvetica"),
    "bold": ("F2", "Helvetica-Bold"),
    "mono": ("F3", "Courier"),
    "mono_bold": ("F4", "Courier-Bold"),
}


@dataclass
class PDFLine:
    text: str
    font: str = "regular"
    font_size: float = 11
    indent: float = 0
    line_height: float = 16


@dataclass
class PositionedLine:
    text: str
    font: str
    font_size: float
    x: float
    y: float


def _escape_pdf_text(text: str) -> str:
    sanitized = (
        (text or "")
        .replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )
    return sanitized.encode("latin-1", "replace").decode("latin-1")


def _font_char_factor(font: str) -> float:
    return 0.60 if font.startswith("mono") else 0.52


def _wrap_text(text: str, font: str, font_size: float, indent: float = 0) -> list[str]:
    raw_text = " ".join((text or "").split())
    if not raw_text:
        return [""]

    usable_width = PAGE_WIDTH - MARGIN_LEFT - MARGIN_RIGHT - indent
    max_chars = max(20, int(usable_width / (font_size * _font_char_factor(font))))
    return textwrap.wrap(
        raw_text,
        width=max_chars,
        break_long_words=False,
        break_on_hyphens=False,
    ) or [raw_text]


def _append_wrapped(
    lines: list[PDFLine],
    text: str,
    *,
    font: str = "regular",
    font_size: float = 11,
    indent: float = 0,
    line_height: float | None = None,
    spacing_after: float = 0,
) -> None:
    effective_height = line_height or (font_size * 1.35)
    for item in _wrap_text(text, font, font_size, indent):
        lines.append(
            PDFLine(
                text=item,
                font=font,
                font_size=font_size,
                indent=indent,
                line_height=effective_height,
            )
        )
    if spacing_after > 0:
        lines.append(PDFLine(text="", line_height=spacing_after))


def _append_blank(lines: list[PDFLine], height: float = 10) -> None:
    lines.append(PDFLine(text="", line_height=height))


def _fit_cell(value: Any, width: int) -> str:
    text = str(value or "")
    if len(text) <= width:
        return text.ljust(width)
    if width <= 3:
        return text[:width]
    return f"{text[:width - 3]}...".ljust(width)


def _append_table(
    lines: list[PDFLine],
    headers: list[str],
    rows: list[list[Any]],
    widths: list[int],
) -> None:
    header = " | ".join(_fit_cell(value, width) for value, width in zip(headers, widths))
    separator = "-+-".join("-" * width for width in widths)
    _append_wrapped(
        lines,
        header,
        font="mono_bold",
        font_size=9,
        line_height=12,
    )
    _append_wrapped(
        lines,
        separator,
        font="mono",
        font_size=9,
        line_height=12,
    )
    for row in rows:
        content = " | ".join(_fit_cell(value, width) for value, width in zip(row, widths))
        _append_wrapped(
            lines,
            content,
            font="mono",
            font_size=9,
            line_height=12,
        )
    _append_blank(lines, 8)


def _append_financial_rows(lines: list[PDFLine], rows: list[dict[str, Any]]) -> None:
    for row in rows:
        amount = row.get("amount") or ""
        if row.get("negative") and amount:
            amount = f"-{amount}"
        content = f"{row.get('label', ''):<64} {amount:>22}"
        _append_wrapped(
            lines,
            content,
            font="mono_bold" if row.get("emphasis") in {"medium", "strong"} else "mono",
            font_size=9,
            line_height=12,
        )
        for breakdown in row.get("breakdown") or []:
            detail = f"  - {breakdown.get('label', '')}: {breakdown.get('amount', '')}"
            _append_wrapped(
                lines,
                detail,
                font="regular",
                font_size=9,
                indent=12,
                line_height=11,
            )
        if row.get("breakdown"):
            _append_blank(lines, 4)


def _build_lines(proposal: dict[str, Any]) -> list[PDFLine]:
    lines: list[PDFLine] = []

    _append_wrapped(lines, proposal.get("title", "FINANCIAL PROPOSAL"), font="bold", font_size=18, line_height=24)
    _append_wrapped(lines, proposal.get("year", ""), font="regular", font_size=12, line_height=16)
    _append_wrapped(
        lines,
        f"Proposal Date: {proposal.get('proposal_date', '')}",
        font="regular",
        font_size=11,
        line_height=14,
        spacing_after=10,
    )

    general = proposal.get("general_information") or {}
    _append_wrapped(lines, "1. General Information", font="bold", font_size=14, line_height=18, spacing_after=4)
    _append_wrapped(lines, f"Client Name: {general.get('client_name', '')}", font_size=11, line_height=14)
    _append_wrapped(
        lines,
        f"Number of Members Covered: {general.get('members_covered', 0)}",
        font_size=11,
        line_height=14,
    )
    _append_wrapped(
        lines,
        f"Number of Dependents Covered: {general.get('dependents_covered', 0)}",
        font_size=11,
        line_height=14,
        spacing_after=10,
    )

    _append_wrapped(lines, "2. Coverage Details", font="bold", font_size=14, line_height=18, spacing_after=4)
    for section in proposal.get("coverage_details") or []:
        _append_wrapped(lines, str(section.get("category", "")), font="bold", font_size=12, line_height=16)
        _append_wrapped(lines, str(section.get("copay_text", "")), font_size=11, line_height=14)
        _append_wrapped(
            lines,
            f"Service Providers: {', '.join(section.get('service_providers') or [])}",
            font_size=11,
            line_height=14,
            spacing_after=4,
        )

        insured_benefits = section.get("insured_benefits") or []
        if insured_benefits:
            _append_wrapped(lines, "Insured Benefits", font="bold", font_size=11, line_height=14, spacing_after=2)
            _append_table(
                lines,
                ["Benefit", "Funding Arrangement", "Limits"],
                [
                    [
                        item.get("benefit", ""),
                        item.get("funding_arrangement", ""),
                        item.get("limit", ""),
                    ]
                    for item in insured_benefits
                ],
                [18, 22, 28],
            )

        fund_managed_benefits = section.get("fund_managed_benefits") or []
        if fund_managed_benefits:
            _append_wrapped(lines, "Fund Managed Benefits", font="bold", font_size=11, line_height=14, spacing_after=2)
            _append_table(
                lines,
                ["Benefit", "Funding Arrangement", "Limits", "Fund Amount"],
                [
                    [
                        item.get("benefit", ""),
                        item.get("funding_arrangement", ""),
                        item.get("limit", ""),
                        item.get("fund_amount", ""),
                    ]
                    for item in fund_managed_benefits
                ],
                [14, 18, 24, 16],
            )

        xol_items = section.get("xol_items") or []
        if xol_items:
            _append_wrapped(lines, "Excess of Loss (XOL)", font="bold", font_size=11, line_height=14, spacing_after=2)
            _append_table(
                lines,
                ["Benefit", "Scheme", "XOL Premium"],
                [
                    [item.get("benefit", ""), item.get("scheme", ""), item.get("premium", "")]
                    for item in xol_items
                ],
                [18, 18, 24],
            )
            _append_wrapped(
                lines,
                f"Total XOL for {section.get('category', '')}: {section.get('xol_total', '')}",
                font="bold",
                font_size=10,
                line_height=12,
                spacing_after=6,
            )

        _append_blank(lines, 8)

    for index, schedule in enumerate(proposal.get("payment_schedule") or [], start=1):
        _append_wrapped(lines, schedule.get("title", ""), font="bold", font_size=14, line_height=18, spacing_after=4)
        _append_table(
            lines,
            ["Fund Amount", "Payment Terms"],
            [[schedule.get("amount", ""), schedule.get("payment_terms", "")]],
            [18, 54],
        )
        _append_blank(lines, 4)

    summary = proposal.get("financial_summary") or {}
    _append_wrapped(lines, "4. Financial Summary", font="bold", font_size=14, line_height=18, spacing_after=4)
    _append_wrapped(lines, summary.get("insured_title", ""), font="bold", font_size=12, line_height=16, spacing_after=2)
    _append_financial_rows(lines, summary.get("insured_rows") or [])
    _append_blank(lines, 6)
    _append_wrapped(lines, summary.get("fund_managed_title", ""), font="bold", font_size=12, line_height=16, spacing_after=2)
    _append_financial_rows(lines, summary.get("fund_managed_rows") or [])
    grand_total = summary.get("grand_total") or {}
    _append_blank(lines, 6)
    _append_wrapped(
        lines,
        f"{grand_total.get('total_payable_label', '')}: {grand_total.get('total_payable_amount', '')}",
        font="bold",
        font_size=11,
        line_height=14,
    )
    _append_wrapped(
        lines,
        f"{grand_total.get('stamp_duty_label', '')}: {grand_total.get('stamp_duty_amount', '')}",
        font_size=11,
        line_height=14,
    )
    _append_wrapped(
        lines,
        f"{grand_total.get('grand_total_label', '')}: {grand_total.get('grand_total_amount', '')}",
        font="bold",
        font_size=12,
        line_height=16,
        spacing_after=10,
    )

    _append_wrapped(lines, "4. Terms & Conditions", font="bold", font_size=14, line_height=18, spacing_after=4)
    for item in proposal.get("terms_and_conditions") or []:
        _append_wrapped(lines, f"- {item}", font_size=11, line_height=14)
    _append_blank(lines, 8)

    _append_wrapped(lines, proposal.get("closing_note", ""), font_size=11, line_height=14, spacing_after=6)
    prepared_by = proposal.get("prepared_by") or {}
    _append_wrapped(lines, "Prepared by:", font="bold", font_size=11, line_height=14)
    _append_wrapped(lines, prepared_by.get("position", ""), font_size=11, line_height=14)
    _append_wrapped(lines, prepared_by.get("company", ""), font_size=11, line_height=14)
    _append_wrapped(lines, prepared_by.get("phone", ""), font_size=11, line_height=14)

    return lines


def _paginate(lines: list[PDFLine]) -> list[list[PositionedLine]]:
    pages: list[list[PositionedLine]] = [[]]
    y_position = PAGE_HEIGHT - MARGIN_TOP

    for line in lines:
        if y_position - line.line_height < MARGIN_BOTTOM:
            pages.append([])
            y_position = PAGE_HEIGHT - MARGIN_TOP

        y_position -= line.line_height
        if not line.text:
            continue

        pages[-1].append(
            PositionedLine(
                text=line.text,
                font=line.font,
                font_size=line.font_size,
                x=MARGIN_LEFT + line.indent,
                y=y_position,
            )
        )

    return pages


def _build_content_stream(lines: list[PositionedLine]) -> bytes:
    commands: list[str] = []
    for line in lines:
        font_key = FONT_RESOURCES.get(line.font, FONT_RESOURCES["regular"])[0]
        commands.extend(
            [
                "BT",
                f"/{font_key} {line.font_size:.2f} Tf",
                f"1 0 0 1 {line.x:.2f} {line.y:.2f} Tm",
                f"({_escape_pdf_text(line.text)}) Tj",
                "ET",
            ]
        )
    return "\n".join(commands).encode("latin-1", "replace")


def _serialize_pdf(page_streams: list[bytes]) -> bytes:
    objects: dict[int, bytes] = {}
    next_id = 1

    def reserve_id() -> int:
        nonlocal next_id
        object_id = next_id
        next_id += 1
        return object_id

    def set_object(object_id: int, content: str | bytes) -> None:
        if isinstance(content, str):
            objects[object_id] = content.encode("latin-1", "replace")
        else:
            objects[object_id] = content

    catalog_id = reserve_id()
    pages_id = reserve_id()
    font_ids = {name: reserve_id() for name in FONT_RESOURCES}

    for name, object_id in font_ids.items():
        _, base_font = FONT_RESOURCES[name]
        set_object(
            object_id,
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{base_font} >>",
        )

    page_ids: list[int] = []
    content_ids: list[int] = []

    for stream in page_streams:
        content_id = reserve_id()
        content_ids.append(content_id)
        set_object(
            content_id,
            b"<< /Length "
            + str(len(stream)).encode("ascii")
            + b" >>\nstream\n"
            + stream
            + b"\nendstream",
        )

        page_id = reserve_id()
        page_ids.append(page_id)

    font_resources = " ".join(
        f"/{resource_key} {font_ids[name]} 0 R"
        for name, (resource_key, _) in FONT_RESOURCES.items()
    )

    for page_id, content_id in zip(page_ids, content_ids):
        set_object(
            page_id,
            (
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 {PAGE_WIDTH:.2f} {PAGE_HEIGHT:.2f}] "
                f"/Resources << /ProcSet [/PDF /Text] /Font << {font_resources} >> >> "
                f"/Contents {content_id} 0 R >>"
            ),
        )

    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    set_object(
        pages_id,
        f"<< /Type /Pages /Count {len(page_ids)} /Kids [ {kids} ] >>",
    )
    set_object(catalog_id, f"<< /Type /Catalog /Pages {pages_id} 0 R >>")

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]

    for object_id in range(1, next_id):
        offsets.append(len(output))
        output.extend(f"{object_id} 0 obj\n".encode("ascii"))
        output.extend(objects[object_id])
        output.extend(b"\nendobj\n")

    xref_offset = len(output)
    output.extend(f"xref\n0 {next_id}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for object_id in range(1, next_id):
        output.extend(f"{offsets[object_id]:010d} 00000 n \n".encode("ascii"))

    output.extend(
        (
            f"trailer\n<< /Size {next_id} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF"
        ).encode("ascii")
    )
    return bytes(output)


def generate_financial_proposal_pdf(proposal: dict[str, Any]) -> bytes:
    lines = _build_lines(proposal)
    pages = _paginate(lines)
    page_streams = [_build_content_stream(page) for page in pages]
    return _serialize_pdf(page_streams)
