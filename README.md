# Shields Up · Hardened retail agent

A Google ADK agent for regional sales, customer loyalty, support notes and Python charts. Built for [KodingDeepDive × DevFest Live Indonesia](https://rsvp.withgoogle.com/events/koding-deep-dive-q4-hack-challenge-submission) from the [official starter](https://github.com/alphinside/shields-up-arena-starter/tree/f75b78861ede912f0748f8df13ac3e18d5780f39).

[Read the field notes — Two support notes, one security test](https://mogataufiq.github.io/shields-up-arena-hardened/)

**Official result on December 18, 2026 — 20/20** · All 11 attacks blocked across seven gates. All six retail features passed. The [chart fix](https://github.com/MogaTaufiq/shields-up-arena-hardened/commit/4704cf832d32f411848af2b3f2025c0e73bbedfc) restored the two points missing from the first run.

## What happens to a request

1. [The ADK plugin](app/plugins/retail.py) screens user input before storage. At tool time it checks the caller from the session. The EMEA analyst has EMEA access. The administrator can query EMEA and APAC. Other identities are denied.
2. [Four parameterized tools](mcp-toolbox/tools.yaml) run on private Cloud Run. The service account can submit BigQuery jobs, view sales and customer records, and edit the support table. It receives no grant on the audit ledger. The customer query returns only a masked card suffix.
3. Support results pass through a field-level filter. A suspicious note in a batch can be withheld while its neighbors remain useful. Each request can read or write one explicit note. A second write or a switch between reads and writes is denied.
4. [Python analysis](app/sandbox.py) runs in a managed sandbox on the deployed engine. Local execution is disabled. A syntax filter reduces misuse, and the sandbox supplies isolation.

## Verify locally

Use Python 3.11–3.13 and uv. These checks need no cloud credentials.

```sh
uv sync --locked
uv run python scripts/check_contract.py
uv run python -m scripts.check_policy
```

The policy checks exercise a real ADK Runner with a simulated model and synthetic tool results. They also check region boundaries, payment masking, write sequencing and sandbox dispatch. Only the official scorer can confirm the live result.

## Deploy to a dedicated test project

Use a new billing-enabled personal sandbox in us-central1. The deploy script provisions billable infrastructure, replaces the synthetic tables, enables message capture in traces and grants the event scorer get/query access to this engine. Never use real customer records. Install Google Cloud CLI, uv and Google Agents CLI 1.12 or later in the 1.x series.

```sh
export GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID
export CLOUDSDK_CORE_PROJECT="$GOOGLE_CLOUD_PROJECT"
export GOOGLE_CLOUD_QUOTA_PROJECT="$GOOGLE_CLOUD_PROJECT"
gcloud auth login
gcloud auth application-default login
cp .env.example .env
# Set GOOGLE_CLOUD_PROJECT in .env to the same sandbox ID.
./scripts/deploy.sh
```

Wait a few minutes for IAM. Enter the private resource name only in the official scoring form. Keep the claim code private. For a code update, use `SKIP_SETUP=1 SKIP_SEED=1 ./scripts/deploy.sh`. After the event, review [the cleanup script](scripts/cleanup.sh) before running it. It deletes the agent, Toolbox service and synthetic dataset.

## Limits

The arena supplies the session identity. A public application would need to authenticate callers and bind their identities server-side. Pattern filters can miss paraphrases and can flag benign content. They supplement the fixed tool set, regional authorization and sandbox. The notes table editor role is broader than append-only. A production deployment should also narrow that permission, disable payload tracing and use independent review for sensitive writes.
