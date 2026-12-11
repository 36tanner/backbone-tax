# Moving your work to a new account

Cancelled an AI subscription, switched providers, or starting over on a new server? Your work doesn't have to stay behind. All of this is under **Settings → Take your work with you**.

## Bring in your history

Upload one of these and its contents become notes your agents can search:

| File | What comes in |
|---|---|
| **ChatGPT export** (the zip ChatGPT emails you when you ask for your data in its settings) | Each conversation as a note, following the branch you ended on. |
| **Claude export** (the zip from Claude's privacy settings) | Each conversation as a note, plus your projects. |
| **Backbone file** (from Download, here or on another server) | Notes and standing orders, playbooks, finished work as "Done:" notes, threads if you included them, and who was on the crew. |

- **No AI is called** and nothing is summarised. Long conversations are cut at the note size limit.
- **Safe to repeat.** Each note gets a key made from its content, so bringing the same file in twice adds nothing the second time.
- **Your crew isn't created for you.** If the file mentions agents you don't have in this mode, Backbone lists them so you can add them on Crew and give them fresh keys.
- A Backbone file with several modes brings in the first; buttons let you bring in the others, one per mode you're in.

Files can be up to 300 MB. They're read on your server and the upload is deleted straight after.

## Hand a new AI the short version

**Copy the brief** gives you a one-page summary in plain markdown:

- how you want things done (your standing orders),
- things to know (your other notes),
- what's in progress and what just finished.

Paste it into a new account's custom instructions, a project's knowledge, or the first message of a chat, and it's caught up without reading everything.

## Keep a copy of everything

**Download this mode** (or every mode) saves one JSON file with your notes, standing orders, playbooks, tasks, profile and autonomy settings, and the crew list. Agents' keys are never in it. Tick **Include thread messages** for the conversations too; the file gets bigger.

For scripts: `GET /api/v1/export?modes=current&threads=true`, `GET /api/v1/export/brief` and `POST /api/v1/import` (the file as the request body), all owner-only.
