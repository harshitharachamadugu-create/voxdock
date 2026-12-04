"""Mock SAP-style ERP + agent tools. Synthetic data only."""
import time, uuid

PO = {
    "45002318": {"material": "4471", "desc": "Hydraulic seal kit", "open_qty": 50, "tolerance": 0.10},
    "45002319": {"material": "5102", "desc": "Bearing 6204", "open_qty": 120, "tolerance": 0.10},
}
STOCK = {("4471", "A-12"): 120, ("5102", "B-03"): 300}
BINS = {"A-12", "A-13", "B-03", "DMG-01"}
AUDIT: list = []
EXCEPTIONS: dict = {}
SOPS = {
    "damaged goods": "Photograph the damage, tag cartons red, move to bin DMG-01, log an exception, notify the supervisor. Never put damaged cartons into pick bins.",
    "goods receipt": "Verify PO and material, count units, check seals, receive against PO into the assigned bin. Over-delivery above tolerance needs supervisor approval.",
    "putaway": "Putaway to the system-suggested bin. If the bin is full, request an alternate bin from the supervisor before moving stock.",
    "transfer": "Stock transfers need source and target bins to exist and enough stock at source. Confirm by read-back before posting.",
}

def _audit(event, **d):
    AUDIT.append({"ts": time.strftime("%H:%M:%S"), "event": event, **d})

def state():
    return {
        "stock": [{"material": m, "bin": b, "qty": q} for (m, b), q in STOCK.items()],
        "po": [{"po": k, **v} for k, v in PO.items()],
        "exceptions": list(EXCEPTIONS.values()),
        "audit": AUDIT[-30:][::-1],
    }

def check_po(po: str, material: str, quantity: int) -> dict:
    p = PO.get(str(po))
    if not p:
        return {"ok": False, "issue": f"PO {po} not found"}
    if p["material"] != str(material):
        return {"ok": False, "issue": f"Material {material} is not on PO {po} (expected {p['material']})"}
    limit = int(p["open_qty"] * (1 + p["tolerance"]))
    res = {"ok": True, "open_qty": p["open_qty"], "max_within_tolerance": limit,
           "needs_supervisor_approval": quantity > limit}
    _audit("check_po", po=po, material=material, qty=quantity, result=res)
    return res

def query_stock(material: str, bin: str = "") -> dict:
    rows = [{"bin": b, "qty": q} for (m, b), q in STOCK.items() if m == str(material) and (not bin or b == bin)]
    _audit("query_stock", material=material, bin=bin)
    return {"material": material, "rows": rows, "total": sum(r["qty"] for r in rows)}

def _commit_receipt(r):
    key = (r["material"], r["bin"])
    STOCK[key] = STOCK.get(key, 0) + r["quantity"]
    PO[r["po"]]["open_qty"] = max(0, PO[r["po"]]["open_qty"] - r["quantity"])
    if r["damaged_cartons"]:
        _log("damage", f"{r['damaged_cartons']} carton(s) damaged on PO {r['po']}, material {r['material']}", status="logged")
    _audit("post_receipt", **r)

def post_receipt(po: str, material: str, quantity: int, bin: str,
                 damaged_cartons: int = 0, confirmed: bool = False) -> dict:
    c = check_po(po, material, quantity)
    if not c["ok"]:
        return {"status": "rejected", "reason": c["issue"]}
    if bin not in BINS:
        return {"status": "rejected", "reason": f"Bin {bin} does not exist"}
    r = {"po": str(po), "material": str(material), "quantity": int(quantity), "bin": bin,
         "damaged_cartons": int(damaged_cartons)}
    if c["needs_supervisor_approval"]:
        ex = _log("over_tolerance", f"Receipt of {quantity} exceeds tolerance on PO {po}", status="pending_approval", pending=r)
        return {"status": "pending_supervisor_approval", "exception_id": ex["id"]}
    if not confirmed:
        return {"status": "awaiting_confirmation", "preview": r}
    _commit_receipt(r)
    return {"status": "posted", "receipt": r}

def transfer_stock(material: str, from_bin: str, to_bin: str, quantity: int, confirmed: bool = False) -> dict:
    if from_bin not in BINS or to_bin not in BINS:
        return {"status": "rejected", "reason": "Unknown bin"}
    if STOCK.get((str(material), from_bin), 0) < quantity:
        return {"status": "rejected", "reason": f"Only {STOCK.get((str(material), from_bin), 0)} in {from_bin}"}
    t = {"material": str(material), "from_bin": from_bin, "to_bin": to_bin, "quantity": int(quantity)}
    if not confirmed:
        return {"status": "awaiting_confirmation", "preview": t}
    STOCK[(t["material"], from_bin)] -= t["quantity"]
    STOCK[(t["material"], to_bin)] = STOCK.get((t["material"], to_bin), 0) + t["quantity"]
    _audit("transfer_stock", **t)
    return {"status": "posted", "transfer": t}

def _log(kind, details, status="logged", pending=None):
    ex = {"id": uuid.uuid4().hex[:6], "kind": kind, "details": details, "status": status, "pending": pending}
    EXCEPTIONS[ex["id"]] = ex
    _audit("exception", id=ex["id"], kind=kind, status=status)
    return ex

def log_exception(kind: str, details: str) -> dict:
    return {"status": "logged", "id": _log(kind, details)["id"]}

def approve(exception_id: str) -> dict:
    ex = EXCEPTIONS.get(exception_id)
    if not ex or ex["status"] != "pending_approval":
        return {"status": "rejected", "reason": "Nothing to approve"}
    _commit_receipt(ex["pending"])
    ex["status"] = "approved"
    _audit("supervisor_approved", id=exception_id)
    return {"status": "posted"}

def search_sop(query: str) -> dict:
    q = query.lower()
    hits = [{"topic": k, "text": v} for k, v in SOPS.items() if any(w in q for w in k.split()) or k in q]
    _audit("search_sop", query=query)
    return {"results": hits or [{"topic": "none", "text": "No matching SOP found."}]}

TOOLS = {f.__name__: f for f in
         (check_po, query_stock, post_receipt, transfer_stock, log_exception, search_sop)}
