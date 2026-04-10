import os
from io import BytesIO
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT

# ── Colors ────────────────────────────────────────────────────────────────────
NAVY       = colors.HexColor("#1a365d")
RED        = colors.HexColor("#e53e3e")
GRAY       = colors.HexColor("#718096")
LIGHT_GRAY = colors.HexColor("#a0aec0")
WHITE      = colors.white
BLACK      = colors.HexColor("#2d3748")
ROW_ALT    = colors.HexColor("#f7fafc")
BORDER_CLR = colors.HexColor("#e2e8f0")

LOGO_PATH = os.path.join(os.path.dirname(__file__), "static", "VFB-Brand-1-300x121.png")

MARGIN    = 0.5 * inch
PAGE_W    = 8.5 * inch
CONTENT_W = PAGE_W - 2 * MARGIN          # 7.5 inches
LABEL_W   = 1.5 * inch
PLAN_W    = (CONTENT_W - LABEL_W) / 3    # 2.0 inches each


# ── Helpers ───────────────────────────────────────────────────────────────────

def _p(text, size=9, color=BLACK, bold=False, align=TA_LEFT, leading=None):
    fn = "Helvetica-Bold" if bold else "Helvetica"
    return Paragraph(text, ParagraphStyle(
        f"_p_{size}_{bold}_{id(color)}_{align}",
        fontSize=size,
        textColor=color,
        fontName=fn,
        alignment=align,
        leading=leading or max(size * 1.25, 9),
    ))


def _pill(content, width, border_color=NAVY, bg=WHITE, border_w=1.5):
    """Rounded-corner pill wrapping any flowable."""
    if isinstance(content, str):
        content = _p(content, 9, NAVY, bold=True, align=TA_CENTER)
    t = Table([[content]], colWidths=[width - 0.1 * inch])
    t.setStyle(TableStyle([
        ("BACKGROUND",     (0,0),(-1,-1), bg),
        ("BOX",            (0,0),(-1,-1), border_w, border_color),
        ("ROUNDEDCORNERS", (0,0),(-1,-1), [10, 10, 10, 10]),
        ("ALIGN",          (0,0),(-1,-1), "CENTER"),
        ("VALIGN",         (0,0),(-1,-1), "MIDDLE"),
        ("TOPPADDING",     (0,0),(-1,-1), 6),
        ("BOTTOMPADDING",  (0,0),(-1,-1), 6),
        ("LEFTPADDING",    (0,0),(-1,-1), 4),
        ("RIGHTPADDING",   (0,0),(-1,-1), 4),
    ]))
    return t


def _fmt(value):
    if value is None or str(value).strip() in ("", "N/A"):
        return "-"
    if isinstance(value, (int, float)):
        return f"${value:,.0f}"
    return str(value)


def _carrier_pill_color(issuer: str):
    issuer = issuer.lower()
    if "oscar" in issuer:
        return colors.HexColor("#e53e3e")
    if "ambetter" in issuer:
        return colors.HexColor("#38a169")
    return colors.HexColor("#2b6cb0")


# ── Header ────────────────────────────────────────────────────────────────────

def _build_header():
    logo_w, logo_h = 2.1 * inch, 0.84 * inch
    if os.path.exists(LOGO_PATH):
        logo_cell = Image(LOGO_PATH, width=logo_w, height=logo_h)
    else:
        logo_cell = _p("VFB", 22, NAVY, bold=True)

    title_block = Table([
        [_p("Cotação", 10, GRAY, bold=False, align=TA_RIGHT)],
        [_p("Planos de Saúde", 22, NAVY, bold=True, align=TA_RIGHT)],
    ], colWidths=[3.6 * inch])
    title_block.setStyle(TableStyle([
        ("ALIGN",         (0,0),(-1,-1), "RIGHT"),
        ("LEFTPADDING",   (0,0),(-1,-1), 0),
        ("RIGHTPADDING",  (0,0),(-1,-1), 0),
        ("TOPPADDING",    (0,0),(-1,-1), 0),
        ("BOTTOMPADDING", (0,0),(-1,-1), 0),
    ]))

    header = Table(
        [[logo_cell, title_block]],
        colWidths=[CONTENT_W - 3.6 * inch, 3.6 * inch],
    )
    header.setStyle(TableStyle([
        ("VALIGN",       (0,0),(-1,-1), "MIDDLE"),
        ("LEFTPADDING",  (0,0),(-1,-1), 0),
        ("RIGHTPADDING", (0,0),(-1,-1), 0),
        ("TOPPADDING",   (0,0),(-1,-1), 0),
        ("BOTTOMPADDING",(0,0),(-1,-1), 0),
    ]))
    return [header, Spacer(1, 0.18 * inch)]


