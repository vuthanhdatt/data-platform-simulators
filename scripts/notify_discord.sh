#!/usr/bin/env bash
# Posts a message to Discord from CI. Silent no-op when no webhook is set, so a
# fork or a fresh clone does not fail on a missing secret.
set -euo pipefail

LEVEL="${1:?usage: notify_discord.sh <failure|success|warning> <title> [description]}"
TITLE="${2:?a title is required}"
DESCRIPTION="${3:-}"

if [[ -z "${DISCORD_WEBHOOK_URL:-}" ]]; then
  echo "DISCORD_WEBHOOK_URL is not set; skipping the notification."
  exit 0
fi

case "$LEVEL" in
  failure) COLOUR=14041936 ;;
  success) COLOUR=3908445 ;;
  warning) COLOUR=14917640 ;;
  *) echo "Unknown level: $LEVEL" >&2; exit 2 ;;
esac

RUN_URL="${GITHUB_SERVER_URL:-https://github.com}/${GITHUB_REPOSITORY:-}/actions/runs/${GITHUB_RUN_ID:-}"

payload=$(jq -n \
  --arg title "$TITLE" \
  --arg description "$DESCRIPTION" \
  --arg url "$RUN_URL" \
  --arg repo "${GITHUB_REPOSITORY:-unknown}" \
  --arg ref "${GITHUB_REF_NAME:-unknown}" \
  --arg sha "${GITHUB_SHA:0:8}" \
  --argjson colour "$COLOUR" \
  '{
     username: "github-actions",
     embeds: [{
       title: $title,
       description: $description,
       url: $url,
       color: $colour,
       fields: [
         {name: "repository", value: $repo, inline: true},
         {name: "ref", value: $ref, inline: true},
         {name: "commit", value: $sha, inline: true}
       ]
     }]
   }')

curl --fail-with-body --silent --show-error \
  --header "Content-Type: application/json" \
  --request POST \
  --data "$payload" \
  "$DISCORD_WEBHOOK_URL" > /dev/null

echo "Notification sent."
