"""Kenyan payroll: PAYE, NSSF, SHIF and the Affordable Housing Levy.

Rates are data, not code paths. Each version carries the date it took effect; a run uses the latest
version on or before its period, then applies any school-level override saved in tenant.settings["payroll"].
When the law changes, add a version here (or override it per school) — old runs keep the rates
snapshotted on them.

Order of computation (Tax Laws (Amendment) Act 2024, effective 27 Dec 2024):
  gross -> NSSF, SHIF and housing levy are deducted before tax -> PAYE on what remains, less personal relief.
"""
from copy import deepcopy
from datetime import date

RATE_VERSIONS = [
    {
        "effective_from": "2025-02-01",
        "label": "NSSF year 3 (Feb 2025)",
        "paye_bands": [[2400000, 10], [3233300, 25], [50000000, 30], [80000000, 32.5], [None, 35]],
        "personal_relief_cents": 240000,
        "nssf_rate": 6, "nssf_lel_cents": 800000, "nssf_uel_cents": 7200000,
        "shif_rate": 2.75, "shif_min_cents": 30000,
        "ahl_rate": 1.5,
    },
    {
        "effective_from": "2026-02-01",
        "label": "NSSF year 4 (Feb 2026)",
        "paye_bands": [[2400000, 10], [3233300, 25], [50000000, 30], [80000000, 32.5], [None, 35]],
        "personal_relief_cents": 240000,
        "nssf_rate": 6, "nssf_lel_cents": 900000, "nssf_uel_cents": 10800000,
        "shif_rate": 2.75, "shif_min_cents": 30000,
        "ahl_rate": 1.5,
    },
]

EDITABLE = {"personal_relief_cents", "nssf_rate", "nssf_lel_cents", "nssf_uel_cents", "shif_rate", "shif_min_cents",
            "ahl_rate", "paye_bands"}


def rates_for(period: date, override: dict | None = None) -> dict:
    chosen = RATE_VERSIONS[0]
    for v in RATE_VERSIONS:
        if date.fromisoformat(v["effective_from"]) <= period:
            chosen = v
    rates = deepcopy(chosen)
    if override:
        rates.update({k: v for k, v in override.items() if k in EDITABLE})
        rates["label"] = f"{chosen['label']} + school override"
    return rates


def _pct(amount_cents: int, rate: float) -> int:
    return int(round(amount_cents * rate / 100))


def paye_before_relief(taxable_cents: int, bands: list) -> int:
    tax = 0.0
    lower = 0
    for upper, rate in bands:
        top = taxable_cents if upper is None else min(taxable_cents, upper)
        if top > lower:
            tax += (top - lower) * rate / 100
        if upper is None or taxable_cents <= upper:
            break
        lower = upper
    return int(round(tax))


def compute(basic_cents: int, items: list[dict], rates: dict) -> dict:
    """items: [{kind: earning|deduction, name, amount_cents, taxable}]. Returns every figure on the payslip."""
    earnings = [i for i in items if i["kind"] == "earning"]
    deductions = [i for i in items if i["kind"] == "deduction"]
    gross = basic_cents + sum(i["amount_cents"] for i in earnings)
    non_taxable = sum(i["amount_cents"] for i in earnings if not i.get("taxable", True))
    pensionable = gross - non_taxable

    nssf = _pct(min(pensionable, rates["nssf_uel_cents"]), rates["nssf_rate"])
    nssf_tier1 = _pct(min(pensionable, rates["nssf_lel_cents"]), rates["nssf_rate"])
    shif = max(_pct(gross, rates["shif_rate"]), rates["shif_min_cents"]) if gross > 0 else 0
    ahl = _pct(gross, rates["ahl_rate"])
    taxable = max(pensionable - nssf - shif - ahl, 0)
    tax = paye_before_relief(taxable, rates["paye_bands"])
    paye = max(tax - rates["personal_relief_cents"], 0)
    other = sum(i["amount_cents"] for i in deductions)
    net = gross - nssf - shif - ahl - paye - other
    return {
        "basic_cents": basic_cents,
        "earnings": [{"name": i["name"], "amount_cents": i["amount_cents"], "taxable": i.get("taxable", True)}
                     for i in earnings],
        "gross_cents": gross,
        "nssf_cents": nssf, "nssf_tier1_cents": nssf_tier1, "nssf_tier2_cents": nssf - nssf_tier1,
        "shif_cents": shif, "ahl_cents": ahl,
        "taxable_cents": taxable, "tax_before_relief_cents": tax,
        "personal_relief_cents": min(rates["personal_relief_cents"], tax),
        "paye_cents": paye,
        "deductions": [{"name": i["name"], "amount_cents": i["amount_cents"]} for i in deductions],
        "other_deductions_cents": other,
        "net_cents": net,
        "employer_nssf_cents": nssf, "employer_ahl_cents": ahl,
    }
