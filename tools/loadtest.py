"""Einfacher Lasttest: simuliert N Gaeste (Login, Bootstrap, wiederholtes Polling, gelegentlich Chat).

Aufruf: python3 tools/loadtest.py http://127.0.0.1:8000 admin PASSWORT [anzahl]
Legt Testgaeste an (Namen 'Load Test N'). Nur gegen eine Testinstanz verwenden, danach Gaeste im Admin loeschen.
"""
import base64, http.cookiejar, json, statistics, sys, threading, time, urllib.request

base, user, pw = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
n = int(sys.argv[4]) if len(sys.argv) > 4 else 110
auth = "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()


def adm(path, data=None, ctype="application/json"):
    req = urllib.request.Request(base + path, data=data, method="POST" if data else "GET",
                                 headers={"Authorization": auth, "X-Requested-With": "fetch", "Content-Type": ctype})
    return json.loads(urllib.request.urlopen(req).read())


csv = "name;company;role;email;internal;listed\n" + "\n".join(
    f"Load Test {i};Test Co;Tester;loadtest{i}@example.invalid;no;no" for i in range(n))
adm("/admin/api/guests/import", csv.encode(), "text/plain")
guests = [g for g in adm("/admin/api/guests") if g["name"].startswith("Load Test ")]
lat, errs = [], []


def client(g):
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    try:
        op.open(g["link"])
        op.open(base + "/api/bootstrap").read()
        for i in range(6):
            t = time.time()
            op.open(base + "/api/live").read()
            lat.append(time.time() - t)
            if i % 3 == 0:
                op.open(urllib.request.Request(base + "/api/chat", data=json.dumps({"text": "load test"}).encode(), method="POST",
                                               headers={"X-Requested-With": "fetch", "Content-Type": "application/json"})).read()
            time.sleep(0.5)
    except Exception as e:
        errs.append(str(e))


t0 = time.time()
ths = [threading.Thread(target=client, args=(g,)) for g in guests]
[t.start() for t in ths]
[t.join() for t in ths]
lat.sort()
print(f"guests={len(guests)} requests={len(lat)} errors={len(errs)} {errs[:2]}")
if lat:
    print("p50 %.0f ms, p95 %.0f ms, max %.0f ms, duration %.1f s" % (
        statistics.median(lat) * 1000, lat[int(len(lat) * .95)] * 1000, lat[-1] * 1000, time.time() - t0))
