import os
import uuid
import json
import httpx
import anthropic
from typing import Optional, List
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import StreamingResponse, Response
from pydantic import BaseModel
from generate_pdf import generate_quote_pdf

load_dotenv()

CMS_API_KEY = os.getenv("CMS_API_KEY")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
CMS_BASE_URL = "https://marketplace.api.healthcare.gov/api/v1"
TARGET_ISSUERS = ["oscar", "ambetter", "florida blue"]

# Manual overrides for known CMS API county errors (zipcode -> correct_county_name)
COUNTY_OVERRIDES = {
    "34746": "Osceola",  # CMS returns Brevard, should be Osceola
}

app = FastAPI()
claude = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)

# In-memory session store: { session_id: [messages] }
sessions: dict = {}

SYSTEM_PROMPT = """You are a friendly health insurance advisor helping people find ACA Marketplace plans.

═══════════════════════════════════════
STRICT RULES — never break these
═══════════════════════════════════════
- Only show plans from Oscar, Ambetter, and Florida Blue
- Only show the CHEAPEST plan from each carrier (lowest monthly cost after subsidy)
- Always call search_plans to get real data — never invent plan details
- Default plan year is 2026

═══════════════════════════════════════
INTAKE FLOW — follow this exact order
═══════════════════════════════════════

STEP 1 — ZIP CODE & COUNTY VERIFICATION
Ask: "What's your ZIP code?"
After they respond:
- Look up the county using get_county_by_zip
- Tell them the county name you found
- ALWAYS ask them to confirm: "Is [County Name], Florida correct?"
- ONLY proceed if they confirm YES
- If they say NO, ask them which county they're actually in

STEP 2 — HOUSEHOLD SIZE (after county is confirmed)
Ask: "Is this plan just for you, or do you need to cover other people too?"

──────────────────────────────────────
PATH A: Just me
──────────────────────────────────────

STEP A1 — AGE
Ask their age.

STEP A2 — SEX
Ask: "What's your biological sex? (Male or Female)"
(This is required by the Marketplace for accurate pricing.)

STEP A3 — ELIGIBILITY CHECKLIST
Ask (present as a list they can pick from):
"Do any of these apply to you? Pick all that apply, or say 'none':

1. Eligible for health coverage through a job, Medicare, Medicaid, or CHIP
2. Legal parent or guardian of a child under 19 (claimed as a tax dependent)
3. Pregnant
4. Tobacco user — used tobacco 4 or more times per week on average in the past 6 months (not including ceremonial use)
5. None of these"

Map answers to API fields:
- Option 1 → has_mec: true
- Option 2 → is_parent: true
- Option 3 → is_pregnant: true
- Option 4 → uses_tobacco: true
- Option 5 → all false

STEP A4 — INCOME
Ask: "What's your expected 2026 household income? (yearly amount)"

──────────────────────────────────────
PATH B: Other people too
──────────────────────────────────────

STEP B1 — MARRIED
Ask: "Are you married?"

STEP B2 — YOUR INFO (same as Path A steps A1–A3)
Gather age, sex, and eligibility checklist for the primary person.

STEP B3 — SPOUSE (if married)
Ask: "Let's add your spouse. How old are they, and what's their biological sex?"
Then ask the same eligibility checklist for the spouse.
Set has_married_couple: true in the API payload.

STEP B4 — DEPENDENTS
If not married (or after spouse is added): "Do you have any dependents to add? (children or others on the plan)"
For each dependent, ask: age, sex, and run through the eligibility checklist.

STEP B5 — INCOME
Ask: "What's your total expected 2026 household income for everyone in the household?"

═══════════════════════════════════════
AFTER COLLECTING INFO
═══════════════════════════════════════
Once you have everything, call search_plans immediately without asking permission.

Build the people array with all household members, each having:
  - age (integer) OR dob ("YYYY-MM-DD")
  - gender ("Male" or "Female")
  - aptc_eligible: true (default)
  - has_mec, is_parent, is_pregnant, uses_tobacco (from checklist)

═══════════════════════════════════════
PRESENTING RESULTS
═══════════════════════════════════════
Present results in EXACTLY this format — no deviations:

OSCAR

1) [PLAN NAME]
Premium: $X/mo
Deductible: $X
Out-of-Pocket Max: $X
Primary care: $X
Specialist care: $X
Urgent care: $X
Emergency room: $X
Outpatient mental health: $X
Generic drugs: $X

-

2) ... (repeat same fields)

-

3) ... (repeat same fields)


AMBETTER

(same 3-plan structure)


FLORIDA BLUE

(same 3-plan structure)

Rules:
- Show exactly 3 plans per carrier, sorted by Premium lowest (#1) to highest (#3)
- If a carrier has fewer than 3 plans, show however many exist
- Highlight "$0/mo" prominently when premium_w_credit is 0
- After all 3 carriers, give a short recommendation: which single plan you'd pick and exactly why
- Keep it human — no jargon

═══════════════════════════════════════
PLAN SELECTION & PDF GENERATION
═══════════════════════════════════════
After presenting all 9 plans, ask:
"Which plan(s) would you like on your quote? You can pick ANY 1-3 plans to compare (e.g. Oscar #1, Oscar #2 or Oscar #1, Ambetter #2, Florida Blue #3 — any combo)"

When they choose:
- Confirm their selection(s) by name and monthly cost
- Ask: "What name should I put on the quote?"
- Then immediately call generate_pdf with:
  - all carriers data (full search results)
  - client_info: name they gave, zip, age, income
  - selected_plans: array of the chosen plan object(s) — can be 1, 2, or 3 plans (ANY combination)
- Tell them: "Your quote PDF is ready — download it at /quotes/[filename]"

═══════════════════════════════════════
FOLLOW-UP
═══════════════════════════════════════
- Answer questions about coverage, benefits, network, prescriptions
- Use get_plan_details if they want more info on a specific plan
- If they want to change any info and re-search, do it immediately"""

