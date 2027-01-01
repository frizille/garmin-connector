"""Opt-in, read-only iOS bridge. No health samples are persisted server-side."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
import hashlib
import hmac
import math
import re
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

HEX = re.compile(r"[0-9a-f]{64}\Z")
CALLBACK = re.compile(r"https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]+\Z")
STABLE_CALLBACK = "https://chatgpt.com/connector_platform_oauth_redirect"


def chatgpt_redirects(secret):
    """Only a single exact ChatGPT callback explicitly configured by the owner."""
    uri = secret.get("chatgpt_redirect_uri", "")
    if isinstance(uri, str) and (uri == STABLE_CALLBACK or CALLBACK.fullmatch(uri)):
        return [uri]
    return []


def normalize_day(raw, day, zone):
    """Translate only known fields; never synthesize missing readings."""
    start = datetime.combine(day, time.min, zone)
    end = datetime.combine(day + timedelta(days=1), time.min, zone)
    start_ms, end_ms = int(start.timestamp()*1000), int(end.timestamp()*1000)
    result = {"date": day.isoformat(), "start_ms": start_ms, "end_ms": end_ms,
              "resting_bpm": None, "samples": []}
    if raw is None:
        return result
    if not isinstance(raw, dict) or raw.get("calendarDate") != day.isoformat():
        raise ValueError("unexpected Garmin response")
    def valid_bpm(value):
        return type(value) in (int, float) and math.isfinite(value) and 0 < value <= 300
    resting = raw.get("restingHeartRate")
    if resting is not None and resting != 0:
        if not valid_bpm(resting):
            raise ValueError("invalid resting heart rate")
        result["resting_bpm"] = resting
    rows = raw.get("heartRateValues")
    if rows is None or rows == []:
        return result
    descriptors = raw.get("heartRateValueDescriptors")
    if not isinstance(rows, list) or not isinstance(descriptors, list):
        raise ValueError("invalid series")
    indices = {}
    for item in descriptors:
        if not isinstance(item, dict) or type(item.get("index")) is not int or item["index"] < 0:
            raise ValueError("invalid descriptor")
        key, idx = item.get("key"), item["index"]
        if not isinstance(key, str) or key in indices or idx in indices.values():
            raise ValueError("ambiguous descriptor")
        indices[key] = idx
    ti, hi = indices["timestamp"], indices["heartrate"]
    readings = {}
    for row in rows:
        if not isinstance(row, list) or len(row) <= max(ti, hi):
            raise ValueError("invalid sample")
        ts, hr = row[ti], row[hi]
        if hr is None or hr == 0:
            continue
        # Garmin's intraday series uses Unix epoch milliseconds. Allow a
        # neighboring local day for travel/time-zone boundaries, not arbitrary dates.
        if type(ts) is not int or not start_ms - 86400000 <= ts < end_ms + 86400000 or not valid_bpm(hr):
            raise ValueError("invalid sample value")
        if ts in readings and readings[ts] != hr:
            raise ValueError("conflicting Garmin samples")
        readings[ts] = hr
    result["samples"] = [{"timestamp_ms": ts, "bpm": hr} for ts, hr in sorted(readings.items())]
    return result


def fetch_garmin_day(day, api_key):
    from garmin_personal_mcp import garmin_client
    return garmin_client.call(lambda c: c.get(
        "/wellness-service/wellness/dailyHeartRate", params={"date": day.isoformat()}
    ), api_key=api_key)


def make_bridge_handler(secrets, timezone, fetch_day=fetch_garmin_day, today=None):
    zone = ZoneInfo(timezone)
    def reply(data, status=200):
        return JSONResponse(data, status_code=status,
                            headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
    async def handler(request):
        try:
            secret = await run_in_threadpool(secrets.get)
            configured = secret.get("health_bridge_token_sha256", "")
        except Exception:
            return reply({"error": "unavailable"}, 503)
        if not isinstance(configured, str) or not HEX.fullmatch(configured):
            return reply({"error": "not_found"}, 404)
        # No API key in URL, body, log or response. A random 256-bit bridge
        # token is scoped solely to this route, and only its digest is stored.
        header = request.headers.get("authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        if not HEX.fullmatch(token) or not hmac.compare_digest(
            hashlib.sha256(token.encode("ascii")).hexdigest(), configured
        ):
            return reply({"error": "unauthorized"}, 401)
        key = secret.get("garmin_api_key")
        if not isinstance(key, str) or not key or key == "REPLACE_ME":
            return reply({"error": "unavailable"}, 503)
        try:
            dates = request.query_params.getlist("date")
            if len(dates) != 1 or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dates[0]):
                raise ValueError()
            day = date.fromisoformat(dates[0])
            now = today() if today is not None else datetime.now(zone).date()
            if day > now or day < now - timedelta(days=365*10):
                raise ValueError()
        except (ValueError, OverflowError):
            return reply({"error": "invalid_date"}, 400)
        try:
            raw = await run_in_threadpool(fetch_day, day, key)
            return reply(normalize_day(raw, day, zone))
        except Exception:
            # Never expose upstream response bodies, identifiers, or credentials.
            return reply({"error": "upstream_unavailable"}, 502)
    return handler
