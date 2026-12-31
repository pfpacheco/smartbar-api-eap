"""End-to-end FastAPI tests covering health, auth, menu, orders, KDS, chat, and analytics."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import SeededCatalog


def _guest_session(client: TestClient, table_id: str = "T-12") -> dict[str, str]:
    resp = client.post("/api/v1/auth/guest-session", json={"table_id": table_id})
    assert resp.status_code == 201
    data: dict[str, str] = resp.json()
    return data


def _staff_headers(client: TestClient, role: str = "bartender") -> dict[str, str]:
    resp = client.post("/api/v1/auth/staff-token", json={"staff_id": "staff-1", "role": role})
    assert resp.status_code == 200
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_probes(client: TestClient) -> None:
    assert client.get("/health/startup").status_code == 200
    assert client.get("/health/live").status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"]["mysql"] == "ok"
    assert ready.json()["checks"]["redis"] == "ok"


def test_menu_search_excludes_out_of_stock_and_allergens(
    client: TestClient, seeded_catalog: SeededCatalog
) -> None:
    guest = _guest_session(client)
    headers = {"Authorization": f"Bearer {guest['access_token']}"}

    resp = client.get("/api/v1/menu", params={"exclude_allergens[]": "PEANUTS"}, headers=headers)
    assert resp.status_code == 200
    names = {item["name"] for item in resp.json()}
    assert "Classic Negroni" in names
    assert "Yuzu Spritz Zero" in names
    assert "Roasted Peanut Sour" not in names
    assert "Draft Pilsner" not in names

    # Staff toggles stock off -> excluded from recommendations and search.
    staff = _staff_headers(client, "bartender")
    toggle = client.patch(
        f"/api/v1/menu/{seeded_catalog.negroni_id}/stock",
        json={"in_stock": False},
        headers=staff,
    )
    assert toggle.status_code == 200

    rec = client.post(
        "/api/v1/recommend",
        json={"flavor_notes": ["citrus"]},
        headers=headers,
    )
    assert rec.status_code == 200
    rec_names = {item["name"] for item in rec.json()}
    assert "Classic Negroni" not in rec_names
    assert "Yuzu Spritz Zero" in rec_names


def test_full_order_lifecycle_with_age_gate_and_idempotency(
    client: TestClient, seeded_catalog: SeededCatalog
) -> None:
    guest = _guest_session(client, "T-12")
    guest_headers = {"Authorization": f"Bearer {guest['access_token']}"}
    staff_headers = _staff_headers(client, "bartender")

    # Unverified guest blocked and silently escalated.
    blocked = client.post(
        "/api/v1/orders/submit",
        json={
            "tab_id": guest["tab_id"],
            "items": [{"menu_item_id": str(seeded_catalog.negroni_id), "quantity": 1}],
        },
        headers={**guest_headers, "Idempotency-Key": "submit-blocked-1"},
    )
    assert blocked.status_code == 200
    assert not blocked.json()["submitted"]
    ticket_id = blocked.json()["escalation_ticket_id"]
    assert ticket_id is not None

    # Staff claims escalation, resumes AI, and verifies guest age.
    claim = client.post(
        f"/api/v1/kds/escalations/{ticket_id}/claim",
        json={"staff_id": "bartender-ana"},
        headers=staff_headers,
    )
    assert claim.status_code == 200
    assert claim.json()["claimed_by"] == "bartender-ana"

    verify = client.patch(
        f"/api/v1/kds/tabs/{guest['tab_id']}/verify-age",
        json={"guest_verified_age": True},
        headers=staff_headers,
    )
    assert verify.status_code == 200

    # Idempotent update_tab replay.
    upd1 = client.patch(
        f"/api/v1/tabs/{guest['tab_id']}",
        json={
            "action": "add",
            "line_items": [{"menu_item_id": str(seeded_catalog.negroni_id), "quantity": 1}],
        },
        headers={**guest_headers, "Idempotency-Key": "tab-upd-1"},
    )
    assert upd1.status_code == 200
    assert not upd1.json()["idempotency_replayed"]

    upd2 = client.patch(
        f"/api/v1/tabs/{guest['tab_id']}",
        json={
            "action": "add",
            "line_items": [{"menu_item_id": str(seeded_catalog.negroni_id), "quantity": 1}],
        },
        headers={**guest_headers, "Idempotency-Key": "tab-upd-1"},
    )
    assert upd2.status_code == 200
    assert upd2.json()["idempotency_replayed"]

    # Verified submit succeeds and replays idempotently.
    sub1 = client.post(
        "/api/v1/orders/submit",
        json={"tab_id": guest["tab_id"], "priority": "normal"},
        headers={**guest_headers, "Idempotency-Key": "submit-ok-1"},
    )
    assert sub1.status_code == 200
    assert sub1.json()["submitted"]
    assert sub1.json()["computed_total"] == "14.00"
    assert sub1.json()["prep_stations"] == ["COCKTAIL"]

    sub2 = client.post(
        "/api/v1/orders/submit",
        json={"tab_id": guest["tab_id"], "priority": "normal"},
        headers={**guest_headers, "Idempotency-Key": "submit-ok-1"},
    )
    assert sub2.status_code == 200
    assert sub2.json()["idempotency_replayed"]

    # KDS shows grouped ticket and analytics summarizes order.
    kds = client.get("/api/v1/kds/tickets", headers=staff_headers)
    assert kds.status_code == 200
    assert len(kds.json()["COCKTAIL"]) == 1

    analytics = client.get("/api/v1/analytics/summary", headers=staff_headers)
    assert analytics.status_code == 200
    assert analytics.json()["order_volume"] == 1
    assert analytics.json()["escalation_count"] == 1


def test_chat_sse_and_static_menu_fallback(
    client: TestClient, seeded_catalog: SeededCatalog
) -> None:
    guest = _guest_session(client, "T-09")
    headers = {"Authorization": f"Bearer {guest['access_token']}"}

    sse = client.post(
        "/api/v1/chat",
        json={"message": "Quero uma bebida sem álcool"},
        headers=headers,
    )
    assert sse.status_code == 200
    assert "text/event-stream" in sse.headers["content-type"]
    assert "Yuzu Spritz Zero" in sse.text

    fallback = client.post(
        "/api/v1/chat",
        json={"message": "hello", "simulate_llm_timeout": True},
        headers=headers,
    )
    assert fallback.status_code == 200
    assert "static_menu_fallback" in fallback.text


def test_rbac_blocks_guest_from_kds(client: TestClient) -> None:
    guest = _guest_session(client)
    headers = {"Authorization": f"Bearer {guest['access_token']}"}
    assert client.get("/api/v1/kds/tickets", headers=headers).status_code == 403
    assert client.get("/api/v1/analytics/summary", headers=headers).status_code == 403
