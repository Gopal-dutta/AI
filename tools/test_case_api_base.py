"""Offline check for backend.api.case_api._api_base URL normalisation."""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from backend.api import case_api as c

CASES = [
    ("http://akg1.itinfras.in/swagger/index.html", "http://akg1.itinfras.in"),
    ("http://akg1.itinfras.in/", "http://akg1.itinfras.in"),
    ('"http://10.0.0.5:8081/"', "http://10.0.0.5:8081"),
    ("akg1.itinfras.in", "http://akg1.itinfras.in"),
    ("http://akg1.itinfras.in/api", "http://akg1.itinfras.in"),
    ("", c.AKG_API_DEFAULT),
]
for raw, exp in CASES:
    os.environ["AKG_WEBSITE_API"] = raw
    got = c._api_base()
    assert got == exp, (raw, got, exp)
os.environ.pop("AKG_WEBSITE_API", None)
assert c._api_base() == c.AKG_API_DEFAULT
assert c._api_timeout() == 10
os.environ["AKG_API_TIMEOUT"] = "junk"
assert c._api_timeout() == 10
print("case_api base URL checks passed")
