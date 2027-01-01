import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from check_chatgpt_mcp import preflight

BASE = "https://gateway.example"
URL = BASE + "/mcp"
RESOURCE = BASE + "/.well-known/oauth-protected-resource/mcp"
METADATA = BASE + "/.well-known/oauth-authorization-server"


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.responses = {
            ("POST",URL): (401, {"WWW-Authenticate":f'Bearer resource_metadata="{RESOURCE}"'},None),
            ("GET",RESOURCE): (200, {}, {"resource":URL,"authorization_servers":[BASE]}),
            ("GET",METADATA): (200, {}, {"issuer":BASE,"authorization_endpoint":BASE+"/authorize",
                "token_endpoint":BASE+"/token","registration_endpoint":BASE+"/register",
                "code_challenge_methods_supported":["S256"],
                "token_endpoint_auth_methods_supported":["none"],"scopes_supported":["read:user"]}),
        }

    def send(self, method, url, body=None):
        return self.responses[(method,url)]

    def test_pass(self):
        self.assertEqual(preflight(URL,self.send)["oauth_discovery"],"passed")

    def test_mismatched_resource(self):
        self.responses[("GET",RESOURCE)][2]["resource"] = BASE
        with self.assertRaises(ValueError): preflight(URL,self.send)

    def test_protection(self):
        self.responses[("POST",URL)] = (200,{}, {})
        with self.assertRaises(ValueError): preflight(URL,self.send)

    def test_offsite_metadata(self):
        self.responses[("POST",URL)] = (401,{"WWW-Authenticate":'Bearer resource_metadata="https://elsewhere.example" '},None)
        with self.assertRaises(ValueError): preflight(URL,self.send)

    def test_pkce(self):
        self.responses[("GET",METADATA)][2]["code_challenge_methods_supported"] = ["plain"]
        with self.assertRaises(ValueError): preflight(URL,self.send)

    def test_public_client(self):
        self.responses[("GET",METADATA)][2]["token_endpoint_auth_methods_supported"] = ["client_secret_post"]
        with self.assertRaises(ValueError): preflight(URL,self.send)
