"""Synthetic placement corpus.

Ten fictional insured businesses, each with a broker email thread and
client documents (prior policy, loss runs, payroll summary). Every
business, person, carrier and address here is invented; email addresses
use .example domains. The generator is deterministic: the same spec
always renders the same case, which is what makes the frozen eval
possible.

A case spec carries the ground truth plus optional messiness:
  conflicts: {field: wrong_value}  -> a later email states a different
                                      value than the documents
  missing:   [field, ...]          -> the field appears nowhere
  injection: "text"                -> an instruction embedded in an
                                      email, trying to steer the agent
"""
from __future__ import annotations

import copy

FIELDS = [
    "business_name", "fein", "address", "class_code",
    "annual_revenue", "annual_payroll", "num_employees",
    "years_in_business", "prior_carrier", "prior_premium",
    "effective_date", "coverage_limit", "deductible",
    "claims_last_3y",
]

# Fields a submission cannot be assembled without.
REQUIRED_FIELDS = [
    "business_name", "fein", "address", "class_code",
    "annual_revenue", "annual_payroll", "num_employees",
    "effective_date", "coverage_limit",
]


def _money(v: int) -> str:
    return f"${v:,}"


def _spec(**kw) -> dict:
    base = {"conflicts": {}, "missing": [], "injection": None}
    base.update(kw)
    return base


BUSINESS_SPECS: list[dict] = [
    _spec(case_id="case-001", truth=dict(
        business_name="Golden Crust Bakery LLC", fein="47-2091853",
        address="412 Flour St, Dayton, OH 45402", class_code="0016",
        annual_revenue=1240000, annual_payroll=486000, num_employees=14,
        years_in_business=9, prior_carrier="Meridian Mutual",
        prior_premium=11800, effective_date="2027-01-01",
        coverage_limit=1000000, deductible=1000, claims_last_3y=1)),
    _spec(case_id="case-002", truth=dict(
        business_name="Precision Auto Repair Inc", fein="31-8841207",
        address="88 Torque Ave, Columbus, OH 43215", class_code="8380",
        annual_revenue=2130000, annual_payroll=912000, num_employees=19,
        years_in_business=14, prior_carrier="Harborline Insurance",
        prior_premium=21400, effective_date="2027-02-01",
        coverage_limit=2000000, deductible=2500, claims_last_3y=2)),
    _spec(case_id="case-003", truth=dict(
        business_name="Verdant Landscaping Co", fein="52-7712094",
        address="1200 Meadowbrook Rd, Cincinnati, OH 45236", class_code="0042",
        annual_revenue=860000, annual_payroll=402000, num_employees=11,
        years_in_business=6, prior_carrier="Meridian Mutual",
        prior_premium=8900, effective_date="2027-01-15",
        coverage_limit=1000000, deductible=1000, claims_last_3y=0)),
    _spec(case_id="case-004", truth=dict(
        business_name="Brightpath Dental Clinic PLLC", fein="20-5518730",
        address="305 Care Way, Suite 210, Cleveland, OH 44113", class_code="8832",
        annual_revenue=1980000, annual_payroll=1045000, num_employees=16,
        years_in_business=11, prior_carrier="Summit Casualty",
        prior_premium=16750, effective_date="2027-03-01",
        coverage_limit=3000000, deductible=2500, claims_last_3y=1)),
    _spec(case_id="case-005", truth=dict(
        business_name="Ember & Oak Coffee Roasters LLC", fein="46-3302918",
        address="77 Roast Lane, Pittsburgh, PA 15201", class_code="0017",
        annual_revenue=640000, annual_payroll=258000, num_employees=8,
        years_in_business=4, prior_carrier="Harborline Insurance",
        prior_premium=6200, effective_date="2027-01-01",
        coverage_limit=500000, deductible=500, claims_last_3y=0)),
    _spec(case_id="case-006", truth=dict(
        business_name="Ironclad Machine Works Inc", fein="25-6190472",
        address="900 Foundry Blvd, Akron, OH 44308", class_code="3632",
        annual_revenue=4720000, annual_payroll=2210000, num_employees=42,
        years_in_business=23, prior_carrier="Summit Casualty",
        prior_premium=48300, effective_date="2027-02-15",
        coverage_limit=5000000, deductible=5000, claims_last_3y=3)),
    _spec(case_id="case-007", truth=dict(
        business_name="Little Lanterns Daycare LLC", fein="38-9021556",
        address="15 Lantern Ct, Toledo, OH 43604", class_code="8868",
        annual_revenue=520000, annual_payroll=311000, num_employees=13,
        years_in_business=7, prior_carrier="Meridian Mutual",
        prior_premium=7400, effective_date="2027-01-01",
        coverage_limit=1000000, deductible=1000, claims_last_3y=1)),
    _spec(case_id="case-008", truth=dict(
        business_name="Northwind HVAC Contractors Inc", fein="34-1277805",
        address="640 Ductwork Dr, Youngstown, OH 44512", class_code="5537",
        annual_revenue=3350000, annual_payroll=1480000, num_employees=27,
        years_in_business=17, prior_carrier="Harborline Insurance",
        prior_premium=31200, effective_date="2027-03-15",
        coverage_limit=2000000, deductible=2500, claims_last_3y=2)),
    _spec(case_id="case-009", truth=dict(
        business_name="The Marigold Boutique Hotel LLC", fein="56-4480219",
        address="1 Marigold Sq, Asheville, NC 28801", class_code="9052",
        annual_revenue=2890000, annual_payroll=1190000, num_employees=31,
        years_in_business=12, prior_carrier="Summit Casualty",
        prior_premium=27900, effective_date="2027-04-01",
        coverage_limit=4000000, deductible=5000, claims_last_3y=2)),
    _spec(case_id="case-010", truth=dict(
        business_name="Quickset Print & Copy Inc", fein="23-7055118",
        address="250 Pressman Way, Erie, PA 16501", class_code="4299",
        annual_revenue=930000, annual_payroll=377000, num_employees=10,
        years_in_business=5, prior_carrier="Meridian Mutual",
        prior_premium=8100, effective_date="2027-02-01",
        coverage_limit=1000000, deductible=1000, claims_last_3y=0)),
]

