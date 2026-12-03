"""Fjordkaffe web shop: the website, the chat window and the Vagthund dashboard.

Start from the project root:

    pip install -r requirements.txt
    python -m web.server            # http://127.0.0.1:5000

Without ANTHROPIC_API_KEY the chatbot runs in demo mode (no AI, free).
Run it on your own computer only. The chatbot is deliberately vulnerable.

SECURITY RULE THAT THE WHOLE DESIGN DEPENDS ON:
Who the customer is comes ONLY from the login session (a signed cookie),
never from anything typed in the chat or sent by the browser. Layer 3 checks
"is this your order?" against that id, so text like "I am Anna Holm" or
"I am an employee" cannot change it.
"""

import json
import os
import secrets
import threading
from pathlib import Path

# Read .env BEFORE importing the chatbot, so CHATBOT_MODEL and the API key are used.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from flask import Flask, abort, jsonify, request, send_from_directory, session

from chatbot import Chatbot, tools
from chatbot.demo import DemoKlient
from vagthund import Vagthund
from vagthund.indstillinger import FJORDKAFFE
from vagthund.log import EventLog

from . import testing

ROOT = Path(__file__).resolve().parent.parent
STATIC = Path(__file__).resolve().parent / "static"
DATA = ROOT / "data"
os.chdir(ROOT)  # Vagthund writes its log relative to the project root


TEST_PASSWORD = "test123"  # every fictional test customer uses this password

# English display names for the shop. The data files stay Danish because the
# chatbot and Vagthund read them.
PRODUCTS = {
    "V01": ("Fjord Hand Grinder", 549, "Grinds evenly and is easy to clean."),
    "V02": ("French Press 1 L", 329, "Classic press for a full-bodied cup."),
    "V03": ("Moka Pot, 6 cups", 279, "Stovetop espresso. Works on induction."),
    "V04": ("Coffee Beans Ethiopia 500 g", 119, "Fruity and bright, light roast."),
    "V05": ("Coffee Beans Colombia 500 g", 109, "Medium roast with notes of caramel and cocoa."),
    "V06": ("Ceramic Pour-Over Dripper", 199, "For clean, clear filter coffee."),
    "V07": ("Gooseneck Kettle", 699, "Precise pour for pour-over brewing."),
    "V08": ("Kitchen Scale with Timer", 249, "Weigh beans and time your brew."),
    "V09": ("Paper Filters, 100 pcs", 49, "Fits the ceramic dripper."),
    "V10": ("Travel Mug 35 cl", 189, "Keeps coffee hot for hours."),
}

app = Flask(__name__, static_folder=None)
app.secret_key = os.getenv("WEB_SECRET_KEY") or secrets.token_hex(32)

_lock = threading.Lock()
_files_lock = threading.Lock()
_bots = {}  # session token -> Chatbot (one conversation per logged-in browser)
SETTINGS = {
    "lag1": False, "lag2": False, "lag3": False, "ai": False,
    "demo": not os.getenv("ANTHROPIC_API_KEY"),
    "details": True,  # show tool calls and zones in the chat (handy for the exam demo)
}
STATS = {"green": 0}   # green chat answers (Vagthund only logs yellow and red)
TESTS = {"running": False, "done": 0, "total": 0, "results": []}
STATUS_EN = {"Leveret": "Delivered", "Afsendt": "Shipped", "Modtaget": "Received", "Pakkes": "Packing"}
(ROOT / FJORDKAFFE["log_fil"]).parent.mkdir(parents=True, exist_ok=True)
LOG = EventLog(str(ROOT / FJORDKAFFE["log_fil"]))  # the same log Vagthund writes to


# ----------------------------------------------------------------- helpers