# ── Comparison table ──────────────────────────────────────────────────────────

# (label_main, label_sub_or_None, plan_field_key)
_ROWS = [
    ("Type",                   None,          "plan_type"),
    ("Deductible",             "Health + RX", "deductible"),
    ("Deductible",             "Drug",        "drug_deductible"),
    ("PCP Visit",              None,          "primary_care"),
    ("Specialist Visit",       None,          "specialist"),
    ("UC - Visit",             None,          "urgent_care"),
    ("Out-of-Pocket",          None,          "max_out_of_pocket"),
    ("Diagnostic Test",        None,          "diagnostic_test"),
    ("Imaging Test",           None,          "imaging_test"),
    ("Emergency Room",         None,          "emergency_room"),
    ("Generic Drugs",          "Tier 1",      "generic_drugs"),
    ("Preferred Brand Drugs",  "Tier 2",      "preferred_brand_drugs"),
]


def _label_cell(main, sub):
    if sub:
        inner = Table([
            [_p(main,  8.5, WHITE, align=TA_CENTER)],
            [_p(f"({sub})", 7, LIGHT_GRAY, align=TA_CENTER)],
        ], colWidths=[LABEL_W - 0.08 * inch])
        inner.setStyle(TableStyle([
            ("LEFTPADDING",   (0,0),(-1,-1), 0),
            ("RIGHTPADDING",  (0,0),(-1,-1), 0),
            ("TOPPADDING",    (0,0),(-1,-1), 0),
            ("BOTTOMPADDING", (0,0),(-1,-1), 1),
        ]))
        return inner
    return _p(main, 8.5, WHITE, align=TA_CENTER)


def _build_comparison_table(display_plans):
    n_data = len(_ROWS)
    # Row indices:  0=pills, 1=navy header, 2..n_data+1=data, n_data+2=monthly
    PILL_ROW    = 0
    HEADER_ROW  = 1
    DATA_START  = 2
    DATA_END    = DATA_START + n_data - 1
    MONTHLY_ROW = DATA_END + 1
    N_ROWS      = MONTHLY_ROW + 1

    # ── Row 0: plan name pills ────────────────────────────────────────────────
    pill_row = [Spacer(1, 1)]
    for plan in display_plans:
        name = plan.get("name", "")
        if len(name) > 32:
            name = name[:30] + "…"
        pill_row.append(_pill(
            _p(name, 7, NAVY, bold=True, align=TA_CENTER, leading=9),
            PLAN_W,
            border_color=_carrier_pill_color(plan.get("issuer", "")),
        ))

    # ── Row 1: navy carrier header bar ───────────────────────────────────────
    header_row = [Spacer(1, 1)]
    for plan in display_plans:
        issuer = plan.get("issuer", "").lower()
        if "oscar" in issuer:          label = "OSCAR"
        elif "ambetter" in issuer:     label = "AMBETTER"
        elif "florida blue" in issuer: label = "FLORIDA BLUE"
        else:                          label = plan.get("issuer", "")[:14].upper()
        header_row.append(_p(label, 9, WHITE, bold=True, align=TA_CENTER))

    # ── Rows 2–13: data rows ─────────────────────────────────────────────────
    data_rows = []
    for (main, sub, key) in _ROWS:
        row = [_label_cell(main, sub)]
        for plan in display_plans:
            row.append(_p(_fmt(plan.get(key)), 9, BLACK, align=TA_CENTER))
        data_rows.append(row)

    # ── Last row: monthly premiums ────────────────────────────────────────────
    monthly_row = [Spacer(1, 1)]
    for plan in display_plans:
        premium = plan.get("monthly_cost", 0)
        amt     = "$0 / mo" if premium == 0 else f"${premium:,.2f} / mo"
        clr     = colors.HexColor("#276749") if premium == 0 else NAVY
        monthly_row.append(_pill(
            _p(f"MONTHLY\n{amt}", 8, clr, bold=True, align=TA_CENTER, leading=11),
            PLAN_W, border_color=NAVY,
        ))

    table_data = [pill_row, header_row] + data_rows + [monthly_row]
    col_widths  = [LABEL_W, PLAN_W, PLAN_W, PLAN_W]

    style = [
        # Global defaults
        ("ALIGN",         (0,0),(-1,-1), "CENTER"),
        ("VALIGN",        (0,0),(-1,-1), "MIDDLE"),
        ("TOPPADDING",    (0,0),(-1,-1), 5),
        ("BOTTOMPADDING", (0,0),(-1,-1), 5),
        ("LEFTPADDING",   (0,0),(-1,-1), 4),
        ("RIGHTPADDING",  (0,0),(-1,-1), 4),

        # Pills row — no bg, extra bottom space
        ("TOPPADDING",    (0,0),(-1,0), 0),
        ("BOTTOMPADDING", (0,0),(-1,0), 5),

        # Navy header bar
        ("BACKGROUND",    (0, HEADER_ROW),  (-1, HEADER_ROW),  NAVY),
        ("TOPPADDING",    (0, HEADER_ROW),  (-1, HEADER_ROW),  7),
        ("BOTTOMPADDING", (0, HEADER_ROW),  (-1, HEADER_ROW),  7),

        # Label column (navy bg for data rows only)
        ("BACKGROUND",    (0, DATA_START),  (0, DATA_END),     NAVY),

        # Horizontal dividers between data rows
        ("LINEBELOW",     (0, HEADER_ROW),  (-1, DATA_END),    0.5, BORDER_CLR),

        # Outer box around header + data rows
        ("BOX",           (0, HEADER_ROW),  (-1, DATA_END),    1,   BORDER_CLR),

        # Monthly row spacing
        ("TOPPADDING",    (0, MONTHLY_ROW), (-1, MONTHLY_ROW), 7),
    ]

    # Alternating bg on data rows (plan cols only)
    for r in range(DATA_START, DATA_END + 1):
        bg = ROW_ALT if (r % 2 == 0) else WHITE
        style.append(("BACKGROUND", (1, r), (3, r), bg))

    t = Table(table_data, colWidths=col_widths)
    t.setStyle(TableStyle(style))
    return t


