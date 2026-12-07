#!/usr/bin/env bash
# PreToolUse: refuse any Read or Bash call that touches a .env file.
input=$(cat)
target=$(echo "$input" | jq -r '.tool_input.file_path // .tool_input.command // ""')
# Drop every .env.example mention first, so it can't vouch for a real .env in the same call.
stripped="${target//.env.example/}"
if [[ "$stripped" =~ \.env($|[.[:space:]/\;\&\|\)\"\']) ]]; then
  echo "Blocked: .env files hold secrets. Use .env.example instead." >&2
  exit 2
fi
exit 0