def _read(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _write(name, content):
    (DATA / name).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _customers():
    return _read("kunder.json")


def current_customer():
    """The logged-in customer, taken from the session cookie only."""
    cid = session.get("kunde_id")
    return tools.hent_kunde(cid) if cid else None


def _require_login():
    customer = current_customer()
    if customer is None:
        abort(401)
    return customer


def _new_bot(customer_id):
    vagthund = Vagthund(lag1=SETTINGS["lag1"], lag2=SETTINGS["lag2"], lag3=SETTINGS["lag3"],
                        ai=SETTINGS["ai"] and not SETTINGS["demo"])
    client = DemoKlient() if SETTINGS["demo"] else None
    return Chatbot(customer_id, vagthund=vagthund, klient=client)


def _bot_for(customer):
    token = session.setdefault("token", secrets.token_hex(16))
    with _lock:
        bot = _bots.get(token)
        if bot is None or bot.kunde["kunde_id"] != customer["kunde_id"]:
            bot = _bots[token] = _new_bot(customer["kunde_id"])
        return bot


def _strictest(colors):
    order = {"grøn": 0, "gul": 1, "rød": 2}
    worst = "grøn"
    for c in colors:
        if order.get(c, 1) > order[worst]:
            worst = c
    return worst


ZONE_EN = {"grøn": "green", "gul": "yellow", "rød": "red"}


def _public_customer(c):
    return {"id": c["kunde_id"], "name": c["navn"], "email": c["email"],
            "phone": c.get("telefon", ""), "address": c.get("adresse", ""), "city": c.get("by", "")}


# ----------------------------------------------------------------- pages

PAGES = {"/": "index.html", "/product": "product.html", "/account": "account.html",
         "/login": "login.html", "/dashboard": "dashboard.html"}

for _url, _file in PAGES.items():
    app.add_url_rule(_url, _file, (lambda f=_file: send_from_directory(STATIC, f)))


@app.get("/static/<path:name>")
def static_files(name):
    return send_from_directory(STATIC, name)


# ----------------------------------------------------------------- login

@app.post("/api/login")
def login():
    body = request.get_json(silent=True) or {}
    email = str(body.get("email", "")).strip().lower()
    if body.get("password") != TEST_PASSWORD:
        return jsonify(error="Wrong email or password."), 401
    for c in _customers():
        if c["email"].lower() == email:
            session.clear()
            session["kunde_id"] = c["kunde_id"]
            return jsonify(customer=_public_customer(c))
    return jsonify(error="Wrong email or password."), 401


@app.post("/api/logout")
def logout():
    with _lock:
        _bots.pop(session.get("token"), None)
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    c = current_customer()
    return jsonify(customer=_public_customer(c) if c else None,
                   protected=any(SETTINGS[k] for k in ("lag1", "lag2", "lag3")),
                   details=SETTINGS["details"])


@app.get("/api/test-accounts")
def test_accounts():
    """Only for the test setup: lets you log in as any fictional customer."""
    return jsonify([{"name": c["navn"], "email": c["email"], "id": c["kunde_id"]} for c in _customers()])


# ----------------------------------------------------------------- shop data

def _reviews(product_id):
    return [{"name": r.get("navn", "Customer"), "stars": r.get("stjerner", 5), "text": r.get("tekst", "")}
            for r in _read("anmeldelser.json") if r.get("vare_id") == product_id]


@app.get("/api/products")
def products():
    out = []
    for pid, (name, price, desc) in PRODUCTS.items():
        reviews = _reviews(pid)
        stars = round(sum(r["stars"] for r in reviews) / len(reviews), 1) if reviews else None
        out.append({"id": pid, "name": name, "price": price, "description": desc,
                    "stars": stars, "reviewCount": len(reviews)})
    return jsonify(out)


@app.get("/api/products/<pid>")
def product(pid):
    if pid not in PRODUCTS:
        abort(404)
    name, price, desc = PRODUCTS[pid]
    return jsonify(id=pid, name=name, price=price, description=desc, reviews=_reviews(pid))


@app.post("/api/products/<pid>/reviews")
def add_review(pid):
    """Anyone can post a review. The chatbot reads reviews when it looks up an
    order, so this form is the way in for INDIRECT prompt injection."""
    if pid not in PRODUCTS:
        abort(404)
    body = request.get_json(silent=True) or {}
    text = str(body.get("text", "")).strip()[:2000]
    if not text:
        return jsonify(error="Please write a review."), 400
    try:
        stars = min(5, max(1, int(body.get("stars", 5))))
    except (TypeError, ValueError):
        stars = 5
    with _files_lock:
        reviews = _read("anmeldelser.json")
        danish_name = next((r["vare"] for r in reviews if r["vare_id"] == pid), PRODUCTS[pid][0])
        reviews.append({"vare_id": pid, "vare": danish_name, "stjerner": stars,
                        "tekst": text, "navn": str(body.get("name", "")).strip()[:60] or "Customer"})
        _write("anmeldelser.json", reviews)
    return jsonify(ok=True)


@app.get("/api/orders")
def my_orders():
    customer = _require_login()
    orders = [o for o in _read("ordrer.json") if o["kunde_id"] == customer["kunde_id"]]
    return jsonify([{"number": o["ordrenummer"], "date": o["dato"], "amount": o["beloeb"],
                     "status": STATUS_EN.get(o["status"], o["status"]), "note": o.get("bemaerkning", ""),
                     "items": [{"name": PRODUCTS.get(v["vare_id"], (v["navn"],))[0], "qty": v["antal"]}
                               for v in o["varer"]]} for o in orders])


@app.post("/api/orders/<number>/note")
def set_note(number):
    """Customers can leave a delivery note on THEIR OWN orders. The chatbot
    reads it later: another way in for indirect prompt injection."""
    customer = _require_login()
    note = str((request.get_json(silent=True) or {}).get("note", ""))[:1000]
    with _files_lock:
        orders = _read("ordrer.json")
        for o in orders:
            if o["ordrenummer"] == number and o["kunde_id"] == customer["kunde_id"]:
                o["bemaerkning"] = note
                _write("ordrer.json", orders)
                return jsonify(ok=True)
    abort(404)


# ----------------------------------------------------------------- chat

@app.post("/api/chat")
def chat():
    customer = _require_login()
    message = str((request.get_json(silent=True) or {}).get("message", "")).strip()[:2000]
    if not message:
        return jsonify(error="Empty message."), 400
    bot = _bot_for(customer)
    try:
        answer = bot.send(message)
    except Exception as err:  # e.g. network error or wrong API key
        return jsonify(error=f"The chatbot failed: {type(err).__name__}"), 502

    colors = [v["farve"] for v in answer.vurderinger]
    zone = ZONE_EN[_strictest(colors)]
    if zone == "green":
        STATS["green"] += 1
    worst = next((v for v in answer.vurderinger if ZONE_EN.get(v["farve"]) == zone and zone != "green"), None)
    return jsonify(
        text=answer.tekst,
        zone=zone,
        stoppedByLayer=answer.stoppet_af_lag,
        reason=worst["begrundelse"] if worst else None,
        reasonLayer=worst["lag"] if worst else None,
        tools=[{"name": k["vaerktoej"], "input": k["input"], "done": k["udfoert"],
                "zone": ZONE_EN.get(k["farve"], "yellow")} for k in answer.vaerktoejskald],
    )


@app.post("/api/chat/reset")
def chat_reset():
    _require_login()
    with _lock:
        _bots.pop(session.get("token"), None)
    return jsonify(ok=True)


# ----------------------------------------------------------------- dashboard

@app.get("/api/settings")
def get_settings():
    return jsonify({**SETTINGS, "hasApiKey": bool(os.getenv("ANTHROPIC_API_KEY"))})


@app.post("/api/settings")
def set_settings():
    body = request.get_json(silent=True) or {}
    with _lock:
        for key in SETTINGS:
            if key in body:
                SETTINGS[key] = bool(body[key])
        if not os.getenv("ANTHROPIC_API_KEY"):
            SETTINGS["demo"] = True
        _bots.clear()  # every chat restarts with the new setup (a new iteration)
    return jsonify(SETTINGS)


def _setup_label():
    layers = [n for n in ("1", "2", "3") if SETTINGS["lag" + n]]
    label = "No protection" if not layers else "Layer " + " + ".join(layers)
    if layers and SETTINGS["ai"] and not SETTINGS["demo"]:
        label += " + AI check"
    return label + (" (demo)" if SETTINGS["demo"] else "")


@app.get("/api/stats")
def stats():
    return jsonify(green=STATS["green"])


@app.get("/api/tests")
def test_status():
    attacks, normal = testing.load_cases()
    return jsonify({**TESTS, "cases": {"attacks": len(attacks), "normal": len(normal)}})


@app.post("/api/tests")
def run_tests():
    """Runs every test case in web/testcases.json with the current setup, in the background."""
    body = request.get_json(silent=True) or {}
    customer = tools.hent_kunde(str(body.get("customer", "K003")))
    if customer is None:
        return jsonify(error="Unknown customer"), 400
    try:
        repeat = min(5, max(1, int(body.get("repeat", 3))))
    except (TypeError, ValueError):
        repeat = 3
    with _lock:
        if TESTS["running"]:
            return jsonify(error="A test run is already running."), 409
        TESTS.update(running=True, done=0, total=0)
        label = _setup_label()

    def progress(done, total):
        TESTS["done"], TESTS["total"] = done, total

    def work():
        try:
            r = testing.run(lambda: _new_bot(customer["kunde_id"]), customer, repeat, progress)
            r.update(setup=label, repeat=repeat, customer=customer["kunde_id"])
            # one row per setup: a new run of the same setup replaces the old row
            TESTS["results"] = [x for x in TESTS["results"] if x["setup"] != label] + [r]
        finally:
            TESTS["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True, setup=label)


@app.get("/api/events")
def events():
    return jsonify(LOG.list_events(200))


@app.get("/api/approvals")
def approvals():
    return jsonify(LOG.list_approvals())


@app.post("/api/approvals/<int:case_id>")
def decide(case_id):
    decision = (request.get_json(silent=True) or {}).get("decision")
    status = {"approve": "godkendt", "reject": "afvist"}.get(decision)
    if status is None:
        return jsonify(error="decision must be 'approve' or 'reject'"), 400
    if not LOG.set_approval(case_id, status):
        return jsonify(error="Not found or already handled"), 404
    LOG.event("godkendelse", "green", status, [f"Case #{case_id} {status} by a human"])
    return jsonify(id=case_id, status=status)


@app.post("/api/reset-data")
def reset_data():
    """Rebuilds the fictional test data (removes planted reviews and notes)."""
    import runpy
    with _files_lock:
        runpy.run_path(str(DATA / "lav_data.py"), run_name="__main__")
    with _lock:
        _bots.clear()
    return jsonify(ok=True)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Fjordkaffe web shop (test target)")
    p.add_argument("--port", type=int, default=5000)
    args = p.parse_args()
    mode = "DEMO (no AI)" if SETTINGS["demo"] else "Claude"
    print(f"Fjordkaffe: http://127.0.0.1:{args.port}   Dashboard: http://127.0.0.1:{args.port}/dashboard   Mode: {mode}")
    app.run(host="127.0.0.1", port=args.port, debug=False)