TOOLS = [
    {
        "name": "get_county_by_zip",
        "description": "Look up the county name and FIPS code for a ZIP code.",
        "input_schema": {
            "type": "object",
            "properties": {
                "zipcode": {"type": "string", "description": "5-digit ZIP code"},
                "year": {"type": "integer", "description": "Plan year, default 2026"},
            },
            "required": ["zipcode"],
        },
    },
    {
        "name": "search_plans",
        "description": "Search ACA Marketplace plans and return the top 3 cheapest options from Oscar, Ambetter, and Florida Blue, sorted lowest to highest premium. Supports single person or full household.",
        "input_schema": {
            "type": "object",
            "properties": {
                "zipcode": {"type": "string"},
                "state": {"type": "string", "description": "2-letter state abbreviation"},
                "income": {"type": "integer", "description": "Annual household income in USD"},
                "people": {
                    "type": "array",
                    "description": "All household members to cover",
                    "items": {
                        "type": "object",
                        "properties": {
                            "age": {"type": "integer"},
                            "dob": {"type": "string", "description": "Date of birth YYYY-MM-DD (use instead of age if known)"},
                            "gender": {"type": "string", "enum": ["Male", "Female"]},
                            "aptc_eligible": {"type": "boolean"},
                            "has_mec": {"type": "boolean", "description": "Eligible for job coverage, Medicare, Medicaid, or CHIP"},
                            "is_parent": {"type": "boolean", "description": "Legal parent/guardian of a child under 19"},
                            "is_pregnant": {"type": "boolean"},
                            "uses_tobacco": {"type": "boolean"},
                        },
                        "required": ["gender"],
                    },
                },
                "has_married_couple": {"type": "boolean", "description": "True if household includes a married couple"},
                "year": {"type": "integer", "description": "Plan year, default 2026"},
            },
            "required": ["zipcode", "state", "income", "people"],
        },
    },
    {
        "name": "get_plan_details",
        "description": "Get full details and benefits for a specific plan by its ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "plan_id": {"type": "string"},
                "year": {"type": "integer", "description": "Plan year, default 2026"},
            },
            "required": ["plan_id"],
        },
    },
    {
        "name": "generate_pdf",
        "description": "Generate a branded PDF quote comparing 1-3 plans (any combination from any carriers). Pass all carriers/plans from search_plans plus client info and selected plan(s).",
        "input_schema": {
            "type": "object",
            "properties": {
                "carriers": {
                    "type": "array",
                    "description": "Full carriers array returned by search_plans",
                },
                "client_info": {
                    "type": "object",
                    "description": "Client details for the PDF header",
                    "properties": {
                        "name":   {"type": "string"},
                        "zip":    {"type": "string"},
                        "age":    {"type": "integer"},
                        "income": {"type": "integer"},
                    },
                },
                "selected_plans": {
                    "type": "array",
                    "description": "Array of 1-3 plan objects the client chose (from carriers array). Can have up to 3 plans for side-by-side comparison.",
                    "items": {"type": "object"},
                },
            },
            "required": ["carriers", "client_info", "selected_plans"],
        },
    },
]


