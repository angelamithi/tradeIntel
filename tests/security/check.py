"""Reads the report of ZAP and decides. ZAP calls it an injection when two attacks get different answers, and our
refusals name the field and the reason, so they differ. This sends each attack again. No finding is:
- refused before anything was looked up (422, or 403 without the right)
- a search that answers the attack exactly like a word that nobody ever used
The rest ends with an error, except for what ACCEPTED explains. Usage: python3 check.py zap.json "Bearer ..."
"""

import collections
import json
import sys
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urlsplit

ACCEPTED = {
    "10055": "style-src 'unsafe-inline', see docs/reviews/phase-9-security-review.md",
}
report, authorization = sys.argv[1:3]


def ask(method: str, url: str, body: str | None = None) -> tuple[int, bytes]:
    headers = {"Authorization": authorization, "Content-Type": "application/json"}
    request = urllib.request.Request(url.replace(" ", "%20"), body.encode() if body else None, headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:  # noqa: S310 # nosec B310
            return answer.status, answer.read()
    except urllib.error.HTTPError as refused:
        return refused.code, b""


def like_a_word(found: dict[str, str], answer: tuple[int, bytes]) -> bool:
    parts = urlsplit(found["uri"])
    query = parse_qsl(parts.query, keep_blank_values=True)
    if found["method"] != "GET" or found.get("param") not in dict(query):
        return False
    other = urlencode([(k, "zqxjzqxj" if k == found["param"] else v) for k, v in query])
    return ask("GET", parts._replace(query=other).geturl()) == answer


counts: collections.Counter[str] = collections.Counter()
open_findings = []
for site in json.load(open(report))["site"]:
    for alert in site["alerts"]:
        if int(alert["riskcode"]) < 2:
            continue
        if alert["pluginid"] in ACCEPTED:
            counts[f"accepted: {alert['name']}"] += len(alert["instances"])
            continue
        for found in alert["instances"]:
            answer = ask(found["method"], found["uri"], found.get("request-body"))
            status = answer[0]
            if status in (403, 422):
                counts[f"refused with {status}: {alert['name']}"] += 1
            elif status in (200, 404) and like_a_word(found, answer):
                counts[f"only an unknown word: {alert['name']}"] += 1
            else:
                line = f"{alert['name']} ({alert['riskdesc']}): {found['method']} {found['uri']} {found.get('param')} -> {status}"
                open_findings.append(line)
for name, count in sorted(counts.items()):
    print(f"{count:5} {name}")
print(*open_findings, sep="\n")
sys.exit(1 if open_findings else 0)
