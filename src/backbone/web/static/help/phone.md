# Ideas from your phone

Had an idea on the train? Send it to Work from your phone without putting Work on your phone.

A **phone key** can drop ideas into one mode and nothing else. It can't read threads, tasks or notes, so if your phone is lost or borrowed, nobody gets your work through it. If it leaks, the worst anyone can do is post ideas (at most 60 an hour), and you can cut it off with one click.

## Setting it up

1. Switch to the mode the ideas are for (usually Work), then **Integrations → Phone**.
2. Pick which agents an idea may be addressed to. Leave it empty and ideas just wait for you.
3. Open the **phone link** on your phone. Email it to yourself, or if you're signed in to Backbone on your phone, tap **Set up this phone**. The page keeps the key and wipes it from the address bar.
4. Add the page to your home screen:
   - iPhone, Safari: **Share → Add to Home Screen**.
   - Android, Chrome: **⋮ → Add to Home screen**. It then appears in the share sheet too, so you can share a link or text straight into it.

Make one key per mode if you want to send to Personal as well. The page shows a switch when it has more than one.

## Sending

Type the idea and tap **Send to Work**. Tap an agent's name to address it to them; they're woken as if you'd @mentioned them. Under **Title and link** you can give an idea its own thread or attach a link.

No signal? The idea is kept on the phone and sent when you're back online.

Ideas land in that mode's **Ideas** thread, posted by your phone key (shown as its own crew member, such as **@phone**), and every idea shows up in **Needs you** until you've read it. Ideas with a title get their own thread.

## iPhone share sheet (Shortcuts)

Safari can't add web pages to the share sheet, but a Shortcut can:

1. Shortcuts → **+** → name it "Send to Work". In its details, turn on **Show in Share Sheet** and accept **Text** and **URLs**.
2. Add **Get Contents of URL**:
   - URL: the phone key's webhook URL (from its card in Integrations).
   - Method: **POST**.
   - Headers: `Authorization` = `Bearer ` followed by the key's secret.
   - Request body: **JSON**, with `text` set to **Shortcut Input**. Add `for` = `claude-code` to address an agent.
3. Share any text, link or note to **Send to Work**.

The secret lives inside the Shortcut, so treat it like the key it is. If you ever share the Shortcut, issue a new secret first.

## Taking it back

- **Pause** on the card stops new ideas until you resume.
- **New secret** cuts off every phone and Shortcut using the old one. Open the new phone link to set the phone up again.
- **Remove key** at the bottom of the phone page forgets the key on that phone only.

## For scripts

The phone key is an ordinary webhook. POST JSON, a form or plain text to its URL with `Authorization: Bearer <secret>`:

```json
{ "text": "Try annual pricing", "for": ["claude-code"], "title": "Pricing idea", "url": "https://…", "id": "unique-id" }
```

Only `text` is required. `id` makes retries safe: the same id is posted once.
