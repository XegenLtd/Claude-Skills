# Xegen Claude Code skills

A [Claude Code](https://code.claude.com) **plugin marketplace** — a catalog of Xegen's
skills and tooling that anyone can install with a couple of commands.

Marketplace name: **`xegen-skills`** · Repo: `XegenLtd/Claude-Skills`

## Install

### Quick (commands)

In Claude Code:

```
/plugin marketplace add XegenLtd/Claude-Skills
/plugin install projectlayer-build@xegen-skills
```

The first command registers this marketplace (by its repo); the second installs a plugin
from it using `<plugin-name>@xegen-skills`.

Refresh later with `/plugin marketplace update xegen-skills`.

### Using the Claude Code UI

Prefer to browse and click? Use the interactive plugin manager:

1. Run `/plugin` to open the plugin manager. It has four tabs — **Discover**, **Installed**,
   **Marketplaces**, **Errors** — cycle with **Tab** (or **Shift+Tab** to go back).
2. Go to the **Marketplaces** tab and choose **Add marketplace**. Enter the repo:
   ```
   XegenLtd/Claude-Skills
   ```
3. Switch to the **Discover** tab, find **projectlayer-build**, and press **Enter** to open
   its details (you'll see the skills it adds and its context cost).
4. Choose an install scope — **User** (all your projects), **Project** (shared with
   collaborators on this repo), or **Local** (just you, this repo) — and confirm.
5. Run `/reload-plugins` to activate it.

From the **Marketplaces** tab you can also update or remove the marketplace later.

## Plugins

### `projectlayer-build`

Authors development plans from a [ProjectLayer.app](https://projectlayer.app) task's
description, builds the code from a plan, then writes plain-language test steps and hands
the task over for testing — keeping the task's status in sync via the ProjectLayer REST
API. It also picks up tasks that failed testing, fixes them and sends them back.

It can **raise new tickets** (tasks) in a project, and **triage the project's Intake queue**
— including errors reported by Sentry — by reading pending items and accepting, rejecting
or converting them into tasks for action. Processing Intake needs a token whose user has
the `backlog.manage` permission.

It also understands **epics and user stories**: it can create epics, file stories and bugs under
them (from scratch or when converting Intake items), list an epic's work and show its progress.

Test steps it writes are kept suitable for a client to follow, since teams using the client
portal can publish a task's test steps to their customer for acceptance testing (1.6.0).

**Setup:** you need a **write-scoped** API token from your
[projectlayer.app](https://projectlayer.app) account (Settings → API Keys).

When you install the plugin, Claude Code **prompts you for the token** and saves it in its
credential store. Then **start a new session**: the token is picked up at session start.
(Not prompted? Run `/plugin configure projectlayer-build@xegen-skills`.)

At session start the plugin makes the token available, as an environment variable, to the
commands Claude runs in that session. To do that, Claude Code keeps a copy in a file under
`~/.claude/session-env/` that only your user account can read.

If you'd rather supply it yourself — e.g. for CI or scripting — set an environment variable
instead, which takes precedence over the prompt:

```bash
export PROJECTLAYER_API_TOKEN=pl_live_xxx
```

Requires Python 3 (standard library only). The skill is model-invoked — just ask, e.g.
*"Write a plan for API-42 and push it back"*, *"Build API-42"* or
*"Fix whatever failed testing on API-42"* — using your own task keys. Each project's key
prefix is whatever you chose when creating the project.

---

## Repository layout

```
Claude-Skills/                          ← this repo (the marketplace)
├── .claude-plugin/
│   └── marketplace.json                ← the catalog: lists every plugin
└── plugins/                            ← one folder per plugin (metadata.pluginRoot)
    └── projectlayer-build/
        ├── .claude-plugin/
        │   └── plugin.json             ← this plugin's manifest
        ├── hooks/                      ← passes the saved token to the skill's script
        └── skills/
            └── projectlayer-build/
                ├── SKILL.md
                └── scripts/...
```

Only `plugin.json` / `marketplace.json` go inside a `.claude-plugin/` folder. Everything
else (`skills/`, `scripts/`, …) sits at the plugin root.