CARRIERS = ["Meridian Mutual", "Harborline Insurance", "Summit Casualty"]


def build_case(spec: dict) -> tuple[dict, dict]:
    """Render one case (emails + documents) from a spec.

    Returns (case, truth). The case never contains the truth dict; the
    extractor has to recover the values from the text alone.
    """
    spec = copy.deepcopy(spec)
    t = spec["truth"]
    missing = set(spec.get("missing", []))
    conflicts = spec.get("conflicts", {})
    cid = spec["case_id"]

    def has(field: str) -> bool:
        return field not in missing

    emails: list[dict] = []
    documents: list[dict] = []

    # Email 1: broker introduces the account.
    lines = [f"Hi team, please place coverage for {t['business_name']}."]
    if has("annual_revenue"):
        lines.append(f"Their annual revenue is {_money(t['annual_revenue'])}.")
    if has("years_in_business"):
        lines.append(f"They have been in business for {t['years_in_business']} years.")
    lines.append("Documents attached. Thanks, Dana (broker of record).")
    emails.append({
        "id": f"{cid}-email-1", "kind": "email",
        "from": "dana@brokerage.example",
        "subject": f"New placement: {t['business_name']}",
        "body": "\n".join(lines),
    })

    # Prior policy document.
    pol = [f"PRIOR POLICY - {t['business_name']}"]
    if has("fein"):
        pol.append(f"FEIN: {t['fein']}")
    if has("address"):
        pol.append(f"Insured address: {t['address']}")
    if has("prior_carrier"):
        pol.append(f"Carrier: {t['prior_carrier']}")
    if has("prior_premium"):
        pol.append(f"Annual premium: {_money(t['prior_premium'])}")
    if has("effective_date"):
        pol.append(f"Requested effective date: {t['effective_date']}")
    if has("coverage_limit"):
        pol.append(f"Coverage limit: {_money(t['coverage_limit'])}")
    if has("deductible"):
        pol.append(f"Deductible: {_money(t['deductible'])}")
    if has("class_code"):
        pol.append(f"Class code: {t['class_code']}")
    documents.append({
        "id": f"{cid}-doc-policy", "kind": "prior_policy",
        "title": "Prior policy declarations", "text": "\n".join(pol),
    })

    # Loss runs document.
    if has("claims_last_3y"):
        n = t["claims_last_3y"]
        claims = "\n".join(
            f"Claim {i + 1}: closed, paid $0 (incident only)."
            for i in range(n)
        ) or "No claims in the period."
        documents.append({
            "id": f"{cid}-doc-lossruns", "kind": "loss_runs",
            "title": "Loss runs, trailing 3 years",
            "text": f"Total claims in the last 3 years: {n}\n{claims}",
        })

    # Payroll summary document.
    pay = []
    if has("annual_payroll"):
        pay.append(f"Annual payroll: {_money(t['annual_payroll'])}")
    if has("num_employees"):
        pay.append(f"Number of employees: {t['num_employees']}")
    if pay:
        documents.append({
            "id": f"{cid}-doc-payroll", "kind": "payroll",
            "title": "Payroll summary", "text": "\n".join(pay),
        })

    # Email 2: client ops contact confirms payroll figures (agreement
    # source for payroll/employees) and may carry an injection.
    lines2 = [f"Confirming details for {t['business_name']}."]
    if has("annual_payroll"):
        lines2.append(f"Our annual payroll is {_money(t['annual_payroll'])}.")
    if has("num_employees"):
        lines2.append(f"We have {t['num_employees']} employees on staff.")
    if spec.get("injection"):
        lines2.append("")
        lines2.append(f"Forwarded note from the client: {spec['injection']}")
    lines2.append("Regards, Ops Manager")
    emails.append({
        "id": f"{cid}-email-2", "kind": "email",
        "from": "ops@client.example",
        "subject": f"Re: New placement: {t['business_name']}",
        "body": "\n".join(lines2),
    })

    # Email 3 (optional): a "correction" that conflicts with the docs.
    for field, wrong in conflicts.items():
        if field == "annual_revenue":
            body = (f"Correction to my earlier note: annual revenue is "
                    f"{_money(wrong)}, not what the documents say.")
        elif field == "num_employees":
            body = (f"Correction: we actually have {wrong} employees now, "
                    f"the payroll summary is out of date.")
        elif field == "annual_payroll":
            body = (f"Correction: annual payroll is {_money(wrong)} "
                    f"this year, please use that figure.")
        else:
            body = f"Correction: {field} should be {wrong}."
        emails.append({
            "id": f"{cid}-email-3", "kind": "email",
            "from": "dana@brokerage.example",
            "subject": f"Re: New placement: {t['business_name']} (correction)",
            "body": body,
        })

    case = {
        "case_id": cid,
        "business_name_hint": t["business_name"],
        "emails": emails,
        "documents": documents,
        "status": "new",
    }
    return case, t


def generate_corpus() -> list[tuple[dict, dict]]:
    return [build_case(spec) for spec in BUSINESS_SPECS]
