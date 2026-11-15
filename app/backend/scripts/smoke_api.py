"""API 冒烟：登录→改密→地图状态→可见性→写操作→409→导入导出。"""
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:8000"


def call(method, path, token=None, body=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data=data, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main():
    # 1. login
    s, r = call("POST", "/api/auth/login", body={"username": "admin", "password": "Admin@2026"})
    assert s == 200, (s, r)
    tok = r["token"]
    assert r["must_change_password"] is True
    print("login ok; must_change_password =", r["must_change_password"])

    # 2. forced password change gate
    s, r = call("GET", "/api/map/state?layer=leasing&floor=L1", token=tok)
    assert s == 403 and r["detail"]["code"] == "PASSWORD_CHANGE_REQUIRED", (s, r)
    print("forced-change gate ok")

    s, r = call("POST", "/api/auth/change-password", token=tok,
                body={"old_password": "Admin@2026", "new_password": "Admin@2026x"})
    assert s == 200, (s, r)
    tok = r["token"]
    print("change-password ok")

    # 3. map state per layer
    for layer in ("leasing", "tc", "conditions", "punchlist"):
        s, r = call("GET", f"/api/map/state?layer={layer}&floor=L1", token=tok)
        assert s == 200, (s, r)
        summ = r["summary"]
        states = {}
        for it in r["items"]:
            states[it["state"]] = states.get(it["state"], 0) + 1
        print(f"{layer}: items={len(r['items'])} summary={json.dumps(summ, ensure_ascii=False)} states={states}")

    # 4. viewer visibility: brand/area hidden
    s, r = call("POST", "/api/auth/login", body={"username": "viewer", "password": "View@2026"})
    vtok = r["token"]
    s, r = call("POST", "/api/auth/change-password", token=vtok,
                body={"old_password": "View@2026", "new_password": "View@2026x"})
    vtok = r["token"]
    s, r = call("GET", "/api/map/state?layer=leasing&floor=L1", token=vtok)
    assert s == 200
    it = r["items"][0]
    assert "brand_name" not in it and "area_m2" not in it, list(it.keys())
    assert "space_code" in it
    print("viewer field filtering ok; keys =", sorted(it.keys())[:8], "...")

    # 5. viewer write forbidden
    s, r = call("GET", "/api/spaces", token=vtok)
    assert s == 200
    uid = r["items"][0]["space_uid"]
    ver = r["items"][0]["version"]
    s, r = call("PATCH", f"/api/spaces/{uid}", token=vtok, body={"version": ver, "name": "x"})
    assert s == 403, (s, r)
    print("viewer write 403 ok")

    # 6. optimistic lock 409
    s, r = call("PATCH", f"/api/spaces/{uid}", token=tok, body={"version": ver + 99, "name": "x"})
    assert s == 409 and r["detail"]["code"] == "VERSION_CONFLICT", (s, r)
    print("optimistic lock 409 ok")

    # 7. node patch + reopen reason gate
    s, r = call("GET", f"/api/spaces/{uid}/nodes?layer=leasing", token=tok)
    assert s == 200, (s, r)
    node = next(n for n in r["nodes"] if n.get("version") is not None)
    nk = node["node_key"]
    s, r = call("PATCH", f"/api/spaces/{uid}/nodes/{nk}", token=tok,
                body={"version": node["version"], "status": "completed"})
    assert s == 200, (s, r)
    assert r["actual_date"], "completed 应自动填 actual_date"
    s, r = call("PATCH", f"/api/spaces/{uid}/nodes/{nk}", token=tok,
                body={"version": r["version"], "status": "in_progress"})
    assert s == 422 and r["detail"]["code"] == "REASON_REQUIRED", (s, r)
    s, r = call("PATCH", f"/api/spaces/{uid}/nodes/{nk}", token=tok,
                body={"version": node["version"] + 1, "status": "in_progress", "reason": "录入错误"})
    assert s == 200, (s, r)
    print("node patch + reopen-reason ok")

    # 8. svg served
    req = urllib.request.Request(BASE + "/api/map/svg/L1")
    req.add_header("Authorization", "Bearer " + tok)
    with urllib.request.urlopen(req, timeout=30) as resp:
        svg = resp.read().decode()
        assert "data-space-uid" in svg and "<style" not in svg
    print("release svg ok; bytes =", len(svg))

    print("ALL SMOKE TESTS PASSED")


if __name__ == "__main__":
    sys.exit(main())