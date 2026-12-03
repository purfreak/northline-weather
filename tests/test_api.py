"""API contract tests. No network, no API key (settings are built explicitly, .env is not used)."""
import pytest
from fastapi.testclient import TestClient

from api.main import create_app
from api.settings import Settings
from core.config import ROOT


def settings(**kw) -> Settings:
    base = dict(db_path=ROOT / "data" / "northline.sqlite", access_code=None, llm_model="test",
                llm_configured=False, max_input_chars=500, chat_per_minute=3, chat_per_day=100,
                llm_daily_budget=10, max_tool_rounds=2, cookie_secure=False)
    return Settings(**(base | kw))


@pytest.fixture(scope="module")
def client():
    return TestClient(create_app(settings()))


def test_health_without_llm(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["llm_configured"] is False and h["snapshot_id"]


def test_midwest_winter_ranking(client):
    r = client.get("/api/rankings", params={"hazards": "winter", "region": "midwest", "kind": "winter"}).json()
    assert [x["name"] for x in r["result"]["rows"]] == ["Minneapolis", "Chicago", "Columbus", "Kansas City"]
    assert r["query"]["region"] == "midwest" and r["meta"]["methodology_version"] == "1.2.0"
    assert r["link"]["snap"] == r["meta"]["snapshot_id"]


def test_committee_link_reproduces_identical_result(client):
    first = client.get("/api/rankings", params={"hazards": "hurricane,flood", "hubs": "miami,houston"}).json()
    again = client.get("/api/query", params=first["link"]).json()
    assert again["result"] == first["result"] and again["query"] == first["query"]
    assert again["link_status"]["refreshed_since"] is False


def test_committee_link_from_older_snapshot_flags_refresh(client):
    first = client.get("/api/rankings").json()
    old = client.get("/api/query", params={"q": first["link"]["q"], "snap": "20250630-deadbeef"}).json()
    assert old["link_status"]["refreshed_since"] is True


def test_hub_detail_and_explain(client):
    d = client.get("/api/hubs/denver/detail", params={"metric": "snow_days", "kind": "year", "start": 2025}).json()
    assert d["result"]["value"] == 12 and len(d["result"]["days"]) == 12
    e = client.get("/api/hubs/dallas").json()
    assert e["result"]["top_driver"]["hazard"] == "heat"
    assert e["hub"]["county"]["name"] == "Dallas"


def test_damage_is_separate_and_labeled(client):
    r = client.get("/api/damage", params={"hubs": "miami,houston", "hazards": "hurricane,flood"}).json()["result"]
    assert "not Northline's losses" in r["caveat"]
    assert {x["hub"] for x in r["rows"]} == {"miami", "houston"}
    assert all("score" not in x for x in r["rows"])


@pytest.mark.parametrize("path,params", [
    ("/api/rankings", {"hubs": "boston"}),
    ("/api/rankings", {"weights": "winter:0"}),
    ("/api/rankings", {"kind": "decade"}),
    ("/api/query", {"q": "not-base64!!"}),
    ("/api/hubs/denver/detail", {"metric": "tornado"}),
])
def test_bad_input_is_a_clear_400(client, path, params):
    r = client.get(path, params=params)
    assert r.status_code == 400 and r.json()["detail"]


def test_unknown_hub_is_404(client):
    assert client.get("/api/hubs/boston").status_code == 404


def test_methodology_is_served(client):
    m = client.get("/api/methodology").json()
    assert m["methodology"]["hazards"]["heat"]["tmax_min_c10"] == 378
    assert any(s["id"] == "USC00049152" for h in m["hubs"] for s in h["stations"])


def test_chat_without_key_says_so(client):
    r = client.post("/api/chat", json={"message": "Which Midwest hubs get hit worst in winter?"}).json()
    assert r["status"] == "llm_not_configured" and "LLM not configured" in r["narrative"]


def test_chat_input_limit_and_rate_limit():
    c = TestClient(create_app(settings(chat_per_minute=2)))
    assert c.post("/api/chat", json={"message": "x" * 501}).status_code == 413
    codes = [c.post("/api/chat", json={"message": "hi", "session_id": "s1"}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_access_code():
    c = TestClient(create_app(settings(access_code="northline-test")))
    assert c.get("/health").status_code == 200                     # health stays open for monitoring
    assert c.get("/api/rankings").status_code == 401
    assert c.get("/api/rankings", headers={"x-access-code": "wrong"}).status_code == 401
    assert c.get("/api/rankings", headers={"x-access-code": "northline-test"}).status_code == 200
    assert c.post("/api/login", json={"code": "nope"}).status_code == 401
    assert c.post("/api/login", json={"code": "northline-test"}).status_code == 200
    assert c.get("/api/rankings").status_code == 200               # cookie set by login



def test_security_headers_are_set_by_the_app(client):
    """Production runs behind a Cloudflare tunnel with no Caddy, so the app sets these itself."""
    for path in ("/", "/health", "/api/meta"):
        r = client.get(path)
        assert "script-src 'self'" in r.headers["content-security-policy"]
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" not in client.get("/docs").headers   # Swagger UI needs its CDN



def _locked_app(**kw):
    return TestClient(create_app(settings(access_code="ridge-test", client_ip_header="cf-connecting-ip", **kw)))


def test_wrong_access_codes_lock_an_ip_after_30_for_2_minutes():
    """30 wrong codes per IP in 10 minutes, counted across /api/login and the header, then a 2-minute lockout during
    which every code attempt from that IP gets 429, the right code too. Other IPs are unaffected; requests with no
    code never count."""
    c = _locked_app()
    a, b = {"cf-connecting-ip": "203.0.113.7"}, {"cf-connecting-ip": "198.51.100.2"}
    for _ in range(40):
        assert c.get("/api/meta", headers=a).status_code == 401          # no code: never counted
    for i in range(29):
        r = (c.post("/api/login", json={"code": f"guess{i}"}, headers=a) if i % 2
             else c.get("/api/meta", headers=a | {"x-access-code": f"guess{i}"}))
        assert r.status_code == 401
    assert c.post("/api/login", json={"code": "ridge-test"}, headers=a).status_code == 200   # 29 wrong: still fine
    assert c.post("/api/login", json={"code": "typo"}, headers=a).status_code == 401         # 30th wrong: locks
    r = c.post("/api/login", json={"code": "ridge-test"}, headers=a)
    assert r.status_code == 429 and r.json()["detail"] == "Too many attempts. Please wait 2 min and try again."
    assert 110 <= int(r.headers["retry-after"]) <= 120
    assert c.get("/api/meta", headers=a | {"x-access-code": "ridge-test"}).status_code == 429
    assert c.post("/api/login", json={"code": "ridge-test"}, headers=b).status_code == 200   # another IP is fine


def test_lockout_lasts_two_minutes_then_starts_fresh(monkeypatch):
    import api.security as sec
    clock = [1000.0]
    monkeypatch.setattr(sec.time, "monotonic", lambda: clock[0])
    f = sec.FailedCodes(limit=30, window_s=600, lockout_s=120)
    for _ in range(30):
        clock[0] += 1
        f.record("1.2.3.4")
    with pytest.raises(sec.HTTPException) as e:
        f.check("1.2.3.4")
    assert e.value.status_code == 429 and "wait 2 min" in e.value.detail
    clock[0] += 61
    with pytest.raises(sec.HTTPException) as e:
        f.check("1.2.3.4")
    assert "wait 1 min" in e.value.detail
    clock[0] += 60
    f.check("1.2.3.4")                                   # lockout over
    f.record("1.2.3.4")                                  # a typo after the lockout doesn't re-lock: the count restarted
    f.check("1.2.3.4")


def test_failures_older_than_the_window_dont_count(monkeypatch):
    import api.security as sec
    clock = [1000.0]
    monkeypatch.setattr(sec.time, "monotonic", lambda: clock[0])
    f = sec.FailedCodes(limit=30, window_s=600, lockout_s=120)
    for _ in range(29):
        f.record("1.2.3.4")
    clock[0] += 601
    f.record("1.2.3.4")                                  # the 29 earlier ones have expired
    f.check("1.2.3.4")


def test_forwarded_for_cannot_dodge_the_limit():
    """Behind Cloudflare the IP comes from CF-Connecting-IP; a caller-supplied X-Forwarded-For changes nothing."""
    c = _locked_app()
    for i in range(30):
        c.post("/api/login", json={"code": "x"}, headers={"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": f"10.0.0.{i}"})
    r = c.post("/api/login", json={"code": "x"}, headers={"cf-connecting-ip": "203.0.113.9", "x-forwarded-for": "10.9.9.9"})
    assert r.status_code == 429


def test_access_code_with_surrounding_spaces_is_accepted():
    c = _locked_app()
    assert c.post("/api/login", json={"code": "  ridge-test \n"}).status_code == 200
    assert c.get("/api/meta").status_code == 200                        # the cookie holds the trimmed code
    assert c.get("/api/meta", headers={"x-access-code": " ridge-test "}).status_code == 200
    assert c.post("/api/login", json={"code": "ridge test"}).status_code == 401   # inner spaces still matter



def test_page_links_assets_by_content_hash_and_is_not_cached(client):
    """Deploy finding: Cloudflare's edge served the previous app.js for hours. Versioned links make that impossible."""
    import hashlib, re
    from core.config import ROOT
    r = client.get("/")
    assert r.headers["cache-control"] == "no-cache"
    for name in ("app.js", "styles.css"):
        v = hashlib.sha256((ROOT / "web" / name).read_bytes()).hexdigest()[:10]
        assert f'"/static/{name}?v={v}"' in r.text
    assert not re.search(r'"/static/(app\.js|styles\.css)"', r.text)
    assert client.get(f"/static/app.js?v=anything").status_code == 200