# ── Suas Informações ──────────────────────────────────────────────────────────

def _info_box(label, value):
    inner = Table([
        [_p(label, 7.5, GRAY, align=TA_CENTER)],
        [_p(value, 10, RED, bold=True, align=TA_CENTER)],
    ], colWidths=[1.55 * inch])
    inner.setStyle(TableStyle([
        ("LEFTPADDING",   (0,0),(-1,-1), 0),
        ("RIGHTPADDING",  (0,0),(-1,-1), 0),
        ("TOPPADDING",    (0,0),(-1,-1), 0),
        ("BOTTOMPADDING", (0,0),(-1,-1), 0),
    ]))
    box = Table([[inner]], colWidths=[1.65 * inch])
    box.setStyle(TableStyle([
        ("BOX",            (0,0),(-1,-1), 1.5, RED),
        ("ROUNDEDCORNERS", (0,0),(-1,-1), [10, 10, 10, 10]),
        ("TOPPADDING",     (0,0),(-1,-1), 9),
        ("BOTTOMPADDING",  (0,0),(-1,-1), 9),
        ("LEFTPADDING",    (0,0),(-1,-1), 6),
        ("RIGHTPADDING",   (0,0),(-1,-1), 6),
        ("ALIGN",          (0,0),(-1,-1), "CENTER"),
        ("VALIGN",         (0,0),(-1,-1), "MIDDLE"),
    ]))
    return box


def _build_info_section(client_info, display_plans):
    ptc = 0.0
    if display_plans:
        p   = display_plans[0]
        ptc = max(0.0, (p.get("full_premium") or 0) - (p.get("monthly_cost") or 0))

    income    = f"${int(client_info.get('income', 0)):,}" if client_info.get("income") else "-"
    household = str(client_info.get("household", 1))
    zipcode   = str(client_info.get("zip", "-"))
    ptc_str   = f"${ptc:,.2f}"

    fields = [
        ("INCOME",             income),
        ("HOUSEHOLD",          household),
        ("ZIP CODE",           zipcode),
        ("PREMIUM TAX CREDIT", ptc_str),
    ]

    boxes = Table(
        [[_info_box(lbl, val) for lbl, val in fields]],
        colWidths=[CONTENT_W / 4] * 4,
    )
    boxes.setStyle(TableStyle([
        ("ALIGN",        (0,0),(-1,-1), "CENTER"),
        ("VALIGN",       (0,0),(-1,-1), "MIDDLE"),
        ("LEFTPADDING",  (0,0),(-1,-1), 5),
        ("RIGHTPADDING", (0,0),(-1,-1), 5),
    ]))

    return [
        Spacer(1, 0.22 * inch),
        _p("Suas Informações", 16, NAVY, bold=True, align=TA_CENTER),
        Spacer(1, 0.12 * inch),
        boxes,
    ]


