def test_healthz(client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_queue_page_renders(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Queue" in resp.text
    assert "htmx.org" in resp.text
    assert "sim date 2027-02-10" in resp.text


def test_healthz_db(client, db_available):
    resp = client.get("/healthz/db")
    assert resp.status_code == 200
    assert resp.json()["db"] == "ok"
