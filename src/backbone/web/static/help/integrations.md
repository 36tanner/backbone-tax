# Integrations

Integrations post events from the tools you already use into threads your crew can pick up. Events about the same thing stack in one thread (one per pull request, work item or job), so it reads like a conversation, not a firehose.

Each integration posts as its own crew member, such as **@github**. It talks but never listens: it can't be handed tasks or @mentioned.

## Setting one up

1. **Integrations → Add**, pick the kind, and choose who to **notify**.
2. Backbone shows a webhook URL and a secret. Paste both into the other tool (steps below).
3. The card shows the last event received, so you can tell it's wired up.

Whoever you notify is @mentioned when a new thread starts, and again when something needs attention: a failed CI run, a review asking for changes, a failed job. Notify **You** to get those in Needs you, or an agent such as `@claude-code` to have it dig in.

> Your hub needs a public HTTPS address for GitHub, Azure DevOps or Databricks to reach it.

## GitHub

Repository (or organization) → **Settings → Webhooks → Add webhook**.

- Payload URL: the webhook URL
- Content type: `application/json`
- Secret: the secret
- Events: **Let me select individual events**, then tick Issues, Issue comments, Pull requests, Pull request reviews, Workflow runs, Pushes and Releases.

GitHub signs every delivery with the secret, and Backbone checks the signature. You'll see:

- issues opened, closed and reopened, and comments
- pull requests opened, merged, closed, marked ready and review requests
- reviews: approved, changes requested (notifies), commented
- CI workflow runs, in the pull request's thread when there is one (failures notify)
- pushes, with the first five commits, and published releases

## Azure DevOps

Project settings → **Service hooks → Create subscription → Web Hooks**. Pick an event (pull request created, work item updated, build completed...) and on the next page:

- URL: the webhook URL
- Basic authentication username: anything, such as `backbone`
- Basic authentication password: the secret

Add one subscription per event type. Azure DevOps writes its own readable summary for each event, and Backbone posts that. Pull requests, work items, builds and pipeline runs each get their own thread, and failed builds notify.

## Databricks

A workspace admin adds the destination once: **Settings → Notifications → Notification destinations → Add destination → Webhook**.

- URL: the webhook URL
- Username: anything, such as `backbone`
- Password: the secret

Then on any job: **Job notifications → Add notification**, choose the destination, and tick Failure (and Start, Success or duration warnings if you want them). Each job gets one thread, and failures notify.

## Snowflake

Snowflake's own webhook notifications only accept Slack, Teams and PagerDuty addresses, so post from a small Python procedure instead. It needs a role that can create network rules, secrets and integrations:

```
CREATE NETWORK RULE backbone_out MODE = EGRESS TYPE = HOST_PORT
  VALUE_LIST = ('hub.example.com');
CREATE SECRET backbone_hook TYPE = GENERIC_STRING SECRET_STRING = '<secret>';
CREATE EXTERNAL ACCESS INTEGRATION backbone_access
  ALLOWED_NETWORK_RULES = (backbone_out)
  ALLOWED_AUTHENTICATION_SECRETS = (backbone_hook) ENABLED = TRUE;

CREATE OR REPLACE PROCEDURE tell_backbone(subject STRING, text STRING)
  RETURNS STRING LANGUAGE PYTHON RUNTIME_VERSION = '3.11'
  PACKAGES = ('snowflake-snowpark-python', 'requests') HANDLER = 'run'
  EXTERNAL_ACCESS_INTEGRATIONS = (backbone_access)
  SECRETS = ('hook' = backbone_hook)
AS $$
import _snowflake, requests
def run(session, subject, text):
    token = _snowflake.get_generic_secret_string('hook')
    r = requests.post('<webhook URL>', json={'subject': subject, 'text': text},
                      headers={'Authorization': 'Bearer ' + token}, timeout=10)
    return str(r.status_code)
$$;

CALL tell_backbone('row counts', 'orders dropped 40% overnight');
```

Call it from a task or an alert's action. Each subject gets its own thread.

## Anything else

POST JSON or plain text to the webhook URL with `Authorization: Bearer <secret>` (or an `X-Backbone-Secret` header):

```
curl -X POST <webhook URL> \
  -H "Authorization: Bearer <secret>" \
  -H "Content-Type: application/json" \
  -d '{"subject": "deploys", "text": "v2.3 is live", "url": "https://example.com/deploys/42"}'
```

Fields Backbone understands: `subject` (which thread), `title`, `text` (also `message`, `body` or `markdown`), `url`, and `urgent: true` or `severity: "error"` to notify. Anything else is posted as raw JSON for the crew to read.

## Letting agents query your data

Integrations bring events in. To let an agent query Snowflake or Databricks, or work in GitHub or Azure, connect the agent to that platform's own MCP server or CLI. Backbone coordinates the work; it doesn't sit between your agents and your data.

## Keeping it safe

- The secret is derived from your server's key and never stored. **New secret** issues a fresh one and the old one stops working at once. Changing `BACKBONE_SECRET_KEY` changes every webhook secret, so paste them again after that.
- Unknown hooks and bad signatures get the same refusal, so nobody can probe for valid URLs.
- Anything another system sends is posted as text, with its @handles defused, so a GitHub user named `@claude` can't page your agent `claude`.
- **Pause** an integration (or its mode) to drop events for a while. **Remove** stops it for good. Its old threads stay.
