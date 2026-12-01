#!/usr/bin/env python3
"""Connection check. Run:  python3 doctor.py   and paste the output."""
import platform, socket, ssl, sys, urllib.request
from pathlib import Path

HOST = "api.the-odds-api.com"
print("Python", sys.version.split()[0], "on", platform.platform())
p = {k: v for k, v in urllib.request.getproxies().items() if k in ("http", "https", "all")}
print("Proxies Python sees (env or Mac system settings):", p or "none")
for fam, name in ((socket.AF_UNSPEC, "any"), (socket.AF_INET, "IPv4"), (socket.AF_INET6, "IPv6")):
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(HOST, 443, fam, socket.SOCK_STREAM)})
        print(f"DNS {name}: OK {ips[:3]}")
    except Exception as e:
        print(f"DNS {name}: FAILED {e!r}")
for label, opener in (("default", urllib.request.build_opener()),
                      ("no proxy", urllib.request.build_opener(urllib.request.ProxyHandler({})))):
    try:
        r = opener.open(f"https://{HOST}/v4/sports?apiKey=test", timeout=15)
        print(f"HTTPS ({label}): status {r.status}")
    except urllib.error.HTTPError as e:
        print(f"HTTPS ({label}): reached server, status {e.code} (fine)")
    except Exception as e:
        print(f"HTTPS ({label}): FAILED {e!r}")
env = Path(__file__).with_name(".env")
if env.exists():
    line = next((l for l in env.read_text().splitlines() if l.startswith("ODDS_API_KEY=")), "")
    k = line.split("=", 1)[1].strip() if line else ""
    print(".env key:", f"found, {len(k)} characters" if k else "MISSING")
else:
    print(".env: not found next to doctor.py")
print("ssl:", ssl.OPENSSL_VERSION)
