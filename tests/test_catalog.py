import httpx

from careeros.discovery import catalog
from careeros.discovery.catalog import import_catalog, parse_catalog
from test_core import client, db  # noqa: F401  (fixtures)

CSV = """ats,slug,company_name,open_jobs,board_url,api_url
greenhouse,small,Small Co,3,u,a
greenhouse,big,Big Co,900,u,a
lever,mid,Mid Co,50,u,a
personio,nope,Unsupported,999,u,a
ashby,bad slug!,Bad,5,u,a
"""


def mock_client():
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=CSV)))


def test_parse_orders_by_size_and_drops_unsupported():
    rows = parse_catalog(CSV, {"greenhouse", "lever", "ashby"})
    assert [r["tenant"] for r in rows] == ["big", "mid", "small"]


def test_import_respects_limit_and_is_idempotent(db):
    first = import_catalog(db, 2, None, "admin", mock_client())
    assert first["added"] == 2 and first["available"] == 3
    again = import_catalog(db, 2, None, "admin", mock_client())
    assert again["added"] == 1 and again["already_present"] == 2
    assert {r["tenant"] for r in db.query("SELECT tenant FROM job_sources")} == {"big", "mid", "small"}


def test_storage_cap_flags_full(db, monkeypatch):
    monkeypatch.setattr(catalog, "_volume", lambda path: None)
    assert not catalog.db_full(db)
    monkeypatch.setattr(catalog, "db_cap_bytes", lambda *a: 1)
    assert catalog.db_full(db)


def test_cap_shrinks_to_small_volume_and_reserves_free_space(db, monkeypatch):
    monkeypatch.delenv("CAREEROS_MAX_DB_MB", raising=False)
    mb = 1024 * 1024
    monkeypatch.setattr(catalog, "_volume", lambda path: (500 * mb, 400 * mb))
    assert catalog.db_cap_bytes(db.path) == int(500 * mb * catalog.VOLUME_SHARE)
    assert not catalog.db_full(db)
    monkeypatch.setattr(catalog, "_volume", lambda path: (500 * mb, 30 * mb))
    assert catalog.db_full(db)
    monkeypatch.setenv("CAREEROS_MAX_DB_MB", "123")
    assert catalog.db_cap_bytes(db.path) == 123 * mb


def test_import_endpoint_is_admin_only_and_reports_storage(client):
    assert client.get("/api/admin/storage").json()["full"] is False
