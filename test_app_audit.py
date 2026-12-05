"""Application audit (roadmap stage 4, first version): do the layers agree?"""

import subprocess
import sys
from pathlib import Path

import app_audit

DEMO = Path(__file__).resolve().parent / "examples" / "audit-demo"


def _titles(report, group):
    return [f.title for f in report.of(group)]


def test_the_demo_application_is_read_layer_by_layer():
    model = app_audit.build_model(str(DEMO))
    assert sorted(r.key for r in model.routes) == [
        ("DELETE", "/api/orders/{}"),
        ("GET", "/api/orders"),
        ("GET", "/api/orders/{}"),
        ("POST", "/api/admin/reindex"),
        ("POST", "/api/orders"),
    ]
    assert len(model.spec_operations) == 5 and model.spec_files == ["openapi.yaml"]
    assert {t.name: len(t.columns) for t in model.tables} == {
        "customers": 3, "addresses": 3, "orders": 4, "order_events": 2,
    }
    by_route = {r.key: r for r in model.routes}
    # A database dependency is not an access check; a current-user dependency is evidence of one.
    assert by_route[("DELETE", "/api/orders/{}")].auth_evidence == []
    assert by_route[("POST", "/api/orders")].auth_evidence == ["Depends(current_user)"]
    orders = next(t for t in model.tables if t.name == "orders")
    columns = {c.name: c for c in orders.columns}
    assert columns["customer_id"].foreign_key == "customers" and not columns["customer_id"].nullable
    assert columns["shipping_address_id"].foreign_key == "" and columns["id"].primary_key


def test_planted_problems_are_found_and_sorted():
    report = app_audit.audit(app_audit.build_model(str(DEMO)))
    assert _titles(report, "wrong_now") == [
        "The frontend calls PATCH /api/orders/{id}, which no backend route defines",
        "The frontend calls POST /api/orders/{id}/refund, which no backend route defines",
        "The API spec documents GET /api/orders/{orderId}/invoice, which the backend does not implement",
        "The spec says DELETE /api/orders/{order_id} needs authentication, but the code shows no check",
        "The code uses column `orders.status`, which the table does not have",
        "The code uses table `search_jobs`, which the database does not define",
        "POST /api/orders: the backend requires `coupon`, which the spec does not list",
        "GET /api/orders/{order_id}: the spec promises `status` in the response, which the backend does not return",
        "POST /api/orders: the frontend does not send `coupon`, which the backend requires",
    ]
    assert _titles(report, "likely") == [
        "POST /api/admin/reindex is not in the API spec",
        "SQL on `orders` is built by inserting a function argument into the text",
        "GET /api/orders/{order_id} reads `orders` without checking who owns the row",
        "POST /api/orders: the spec lists `gift_wrap`, which the backend does not accept",
        "GET /api/orders/{order_id}: the backend returns `internal_margin`, which the spec does not mention",
        "GET /api/orders: the frontend sends the query parameter `page`, which the backend does not read",
        "POST /api/orders: the frontend sends `giftWrap`, which the backend does not accept",
        "orders.shipping_address_id looks like a reference but has no foreign key",
        "Table order_events has no primary key",
    ]
    assert _titles(report, "unclear") == [
        "A frontend request whose address is built at run time",
        "Nothing in the frontend calls POST /api/admin/reindex",
        "No route reads or writes table `customers`",
        "No route reads or writes table `addresses`",
    ]
    assert not report.ok
    markdown = app_audit.render_markdown(report)
    assert "## Wrong now (9)" in markdown and "## Not examined" in markdown
    assert "The backend defines DELETE, GET for that path." in markdown
    assert "not that the product is right" in markdown
    assert "| Routes whose data access was found | 5 of 5 |" in markdown


def test_paths_from_every_framework_compare_equal():
    same = {app_audit.normalize_path(p) for p in (
        "/orders/{order_id}", "/orders/{orderId}/", "/orders/<int:order_id>", "/orders/:id",
        "/orders/${id}", "orders/${order.id}?expand=1",
    )}
    assert same == {"/orders/{}"}
    assert app_audit.normalize_path("/") == "/" and app_audit.normalize_path("") == "/"


def test_flask_express_and_sqlalchemy_are_read(tmp_path):
    (tmp_path / "views.py").write_text(
        "from flask import Flask\n"
        "from flask_login import login_required\n"
        "app = Flask(__name__)\n"
        "@app.route('/items/<int:item_id>', methods=['GET', 'PUT'])\n"
        "@login_required\n"
        "def item(item_id): ...\n"
    )
    (tmp_path / "server.js").write_text(
        "router.post('/items', requireAuth, (req, res) => {});\n"
        "router.delete('/items/:id', (req, res) => {});\n"
        "axios.get('/items');\n"
    )
    (tmp_path / "models.py").write_text(
        "class Item(Base):\n"
        "    __tablename__ = 'items'\n"
        "    id = Column(Integer, primary_key=True)\n"
        "    owner_id = Column(Integer, ForeignKey('users.id'), nullable=False)\n"
        "    sku = mapped_column(String, unique=True)\n"
    )
    model = app_audit.build_model(str(tmp_path))
    routes = {r.key: r.auth_evidence for r in model.routes}
    assert routes == {
        ("GET", "/items/{}"): ["@login_required"],
        ("PUT", "/items/{}"): ["@login_required"],
        ("POST", "/items"): ["requireAuth"],
        ("DELETE", "/items/{}"): [],
    }
    assert [(c.method, c.path) for c in model.calls] == [("GET", "/items")]
    items = model.tables[0]
    cols = {c.name: c for c in items.columns}
    assert items.name == "items" and cols["owner_id"].foreign_key == "users.id"
    assert cols["sku"].unique and cols["id"].primary_key

    report = app_audit.audit(model)
    assert "DELETE /items/:id changes data and shows no access check" in _titles(report, "likely")
    assert not any("PUT" in t and "access check" in t for t in _titles(report, "likely"))