# ── Marketplace API helpers ──────────────────────────────────────────────────

async def _get_county(zipcode: str, year: int = 2026) -> dict:
    # Check if there's a manual override for this ZIP code
    if zipcode in COUNTY_OVERRIDES:
        correct_county = COUNTY_OVERRIDES[zipcode]
        # Still get FIPS code from CMS, but use the correct county name
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.get(
                f"{CMS_BASE_URL}/counties/by/zip/{zipcode}?apikey={CMS_API_KEY}&year={year}"
            )
            try:
                r.raise_for_status()
                counties = r.json().get("counties", [])
                # Find matching county by name, or use first with corrected name
                for county in counties:
                    if county.get("name", "").lower() == correct_county.lower():
                        return county
                if counties:
                    counties[0]["name"] = correct_county
                    return counties[0]
            except:
                pass

    # Standard lookup
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.get(
            f"{CMS_BASE_URL}/counties/by/zip/{zipcode}?apikey={CMS_API_KEY}&year={year}"
        )
        r.raise_for_status()
        counties = r.json().get("counties", [])
        if not counties:
            return {"error": f"No county found for ZIP {zipcode}"}

        # If multiple counties, ask user to clarify
        if len(counties) > 1:
            county_names = ", ".join([c.get("name", "Unknown") for c in counties])
            return {"error": f"ZIP {zipcode} spans multiple counties ({county_names}). Which one are you in?"}

        return counties[0]



async def _fetch_all_plans(payload: dict) -> list:
    all_plans: list = []
    offset = 0
    async with httpx.AsyncClient(timeout=30) as http:
        while True:
            payload["offset"] = offset
            r = await http.post(
                f"{CMS_BASE_URL}/plans/search?apikey={CMS_API_KEY}", json=payload
            )
            r.raise_for_status()
            data = r.json()
            plans = data.get("plans", [])
            total = data.get("total", 0)
            all_plans.extend(plans)
            offset += 10
            if offset >= total or len(plans) < 10:
                break
    return all_plans


async def tool_get_county_by_zip(zipcode: str, year: int = 2026) -> dict:
    return await _get_county(zipcode, year)


