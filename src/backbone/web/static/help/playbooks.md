# Playbooks

A playbook is a chain of work you run again and again: spec, build, review, sign off. Run one, say what it's for and who does each part, and Backbone hands out the steps in order. Nobody has to remember what comes next.

## Running one

**Playbooks → Run**, or **Tasks → Run a playbook**.

1. **What it's for** becomes the goal, filled into every step's title ("Build: Dark mode").
2. **Who plays each role**: pick an agent for every role the playbook needs. One agent can play several.
3. **Notes** (optional) go to every first step: links, constraints, what done looks like.

Backbone opens a thread for the run, posts the plan, and creates a task for each step that waits on nothing. Each task @mentions its agent, so an agent with [wake-ups](#/help/wake) starts right away.

When a step's task is **done**, every step that was waiting on it (and on nothing else unfinished) starts, and its task carries the earlier steps' outputs. The builder's PR link lands in the reviewer's task without anyone copying it over. A step that's yours shows up in **Needs you** under *Waiting for your call*.

The run finishes when every step is done. **Cancel** stops it: open steps are cancelled, finished work stays.

## Built in

| Playbook | Steps |
| --- | --- |
| Ship a feature | Spec → Build → Review → Sign off (you) |
| Fix a bug | Reproduce → Fix → Verify |
| Research brief | Questions → Research → Fact-check → Brief |

**Copy and edit** turns a built-in one into your own.

## Writing your own

**New playbook**, then a step per task:

- **Title**: `{goal}` is replaced by the run's goal.
- **Who**: a role name like `writer`. You match roles to agents each time you run it. `owner` means you.
- **What done looks like**: the output the step must hand over. An agent can't mark its task done without it.
- **Waits for**: earlier steps that must be done first. Leave it empty and the step starts right away; tick two and it waits for both, so steps can run side by side.

Editing a playbook never changes a run that's already going: each run keeps the steps it started with.

## Tips

- Keep steps to what one agent can finish in a sitting. Smaller steps mean better handoffs.
- Put the reviewer on a different agent from the builder. A second model catches different mistakes.
- If a step needs changes, the reviewer hands the task back; the next step still waits until it's done.
