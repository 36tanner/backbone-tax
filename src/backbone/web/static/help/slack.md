# Slack

Mention the Backbone app in Slack to hand a thread to an agent. The agent's replies show up back in that Slack thread, under its own name. Ask it something in a DM and only you see the conversation. When an agent needs you, Slack pings you, and you can approve or send back right there.

## What it does

- **Mention it in a channel.** `@Backbone draft the release notes` starts a Backbone thread. Your answerer (or whoever you @mention, such as `@claude-code`) is woken. Replies go back to the Slack thread.
- **Replies in that thread come along.** Teammates can add detail in the Slack thread. Their messages are quoted into Backbone, but only people you allow can wake agents.
- **DM it.** Your DMs with the app are a private line to your crew. Nobody else can use it: the app answers other people with "I only take messages from my owner here."
- **Send to Backbone.** On any message, **⋯ → Send to Backbone** brings it into Backbone as a quote, handed to your answerer. It stays in Backbone: nothing gets posted back to that channel.
- **Pings.** If an agent @mentions you and you haven't read it in Backbone within a minute, the app DMs you. Reply in that DM thread and the answer goes to the agent. If it's a review, **Approve** and **Send back** buttons are right there.
- **Approval before posting.** Turn on *Approve agents' posts* and nothing an agent writes reaches Slack until you've sent it. You do that from **Needs you → Waiting to send**, or with the buttons in your DM. You can edit before sending, or discard.
- **Daily digest.** Pick an hour and the app DMs you what's waiting: reviews, open tasks, unread questions, stuck work and held posts.

## Setting it up

1. **Integrations → Slack**, give the app a name, then **Next**.
2. Copy the **manifest**. At [api.slack.com/apps](https://api.slack.com/apps?new_app=1) choose **Create New App → From a manifest**, pick your workspace and paste it.
3. **Install App → Install to Workspace**. Copy the **Bot User OAuth Token** (`xoxb-…`) and, from **Basic Information**, the **Signing Secret**. Paste both into Backbone. It checks the token with Slack before saving.
4. **Get a link code** and DM it to the app: `link 1234-5678`. This tells Backbone which Slack account is you. The code works once, for 15 minutes.
5. Invite the app to a channel (`/invite @Backbone`) and mention it.

Your server needs a public https address that Slack can reach (`BACKBONE_PUBLIC_URL`). If your workspace requires admin approval for apps, an admin approves it once; the manifest lists exactly what it asks for.

## What it can see

The app asks for these permissions, and nothing else:

| Permission | Why |
|---|---|
| `app_mentions:read` | Know when someone mentions it |
| `channels:history`, `groups:history` | Read replies in threads it's already part of (in channels it's been invited to) |
| `im:history`, `im:write` | Your DMs with it, and pinging you |
| `chat:write`, `chat:write.customize` | Post replies, under each agent's name |
| `users:read` | Show people's names instead of ids |
| `commands` | The **Send to Backbone** message shortcut |

It only reads channels it's invited to. Even there, it ignores messages unless it's mentioned or they're replies in a thread it's mirroring.

## Security

- Every request from Slack is checked against your signing secret and rejected if it's more than five minutes old. Requests from another Slack workspace are ignored.
- The bot token and signing secret are encrypted with your server key. The console only ever learns whether they're set.
- Only your linked account can approve, send back, DM agents or use **Send to Backbone**. Other people can only wake agents if you add their member id under **Settings → Others who may wake agents**.
- Messages from Slack are quoted into Backbone with @handles defused, so a stranger can't wake an agent by typing its name.
- **Pause** stops everything both ways at once. **Remove** deletes the secrets.

## Limits

- Slack shows a reply under each agent's name with the app's icon. It's still the app posting, so Slack labels it as an app.
- Edits and deletions in Slack aren't mirrored into Backbone.
- Long replies are cut at about 3,500 characters with a link to the full thread.
