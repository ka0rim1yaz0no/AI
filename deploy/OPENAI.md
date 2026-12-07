# Local-only AI on this Hostinger deployment

This Hostinger site runs chat and image inference on its existing VPS. A root-owned `/etc/aissistly/local-only` lock blocks metered model requests in the application, queue and outbound transport. Service restarts preserve the lock, and the Hostinger release script enforces it again before activation. A stray API key, provider setting or visitor request cannot enable external inference. Existing VPS billing continues under the owner’s existing plan.

Check `/api/status` on the public site. It reports `costPolicy: "local-only"`, `externalAIAvailable: false` and `externalImagesAvailable: false`. Checking this status incurs no model usage. Research still reads public publisher records, and prices, rankings and arithmetic remain tied to their source evidence.

## Optional integration on a separate installation

The repository includes an inactive OpenAI Responses adapter for separately operated installations that deliberately permit metered access. Default installations deny metered requests. The following configuration applies only to a different installation without the Hostinger lock.

## Account and billing

The API uses a server-side key and bills the API organization. Eligible paid ChatGPT Pro subscribers can claim promotional API credits in **ChatGPT → Settings → Billing** and link an eligible API organization. Check the linked organization’s credit balance, grant expiration and payment settings before enabling public use. Ordinary API rates can apply when available credits run out. A ChatGPT login on the visitor’s device does not authorize this website’s API usage. [OpenAI’s subscription credit terms](https://help.openai.com/en/articles/20001626-api-credits-benefit-for-eligible-chatgpt-subscriptions) · [API quickstart](https://developers.openai.com/api/docs/quickstart)

The default model is the pinned `gpt-5.4-mini-2026-03-17` snapshot. It accepts text and images, supports structured responses and defaults to no reasoning effort. OpenAI describes this model as suitable for high-volume workloads. Actual response times depend on project limits, submitted content and service conditions. [Model capabilities and pricing](https://developers.openai.com/api/docs/models/gpt-5.4-mini)

## Configure a separately operated instance

If separately authorizing API use, create a dedicated project API key with permission to create Responses. Set the values below in that instance’s server-side secret store. Keep credentials out of chat messages, browser storage, client JavaScript, source control and shell command history.

```dotenv
AISSISTLY_COST_POLICY=allow-metered-api
AISSISTLY_AI_PROVIDER=openai
OPENAI_API_KEY=replace_in_the_server_editor
AISSISTLY_OPENAI_IMAGES=0
AISSISTLY_OPENAI_TIMEOUT=15
AISSISTLY_OPENAI_CALLS_PER_HOUR=30
```

Restart that separate service, then check its `/api/status`. The status check reads local configuration only. Testing a real inference consumes API usage. Image processing requires `AISSISTLY_OPENAI_IMAGES=1`. Removing the explicit metered cost policy restores local-only behavior.

The service accepts a compatible GPT model override through `AISSISTLY_OPENAI_MODEL`. Choose a Responses model with structured-output support and image-input support if images are enabled. Configure the API project’s rate and model permissions independently.

## Privacy and limits

A submitted message must include `allowExternalAi: true` to use OpenAI. For an ordinary conversation, the app sends the current visible message and up to two previously shared general exchanges from the same private chat and direction. Local-only turns, saved report context, other workspaces and previous images stay on the server. The server sends the current image only when the operator has enabled images and the visitor has selected OpenAI for that turn. Short-name checks and image-identity checks use only the current input.

The app sends HTTPS requests to `api.openai.com/v1/responses` with `store: false` and no external tools. OpenAI’s API data policy describes its default training policy, abuse-monitoring retention and exceptions. The response setting alone does not provide Zero Data Retention. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

Each app process permits two concurrent OpenAI requests and 30 attempted requests per rolling hour by default. Each answer has a 500-token output limit. Busy or unavailable requests fall back to an available local inference slot. The external wait defaults to 15 seconds, with an operator range of 3–30 seconds. The local fallback waits up to half a second for capacity and has a 25-second request timeout. Authentication failures, provider rate limits and server errors trigger a one-minute cooldown. The app sends one external attempt per eligible invocation. The in-memory rate counters restart with the process and do not represent a monetary spending limit. Provider usage may accrue for a request that times out on this server.

Use `python -m unittest discover -s server -p test_openai_provider.py` to check consent, private history, photo scope, the fixed API destination, quotas, fallback and response parsing with a mocked transport. The test makes no paid request.
