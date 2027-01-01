"""Read-only OAuth discovery preflight for a deployed private MCP endpoint.

No credentials, registration, health requests, or redirects. This is not an
end-to-end OAuth test. The actual OAuth session must be verified in ChatGPT.
"""
import argparse
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def origin(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Expected an HTTPS URL without credentials or fragments")
    return parsed.scheme, parsed.netloc


def request(method, url, body=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = Request(url, data=json.dumps(body).encode() if body is not None else None,
                  method=method, headers=headers)
    try:
        response = build_opener(NoRedirect()).open(req, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        content = response.read(65537)
        if len(content) > 65536:
            raise ValueError("Discovery response too large")
        try:
            parsed = json.loads(content)
        except (ValueError, UnicodeError):
            parsed = None
        return response.code, response.headers, parsed


def preflight(url, send=request):
    gateway = origin(url)
    parsed = urlsplit(url)
    if parsed.path != "/mcp" or parsed.query:
        raise ValueError("Use the exact ConnectorUrl ending in /mcp")
    status, headers, _ = send("POST", url, {
        "jsonrpc":"2.0", "id":1, "method":"tools/list", "params":{}
    })
    if status != 401:
        raise ValueError("Unauthenticated MCP must return 401")
    challenge = headers.get("WWW-Authenticate", headers.get("www-authenticate", ""))
    match = re.search(r'resource_metadata="([^"]+)"', challenge, re.I)
    if not match or origin(match[1]) != gateway:
        raise ValueError("Missing same-origin OAuth protected-resource metadata URL")
    status, _, resource = send("GET", match[1])
    if status != 200 or not isinstance(resource, dict) or resource.get("resource") != url:
        raise ValueError("Protected-resource metadata does not identify exact MCP URL")
    issuers = resource.get("authorization_servers")
    if not isinstance(issuers, list) or len(issuers) != 1 or origin(issuers[0]) != gateway:
        raise ValueError("Expected the existing same-origin authorization server")
    issuer = issuers[0]
    if issuer.rstrip("/") != f"{gateway[0]}://{gateway[1]}":
        raise ValueError("Expected gateway root issuer")
    status, _, meta = send("GET", issuer.rstrip("/") + "/.well-known/oauth-authorization-server")
    if status != 200 or not isinstance(meta, dict) or meta.get("issuer") != issuer:
        raise ValueError("Authorization issuer metadata mismatch")
    for field in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if not isinstance(meta.get(field), str) or origin(meta[field]) != gateway:
            raise ValueError("Missing same-origin " + field)
    if "S256" not in meta.get("code_challenge_methods_supported", []):
        raise ValueError("PKCE S256 is missing")
    if "none" not in meta.get("token_endpoint_auth_methods_supported", []):
        raise ValueError("Public OAuth client token exchange is not advertised")
    scopes = meta.get("scopes_supported")
    if scopes is not None and "read:user" not in scopes:
        raise ValueError("Expected read:user scope")
    return {"oauth_discovery": "passed", "resource": url, "issuer": issuer,
            "dcr": True, "pkce_s256": True, "live_oauth_and_garmin_test": "pending",
            "issuer_identification_advertised": meta.get("authorization_response_iss_parameter_supported") is True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connector_url")
    args = parser.parse_args()
    try:
        print(json.dumps(preflight(args.connector_url), indent=2))
    except Exception as exc:
        parser.exit(1, "Preflight failed: " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__) + "\n")
