#!/usr/bin/env bash
# Tests block-env.sh with synthetic PreToolUse payloads. Never touches a real .env file.
# Run: bash .claude/hooks/test-block-env.sh
hook="$(dirname "$0")/block-env.sh"
fail=0

# check <expected exit> <tool_input key> <value>
check() {
  local want="$1" key="$2" value="$3" got
  jq -nc --arg k "$key" --arg v "$value" '{tool_input:{($k):$v}}' | "$hook" 2>/dev/null
  got=$?
  if [[ "$got" == "$want" ]]; then
    printf 'ok    exit %s  %s=%s\n' "$got" "$key" "$value"
  else
    printf 'FAIL  exit %s (want %s)  %s=%s\n' "$got" "$want" "$key" "$value"
    fail=1
  fi
}

# Blocked: reads of .env and its variants
check 2 file_path "/home/manan/projects/Devx/week-1/shopsense/.env"
check 2 file_path ".env.local"
check 2 command "cat .env"
check 2 command "head -n 3 .env"
check 2 command "uv run --env-file .env env"
check 2 command "cat .env.local"

# Blocked: a .env.example mention must not let a real .env through
check 2 command "cat .env .env.example"
check 2 command "cat .env.example; cat .env"
check 2 command "cat .env.example && cat .env"
check 2 command "diff .env.example .env"

# Allowed
check 0 file_path ".env.example"
check 0 file_path "apps/api/src/api/environment.py"
check 0 command "cat .env.example"
check 0 command "grep -r KEY ."
check 0 command "ls -la"

# Known gap: text matching can't see through globs or command substitution.
# These pass the hook; the permission deny rules and sandbox must cover them.
check 0 command "cat ./.e*v"
check 0 command 'cat $(echo .en)v'

if [[ "$fail" == 0 ]]; then echo "all passed"; else echo "FAILURES"; fi
exit "$fail"
