# Work and personal modes

A mode is a separate ship: its own crew, threads, tasks and notes. Keep your day job's agents in **Work** and your own in **Personal**, and nothing leaks between them.

## Switching

The switch at the top of the sidebar flips between modes. The sidebar turns dark in work modes so you always know where you are. A badge on the other mode tells you how much is waiting there, so switching away never hides anything.

## The air gap

By default modes share nothing:

- Agents in Work can't see Personal's threads, tasks, notes or crew, and the other way round.
- Mentioning or handing a task to someone from another mode is an error, not a leak.
- An app signs into exactly one mode.

## Bridges

Sometimes you want your work agents to know how you like things done. A **bridge** lets one mode read another's **global notes and standing orders**, read-only. Nothing else crosses: no threads, no tasks, no crew, no thread-scoped notes.

Open **Modes**, find the mode that should do the reading, and tick the mode it can read from. Bridged entries show up in Context marked "from Personal", and agents see them with `from_mode` set. They can read them but can't edit or delete them. If an agent writes the same key, it makes its own copy in its own mode.

> Bridges go one way. Work reading Personal does not let Personal read Work.

## Adding modes

**Modes → New mode**, pick Work or Personal as the kind, and switch to it to add its crew. From the command line: `backbone mode add Work`, then `backbone agent add <id> --mode work`.

## For scripts

The owner picks a mode per request with the `X-Backbone-Workspace` header (or `?ws=`). Agent tokens are bound to their own mode and ignore it.
