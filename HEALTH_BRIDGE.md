# v2: Apple Health bridge and optional ChatGPT callback

Development preview. Existing MCP tools and Garmin credentials remain read-only.
This branch does not change the production stack or existing CloudFormation
secret-generation configuration. The bridge route is disabled by default.

## Test and deploy

From the existing repository in AWS CloudShell, review the development branch
and run the existing full test suite in a Python 3.13 environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r src/requirements.txt pytest httpx
pytest -q tests
```

Following review and approval, run `./build.sh` **before** deploying with
`./deploy.sh <your-github-username>` to avoid reusing an old package. Verify
the CloudFormation change set and /healthz. The existing deployment script
targets the production stack; do not run it before approval.

### Enable the iPhone route

1. Generate a random, 256-bit token privately on your Mac (not in a chat,
   GitHub issue, or shared shell). The following prints the token and digest;
   copy the token to your private password manager and the digest to AWS:

   ```sh
   python3 -c 'import secrets,hashlib; t=secrets.token_hex(32); print("Token:",t); print("SHA256:",hashlib.sha256(t.encode()).hexdigest())'
   ```

2. In AWS Secrets Manager, edit the existing connector app secret. **Preserve
   all existing keys and values.** Add the field `health_bridge_token_sha256`
   with the 64-character lowercase SHA-256 digest, not the raw token. Do not
   modify the CloudFormation GenerateSecretString block.
3. Reload or wait for the secret cache TTL (normally 10 minutes). The bridge
   accepts only the separate token for this route. Revoke or rotate it by
   removing/changing the digest and reloading the function. The Garmin API
   key is never sent to the iPhone.

### API contract

`GET /v1/health/heart-rate?date=YYYY-MM-DD`

Authorization: Bearer followed by the bridge token. One calendar day per
request, at most 10 years of lookback or less depending on Garmin retention.
No caching, no arbitrary upstream paths, no write routes, and no persistent
health data. Response fields: date, start_ms/end_ms local calendar-day
boundaries as epoch milliseconds, resting_bpm (nullable), samples
(timestamp_ms and bpm). Null/empty Garmin records yield empty samples;
malformed upstream data and fetch failures return 502, not invented readings.
Disabled returns 404, wrong token 401, invalid date 400.

The endpoint uses Garmin's documented dailyHeartRate operation via the same
pinned client as the existing MCP server. The parser uses Garmin's declared
series descriptors; it rejects unfamiliar or conflicting samples. Verify the
actual Personal API payload and historical retention on the first authorized
device test.

## iOS

See [ios/README.md](ios/README.md).

## Optional ChatGPT MCP compatibility

See [CHATGPT.md](CHATGPT.md) for the complete private app setup, discovery preflight, and authenticated test queries. No iOS app is needed for direct ChatGPT access.

The existing OAuth redirect allowlist remains unchanged unless the optional
`chatgpt_redirect_uri` field is added to the existing Secrets Manager JSON.
Set it to the **exact** callback shown in your ChatGPT MCP server management
page. Only the official chatgpt.com callback forms are accepted; wildcards
are not allowed. Reload after changing this startup configuration.
ChatGPT requires additional OAuth metadata/resource validation; an exact
callback allowlist alone is not evidence of full compatibility. Test the
full authorization, discovery and read-only tool flow before declaring support.
The Claude connector continues to use its existing callbacks and account
allowlist. No health data has been shared with ChatGPT by this code change.

References: [Garmin Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api/),
[Garmin API operations](https://developer.garmin.com/gc-developer-program/personal/swagger-docs),
[Apple HealthKit](https://developer.apple.com/documentation/xcode/configuring-healthkit-access),
[Apple background tasks](https://developer.apple.com/documentation/backgroundtasks/choosing-background-strategies-for-your-app),
[OpenAI OAuth requirements](https://developers.openai.com/plugins/build/auth).