# ── Bottom info boxes ─────────────────────────────────────────────────────────

_BOTTOM_INFO = [
    ("Premium Tax Credit",
     "É o desconto do governo que ajuda a pagar o seguro-saúde. O valor depende da "
     "renda e reduz a mensalidade do plano."),
    ("Marketplace",
     "É o site oficial do governo onde o cliente contrata o plano de saúde do "
     "Obamacare (Affordable Care Act). Ele informa renda e dados da família para "
     "encontrar o plano ideal."),
    ("Formulário 1095-A",
     "Documento enviado pelo Marketplace no fim do ano. Serve para efetuar o "
     "imposto e confirmar o desconto recebido."),
]

CARD_W = CONTENT_W / 3 - 0.08 * inch


def _bottom_card(title, body):
    inner = Table([
        [_p(f"<b>{title}</b>", 9, WHITE, bold=True)],
        [Spacer(1, 3)],
        [_p(body, 7.5, WHITE, leading=10)],
    ], colWidths=[CARD_W - 0.2 * inch])
    inner.setStyle(TableStyle([
        ("LEFTPADDING",   (0,0),(-1,-1), 0),
        ("RIGHTPADDING",  (0,0),(-1,-1), 0),
        ("TOPPADDING",    (0,0),(-1,-1), 0),
        ("BOTTOMPADDING", (0,0),(-1,-1), 0),
    ]))
    card = Table([[inner]], colWidths=[CARD_W])
    card.setStyle(TableStyle([
        ("BACKGROUND",     (0,0),(-1,-1), NAVY),
        ("ROUNDEDCORNERS", (0,0),(-1,-1), [8, 8, 8, 8]),
        ("TOPPADDING",     (0,0),(-1,-1), 10),
        ("BOTTOMPADDING",  (0,0),(-1,-1), 10),
        ("LEFTPADDING",    (0,0),(-1,-1), 10),
        ("RIGHTPADDING",   (0,0),(-1,-1), 10),
    ]))
    return card


def _build_bottom_boxes():
    row = Table(
        [[_bottom_card(t, b) for t, b in _BOTTOM_INFO]],
        colWidths=[CONTENT_W / 3] * 3,
    )
    row.setStyle(TableStyle([
        ("ALIGN",        (0,0),(-1,-1), "CENTER"),
        ("VALIGN",       (0,0),(-1,-1), "TOP"),
        ("LEFTPADDING",  (0,0),(-1,-1), 4),
        ("RIGHTPADDING", (0,0),(-1,-1), 4),
    ]))
    return [Spacer(1, 0.2 * inch), row]


# ── Public entry point ────────────────────────────────────────────────────────

def generate_quote_pdf(carriers, client_info=None, selected_plan=None, selected_plans=None):
    """
    Generate a VFB-branded comparison PDF.

    carriers       — list from search_plans: [{"carrier": "Oscar", "plans": [...]}, ...]
    client_info    — dict: {name, zip, age, income, household}
    selected_plan  — single plan dict (optional)
    selected_plans — list of plan dicts (optional, one per carrier)
    """
    # Collect selected IDs
    selected_ids = set()
    if selected_plan:
        selected_ids.add(selected_plan.get("id"))
    if selected_plans:
        for sp in selected_plans:
            if sp:
                selected_ids.add(sp.get("id"))

    # One display plan per carrier (the selected one, or first)
    display_plans = []
    for carrier_data in carriers:
        plans  = carrier_data["plans"]
        chosen = next((p for p in plans if p.get("id") in selected_ids), None)
        display_plans.append(chosen or plans[0])

    info = client_info or {}
    buf  = BytesIO()
    doc  = SimpleDocTemplate(
        buf, pagesize=letter,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=0.45 * inch, bottomMargin=0.45 * inch,
    )

    story = []
    story.extend(_build_header())
    story.append(_build_comparison_table(display_plans))
    story.extend(_build_info_section(info, display_plans))
    story.extend(_build_bottom_boxes())

    doc.build(story)
    return buf.getvalue()