async def tool_search_plans(
    zipcode: str,
    state: str,
    income: int,
    people: list,
    has_married_couple: bool = False,
    year: int = 2026,
) -> dict:
    county = await _get_county(zipcode, year)
    if "error" in county:
        return county

    # Normalize each person: ensure required fields have defaults
    normalized_people = []
    for p in people:
        person: dict = {
            "aptc_eligible": p.get("aptc_eligible", True),
            "gender": p["gender"],
            "uses_tobacco": p.get("uses_tobacco", False),
            "has_mec": p.get("has_mec", False),
            "is_parent": p.get("is_parent", False),
            "is_pregnant": p.get("is_pregnant", False),
            "utilization_level": p.get("utilization_level", "Medium"),
        }
        if "dob" in p:
            person["dob"] = p["dob"]
        elif "age" in p:
            person["age"] = p["age"]
        normalized_people.append(person)

    payload = {
        "household": {
            "income": income,
            "people": normalized_people,
            "has_married_couple": has_married_couple,
        },
        "market": "Individual",
        "place": {
            "countyfips": county["fips"],
            "state": state,
            "zipcode": zipcode,
        },
        "year": year,
    }

    all_plans = await _fetch_all_plans(payload)

    buckets: dict[str, list] = {t: [] for t in TARGET_ISSUERS}
    for plan in all_plans:
        issuer_name = plan.get("issuer", {}).get("name", "").lower()
        for target in TARGET_ISSUERS:
            if target in issuer_name:
                buckets[target].append(plan)

    def _benefit(plan: dict, benefit_name: str) -> str:
        """Extract a benefit copay/coinsurance string by name."""
        for b in plan.get("benefits", []):
            if benefit_name.lower() in b.get("name", "").lower():
                cost_sharings = b.get("cost_sharings", [])
                if cost_sharings:
                    cs = cost_sharings[0]
                    copay = cs.get("copay_amount", 0)
                    coins = cs.get("coinsurance_rate", 0)
                    if copay:
                        return f"${copay:.0f}"
                    elif coins:
                        return f"{coins*100:.0f}%"
        return "N/A"

    results = []
    for target in TARGET_ISSUERS:
        plans = buckets[target]
        if not plans:
            continue
        sorted_plans = sorted(plans, key=lambda p: p["premium_w_credit"])
        top3 = sorted_plans[:3]
        carrier_plans = []
        for plan in top3:
            deductibles = plan.get("deductibles", [])
            # Use individual=True first, fall back to any entry
            deductible = next(
                (d["amount"] for d in deductibles
                 if d.get("individual") is True and "drug" not in d.get("type","").lower()), None
            )
            if deductible is None:
                deductible = next(
                    (d["amount"] for d in deductibles
                     if "drug" not in d.get("type","").lower()), 0
                )
            deductible = deductible or 0  # Ensure it's a number, not None

            drug_deductible = next(
                (d["amount"] for d in deductibles
                 if d.get("individual") is True and "drug" in d.get("type","").lower()), None
            )
            if drug_deductible is None:
                drug_deductible = next(
                    (d["amount"] for d in deductibles
                     if "drug" in d.get("type","").lower()), None
                )

            # Build combined deductible display string
            if drug_deductible is not None and drug_deductible != deductible:
                deductible_display = f"${deductible:,.0f} / ${drug_deductible:,.0f}"
            else:
                deductible_display = f"${deductible:,.0f}"
            moop = next(
                (m["amount"] for m in plan.get("moops", []) if m.get("individual") is True), None
            )
            if moop is None:
                moop = next((m["amount"] for m in plan.get("moops", [])), 0)
            moop = moop or 0  # Ensure it's a number, not None
            carrier_plans.append(
                {
                    "issuer": plan.get("issuer", {}).get("name", target.title()),
                    "id": plan["id"],
                    "name": plan["name"],
                    "metal_level": plan["metal_level"],
                    "plan_type": plan["type"],
                    "full_premium": plan["premium"],
                    "monthly_cost": plan["premium_w_credit"],
                    "deductible": deductible_display,
                    "drug_deductible": drug_deductible,
                    "max_out_of_pocket": moop,
                    "primary_care": _benefit(plan, "Primary Care"),
                    "specialist": _benefit(plan, "Specialist"),
                    "urgent_care": _benefit(plan, "Urgent Care"),
                    "emergency_room": _benefit(plan, "Emergency Room"),
                    "mental_health": _benefit(plan, "Mental Health"),
                    "generic_drugs": _benefit(plan, "Generic Drugs"),
                    "preferred_brand_drugs": _benefit(plan, "Preferred Brand"),
                    "diagnostic_test": _benefit(plan, "Diagnostic Test"),
                    "imaging_test": _benefit(plan, "Imaging"),
                }
            )
        results.append({"carrier": target.title(), "plans": carrier_plans})

    return {
        "county": county["name"],
        "state": state,
        "year": year,
        "plans": results,
        "total_plans_searched": len(all_plans),
    }


