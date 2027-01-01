# Connect ChatGPT directly to Garmin

This uses the same private, read-only MCP endpoint as Claude. It does not depend
on Apple Health, the iPhone companion, or the bridge's bearer token. Garmin
credentials remain in AWS Secrets Manager.

## Deployment prerequisite

Review and test the v2 feature branch; deploy the updated Lambda only after
the regression suite passes and the owner approves production deployment.
See [HEALTH_BRIDGE.md](HEALTH_BRIDGE.md). No iOS build is needed for this part.

Get the existing CloudFormation stack output named **ConnectorUrl**, ending in
`/mcp`. In AWS CloudShell:

```sh
aws cloudformation describe-stacks --stack-name garmin-connector --region us-east-1 \
  --query "Stacks[0].Outputs[?OutputKey=='ConnectorUrl'].OutputValue" --output text
```

Use the region in which the original stack is deployed if different.

Run the optional, read-only discovery preflight from the repository:

```sh
python3 scripts/check_chatgpt_mcp.py 'https://YOUR-GATEWAY/mcp'
```

It checks that unauthenticated MCP requests are rejected, resource metadata
matches the exact MCP URL, OAuth discovery is same-origin, dynamic client
registration is advertised, and PKCE S256/public client exchange are available.
It does not register OAuth clients or query health records. A pass is not an
end-to-end compatibility claim.

## Private app in ChatGPT

1. On ChatGPT web, visit [Plugins](https://chatgpt.com/plugins).
2. Select **+ → Add custom MCP server**. Name it **Garmin Connect (Private)**.
   Description: Read-only access to my Garmin Connect activity and health data.
3. Set the server URL to the existing **ConnectorUrl**. Choose OAuth
   authentication and **dynamic client registration (DCR)** when offered;
   do not enter the upstream GitHub OAuth client ID/secret or Garmin API key.
   The gateway is the MCP authorization server; GitHub is its upstream
   identity provider. Do not select a mixed or unauthenticated access mode.
4. In the MCP server management/setup page copy the exact ChatGPT OAuth redirect
   URI. For an authorization server without RFC 9207 issuer identification,
   this is normally callback-specific, not the stable redirect. Do not guess or
   use a wildcard. The already-deployed FastMCP version's discovery and
   authorization responses determine the supported callback mode.
5. In AWS Secrets Manager edit the existing connector app secret: add
   `chatgpt_redirect_uri` with that exact URI. Preserve all other fields.
   No health bridge key is necessary for ChatGPT. Reload the Lambda using
   the existing `./reload.sh` script and retry app creation if the first attempt
   failed because the callback wasn't yet allowlisted.
6. Create the plugin, review permissions, install/enable it only in your
   personal workspace, and authenticate with the same allowlisted GitHub
   account. Do not submit the app for public distribution.
7. Select the installed Garmin app in a conversation using @. First ask:
   **"Use Garmin Connect (Private) to call garmin_connector_status."**
   A successful result verifies authenticated MCP access, not Garmin API access.
8. Then ask: **"Use Garmin Connect (Private) to retrieve my resting heart rate
   for December 15, 2026."** Verify against Garmin Connect. Test another
   permitted read tool, such as activities or daily summary.

If the ChatGPT creation screen does not expose an exact callback before the
first registration attempt, capture the callback shown in its management or
OAuth error screen and configure it before retrying. Do not broaden the allowlist.
If callback-specific DCR or resource/issuer validation fails, stop and inspect
the OAuth flow; do not disable authentication or weaken token validation.

ChatGPT's controls may vary with account/workspace availability. If the custom
MCP option is unavailable, the server code alone cannot install the private app.

## Security and limitations

Every Garmin tool advertises OAuth-only access with the existing minimal
`read:user` scope; FastMCP and the GitHub account allowlist enforce access on
the server. `garmin_connector_status` is an authenticated read-only probe;
it returns no account identifiers, keys, or health records. The existing
Claude callbacks remain supported. Revocation and upstream key rotation use
the original existing procedures.

This is a private connection. Authenticated query results will be sent to
ChatGPT when you request them, but are not stored by the gateway. The gateway
does not grant ChatGPT permission to mutate Garmin data. Live OAuth and Garmin
API access must be tested against the deployed server before declaring this
connection operational.

References:
- [Add custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server)
- [ChatGPT OAuth requirements](https://developers.openai.com/plugins/build/auth)
