# Teams and Outlook

Work Microsoft 365 is usually locked down: you can't register apps or grant permissions. These connections are built for that. They use only things a normal user can make: a **Workflows** flow and a Teams **outgoing webhook**. No Azure app, no admin consent, and no access to your mailbox or chats.

## Teams

What you get:

- **Mention Backbone in a channel.** `@Backbone summarise this week's blockers` starts a Backbone thread and wakes your answerer (or the agent you @mention). Teams shows a short answer right away: "On it: @claude-code."
- **Replies come back** as a card in the channel, through your workflow, with a button to open the thread.
- **Pings.** When an agent needs you and you haven't read it in Backbone, a card says so.
- **Approval before posting.** Turn on *Approve agents' posts* and replies wait in **Needs you → Waiting to send** until you send, edit or discard them.

Setting it up:

1. **Integrations → Microsoft Teams**. The name you give it is what people will @mention.
2. **Replies and pings.** In Teams open **Workflows** and use the template **Send webhook alerts to a channel**. Its trigger is *When a Teams webhook request is received*. Pick the channel, save, and paste the URL it gives you into Backbone. Backbone posts Adaptive Cards, the format that template expects.
3. **Requests from Teams.** In the team, choose **⋯ → Manage team → Apps → Create an outgoing webhook**. Use the same name, and paste Backbone's **callback URL**. Teams shows a **security token** once: paste it into Backbone.
4. **Link your account.** Get a link code and send `@Backbone link 1234-5678` in the channel.

The payload Backbone sends to the workflow also has plain fields you can use in your own flow: `kind` (message, ping, digest, test), `subject`, `text`, `html`, `link`, `thread` and `reply_to` (the Teams conversation the reply belongs to).

## Outlook

Pings and a daily digest by email. Outlook can't wake agents: replying to the email doesn't reach Backbone. To send work in from your phone, use [a phone key](#/help/phone).

1. **Integrations → Outlook**.
2. In **Power Automate** (or Teams **Workflows**), make a flow with the trigger *When a Teams webhook request is received*, or *When an HTTP request is received* if you have Premium. Then add **Send an email (V2)** to yourself:
   - Subject: `triggerBody()?['subject']`
   - Body: `triggerBody()?['html']`
3. Paste the flow's URL into Backbone. In **Settings**, turn on pings and pick a digest hour. **Send test** checks the whole path.

## Security

- **Requests from Teams** are signed by Teams with the security token, and Backbone checks every one. The token is shown once in Teams; Backbone keeps it encrypted.
- **Workflow URLs** carry their own signature, so Backbone treats them as secrets: they're encrypted with your server key and never shown again. Anyone with the URL could post to that channel or send you that email, so don't paste it anywhere else. If it leaks, delete the flow and make a new one.
- Backbone only posts to https URLs on the public internet, and checks again before every post.
- **Who can wake agents:** only your linked account, plus anyone whose Microsoft object id you add in **Settings**. Everyone else can reply in threads you started; their messages are quoted with @handles defused, and wake nobody.
- **What Microsoft sees:** only what you'd expect. Agents' replies and pings go through your own workflow, inside your tenant. Backbone never reads your mailbox, chats or files.

## Limits

These are honest trade-offs of not needing an admin:

- Outgoing webhooks only work in channels of the team they're made in. They don't work in chats, and some organizations turn them off. If yours does, you still get replies and pings through the workflow.
- Teams waits only a few seconds for an answer, so it only shows "On it". The agent's real reply comes through the workflow as a new card, not as an inline reply in the thread.
- Cards can't have Approve buttons that call Backbone without a registered app, so they link to Backbone instead. Approve there, or from Slack.
- Workflows using *When a Teams webhook request is received* need a licence that includes standard connectors. Most work accounts have one.
- Microsoft retired the old "Incoming Webhook" connectors in 2026. Use Workflows as above.