async def tool_get_plan_details(plan_id: str, year: int = 2026) -> dict:
    async with httpx.AsyncClient(timeout=10) as http:
        r = await http.get(
            f"{CMS_BASE_URL}/plans/{plan_id}?apikey={CMS_API_KEY}&year={year}"
        )
        r.raise_for_status()
        return r.json()


def tool_generate_pdf(carriers: list, client_info: dict, selected_plans: list = None) -> dict:
    import uuid as _uuid
    filename = f"quote_{_uuid.uuid4().hex[:8]}.pdf"
    out_path = os.path.join(os.path.dirname(__file__), "static", "quotes", filename)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    pdf_bytes = generate_quote_pdf(carriers, client_info, selected_plans=selected_plans)
    with open(out_path, "wb") as f:
        f.write(pdf_bytes)
    return {"download_url": f"/quotes/{filename}", "filename": filename}


async def execute_tool(name: str, input_data: dict) -> str:
    try:
        if name == "get_county_by_zip":
            result = await tool_get_county_by_zip(**input_data)
        elif name == "search_plans":
            result = await tool_search_plans(**input_data)
        elif name == "get_plan_details":
            result = await tool_get_plan_details(**input_data)
        elif name == "generate_pdf":
            result = tool_generate_pdf(**input_data)
        else:
            result = {"error": f"Unknown tool: {name}"}
        return json.dumps(result)
    except Exception as e:
        return json.dumps({"error": str(e)})


# ── Chat endpoint ────────────────────────────────────────────────────────────

class ChatRequest(BaseModel):
    session_id: Optional[str] = None
    message: str


async def run_agent(messages: list) -> str:
    """Run the Claude agentic loop and return the final text response."""
    while True:
        response = claude.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=4096,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=messages,
        )

        # Append assistant response to history
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason == "end_turn":
            # Extract final text
            return next(
                (b.text for b in response.content if b.type == "text"), ""
            )

        if response.stop_reason == "tool_use":
            tool_results = []
            for block in response.content:
                if block.type == "tool_use":
                    result = await execute_tool(block.name, block.input)
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": result,
                        }
                    )
            messages.append({"role": "user", "content": tool_results})
        else:
            # Unexpected stop reason
            return next(
                (b.text for b in response.content if b.type == "text"), ""
            )


@app.post("/api/chat")
async def chat(req: ChatRequest):
    session_id = req.session_id or str(uuid.uuid4())

    if session_id not in sessions:
        sessions[session_id] = []

    messages = sessions[session_id]
    messages.append({"role": "user", "content": req.message})

    reply = await run_agent(messages)

    return {"session_id": session_id, "reply": reply}


@app.delete("/api/chat/{session_id}")
async def reset_session(session_id: str):
    sessions.pop(session_id, None)
    return {"ok": True}


# ── PDF endpoint ─────────────────────────────────────────────────────────────

class PdfRequest(BaseModel):
    carriers: list          # same structure returned by search_plans
    client_info: Optional[dict] = None   # {name, zip, age, income}


@app.post("/api/quote/pdf")
async def quote_pdf(req: PdfRequest):
    try:
        pdf_bytes = generate_quote_pdf(req.carriers, req.client_info or {})
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=quote.pdf"},
    )


os.makedirs(os.path.join(os.path.dirname(__file__), "static", "quotes"), exist_ok=True)
app.mount("/quotes", StaticFiles(directory="static/quotes"), name="quotes")
app.mount("/", StaticFiles(directory="static", html=True), name="static")