def test_a_prefix_such_as_api_does_not_count_as_a_mismatch(tmp_path):
    (tmp_path / "app.py").write_text(
        "@router.get('/orders')\ndef orders(user=Depends(current_user)): ...\n"
    )
    (tmp_path / "api.ts").write_text("export const f = () => fetch('/api/v1/orders');\n")
    report = app_audit.audit(app_audit.build_model(str(tmp_path)))
    assert report.of("wrong_now") == [] and report.ok


def test_a_missing_layer_is_reported_as_not_examined_not_as_clean(tmp_path):
    (tmp_path / "app.py").write_text("@app.get('/x')\ndef x(): ...\n")
    report = app_audit.audit(app_audit.build_model(str(tmp_path)))
    text = " ".join(report.not_examined)
    assert "No frontend API calls were found" in text and "No an API spec" not in text
    assert "No database tables were found" in text
    # Tests, dependencies and build output are not application source.
    (tmp_path / "node_modules" / "lib").mkdir(parents=True)
    (tmp_path / "node_modules" / "lib" / "x.js").write_text("fetch('/nowhere');\n")
    (tmp_path / "test_app.py").write_text("@app.post('/only-in-a-test')\ndef t(): ...\n")
    model = app_audit.build_model(str(tmp_path))
    assert model.calls == [] and [r.path for r in model.routes] == ["/x"]


def test_command_line(tmp_path):
    out = tmp_path / "audit.md"
    proc = subprocess.run(
        [sys.executable, "cli.py", "audit", str(DEMO), "-o", str(out)], capture_output=True, text=True
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "## Wrong now (9)" in out.read_text()
    missing = subprocess.run(
        [sys.executable, "cli.py", "audit", str(tmp_path / "nope")], capture_output=True, text=True
    )
    assert missing.returncode == 2


def test_an_id_column_is_a_reference_only_when_a_table_of_that_name_exists(tmp_path):
    (tmp_path / "db.py").write_text(
        "SCHEMA = \"\"\"\n"
        "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY);\n"
        "CREATE TABLE IF NOT EXISTS jobs (\n"
        "    id INTEGER PRIMARY KEY,\n"
        "    session_id TEXT,\n"
        "    rpc_id TEXT,\n"
        "    created_by_user_id INTEGER\n"
        ");\n"
        "\"\"\"\n"
    )
    model = app_audit.build_model(str(tmp_path))
    assert [(t.name, t.line) for t in model.tables] == [("users", 2), ("jobs", 3)], "tables created from Python"
    titles = _titles(app_audit.audit(model), "likely")
    assert titles == ["jobs.created_by_user_id looks like a reference but has no foreign key"]


def test_many_uncalled_routes_become_one_finding_and_operational_routes_none(tmp_path):
    routes = "".join(f"@app.get('/r{i}')\ndef r{i}(): ...\n" for i in range(7))
    (tmp_path / "app.py").write_text(routes + "@app.get('/health')\ndef health(): ...\n")
    (tmp_path / "ui.js").write_text("fetch('/r0');\n")
    unclear = _titles(app_audit.audit(app_audit.build_model(str(tmp_path))), "unclear")
    assert unclear == ["6 backend routes are not called by any frontend request this audit could read"]


OPEN_TITLE = "No route in this application shows an access check"


def _fastapi_app(tmp_path, guarded=False, routes=("post('/runs')", "patch('/runs/{run_id}')", "get('/runs')")):
    lines = ["from fastapi import FastAPI, Depends", "app = FastAPI()", ""]
    for index, route in enumerate(routes):
        guard = ", dependencies=[Depends(current_user)]" if guarded and index == 0 else ""
        lines += [f"@app.{route[:-1]}{guard})", f"def handler_{index}():", "    return {}", ""]
    (tmp_path / "main.py").write_text("\n".join(lines))
    return app_audit.audit(app_audit.build_model(str(tmp_path)))


def test_an_application_with_no_sign_in_anywhere_is_one_question_for_a_person(tmp_path):
    report = _fastapi_app(tmp_path)
    unclear = [f for f in report.findings if f.group == "unclear" and f.title == OPEN_TITLE]
    assert len(unclear) == 1
    assert "meant to run without it" in unclear[0].detail and "2 finding(s)" in unclear[0].detail
    # The per-route findings stay: each one can still be tested against the running system.
    assert len([t for t in _titles(report, "likely") if t.endswith("shows no access check")]) == 2


def test_one_guarded_route_means_the_others_are_gaps_not_a_design_choice(tmp_path):
    report = _fastapi_app(tmp_path, guarded=True)
    assert OPEN_TITLE not in _titles(report, "unclear")
    assert len([t for t in _titles(report, "likely") if t.endswith("shows no access check")]) == 1


def test_a_single_open_route_does_not_raise_the_question(tmp_path):
    report = _fastapi_app(tmp_path, routes=("post('/feedback')", "get('/items')"))
    assert OPEN_TITLE not in _titles(report, "unclear")
