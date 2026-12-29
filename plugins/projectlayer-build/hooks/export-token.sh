#!/bin/sh
# Claude Code passes a plugin's saved options to its hooks only, not to the commands
# Claude runs with the Bash tool, which is how projectlayer.py is started. Pass the token
# on through CLAUDE_ENV_FILE, which Claude Code runs before each Bash command.
#
# Print nothing: a SessionStart hook's stdout is added to Claude's context.

token=${CLAUDE_PLUGIN_OPTION_PROJECTLAYER_API_TOKEN:-}
if [ -z "$token" ] || [ -z "${CLAUDE_ENV_FILE:-}" ]; then
    exit 0
fi

# The file is run as shell code, so single-quote the value and escape any quotes in it.
quoted=$(printf '%s' "$token" | sed "s/'/'\\\\''/g")

umask 077
printf "export CLAUDE_PLUGIN_OPTION_PROJECTLAYER_API_TOKEN='%s'\n" "$quoted" >> "$CLAUDE_ENV_FILE"
