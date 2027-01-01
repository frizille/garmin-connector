import hashlib
import sys
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from health_bridge import normalize_day, make_bridge_handler, chatgpt_redirects

DAY = date(2026, 12, 15)
ZONE = ZoneInfo("America/New_York")
TS = int(datetime(2026, 12, 15, 12, tzinfo=ZONE).timestamp()*1000)
TOKEN = "a"*64
DIGEST = hashlib.sha256(TOKEN.encode()).hexdigest()
RAW = {"calendarDate": DAY.isoformat(), "restingHeartRate": 72,
       "heartRateValueDescriptors": [{"key":"heartrate","index":1},{"key":"timestamp","index":0}],
       "heartRateValues": [[TS, 80], [TS+120000, None], [TS,80]]}

class Secrets:
    def __init__(self, data): self.data = data
    def get(self): return self.data

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.secret = Secrets({"health_bridge_token_sha256":DIGEST, "garmin_api_key":"mock"})
        def fetch(day, key):
            self.calls.append((day,key))
            return RAW
        self.client = TestClient(Starlette(routes=[Route("/v1/health/heart-rate",
            make_bridge_handler(self.secret, "America/New_York", fetch, lambda:date(2027,1,1)))]))
    def get(self, token=TOKEN, day=DAY.isoformat()):
        return self.client.get("/v1/health/heart-rate", params={"date":day},
                               headers={"Authorization":"Bearer "+token})
    def test_authorized(self):
        r = self.get()
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["resting_bpm"], 72)
        self.assertEqual(r.json()["samples"], [{"timestamp_ms":TS, "bpm":80}])
        self.assertEqual(r.headers["cache-control"], "no-store")
        self.assertEqual(self.calls, [(DAY,"mock")])
    def test_wrong_token(self):
        self.assertEqual(self.get("b"*64).status_code,401)
        self.assertEqual(self.calls,[])
    def test_disabled(self):
        self.secret.data.pop("health_bridge_token_sha256")
        self.assertEqual(self.get().status_code,404)
        self.assertEqual(self.calls,[])
    def test_rotation(self):
        self.secret.data["health_bridge_token_sha256"] = hashlib.sha256(("b"*64).encode()).hexdigest()
        self.assertEqual(self.get().status_code,401)
        self.assertEqual(self.get("b"*64).status_code,200)
    def test_invalid_date(self):
        for day in ["2026-02-31","2026-1-1","2027-01-02","2001-01-01"]:
            self.assertEqual(self.get(day=day).status_code,400)
        self.assertEqual(self.calls,[])
    def test_missing_data(self):
        self.assertEqual(normalize_day(None,DAY,ZONE)["samples"],[])
        self.assertIsNone(normalize_day(None,DAY,ZONE)["resting_bpm"])
    def test_schema_rejected(self):
        with self.assertRaises(ValueError):
            normalize_day(dict(RAW, calendarDate="2026-12-14"),DAY,ZONE)
        with self.assertRaises(ValueError):
            normalize_day(dict(RAW,heartRateValues=[[TS,80],[TS,90]]),DAY,ZONE)
    def test_descriptor_order(self):
        raw = dict(RAW,heartRateValueDescriptors=[{"key":"timestamp","index":1},{"key":"heartrate","index":0}],heartRateValues=[[80,TS]])
        self.assertEqual(normalize_day(raw,DAY,ZONE)["samples"],[{"timestamp_ms":TS,"bpm":80}])
    def test_dst(self):
        result = normalize_day(None,date(2026,11,1),ZONE)
        self.assertEqual(result["end_ms"]-result["start_ms"],25*3600000)
    def test_error_redacted(self):
        def fail(*args): raise RuntimeError("private secret health data")
        c = TestClient(Starlette(routes=[Route("/v1/health/heart-rate",make_bridge_handler(
            self.secret,"America/New_York",fail,lambda:date(2027,1,1)))]))
        r = c.get("/v1/health/heart-rate",params={"date":DAY.isoformat()},headers={"Authorization":"Bearer "+TOKEN})
        self.assertEqual(r.status_code,502)
        self.assertNotIn("private",r.text)
    def test_chatgpt_redirect(self):
        self.assertEqual(chatgpt_redirects({"chatgpt_redirect_uri":"https://chatgpt.com/connector/oauth/abc_12"}),["https://chatgpt.com/connector/oauth/abc_12"])
        for uri in ["https://chatgpt.com.evil.org/connector/oauth/x","https://chatgpt.com/connector/oauth/*","https://chatgpt.com/connector/oauth/x?extra=1"]:
            self.assertEqual(chatgpt_redirects({"chatgpt_redirect_uri":uri}),[])

if __name__ == "__main__":
    unittest.main()
