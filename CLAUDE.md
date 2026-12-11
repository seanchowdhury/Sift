# Sift

## Reflect at the end of every task

When a task is done (the change is verified, and the PR is open or the answer is given), run pstack's reflect skill before you end the turn. Invoke it with the Skill tool as `pstack:reflect` (the slash command is `/pstack:reflect`). Do not wait to be asked.

Present its Accepted, Rejected and Backlog lists and wait for approval. Edit nothing until the user approves.

Route each approved edit by who it helps:

- **Sift-specific lessons** go in this repo: this `CLAUDE.md`, or a skill under `.claude/skills/<skill>/`. Commit them on the task's branch so they travel with the code to every machine.
- **Never edit the installed plugin** under `~/.claude/plugins/` (`cache/` or `marketplaces/`). Updates overwrite it.
- **General pstack lessons** that would help any repo: do not edit them anywhere. List them under a "For the pstack fork" heading in your reply, with the skill name and the proposed change, so they can be carried to a fork of pstack-claude.

Skip reflect only for a one-line answer or when the user says to skip it.
