#!/usr/bin/env bash
set -euo pipefail

device=$(xcrun simctl list devices available --json | jq -er '
  [.devices | to_entries | reverse[] | select(.key | contains("iOS")) | .value[] |
    select(.isAvailable and (.name | startswith("iPhone")))][0].udid
')
mkdir -p "$RUNNER_TEMP/riskfree-desk-ios"
output="$RUNNER_TEMP/riskfree-desk-ios"
xcrun simctl boot "$device"
trap 'xcrun simctl shutdown "$device" >/dev/null 2>&1 || true' EXIT
xcrun simctl bootstatus "$device" -b
swiftc scripts/read_simulator_screen.swift -o "$output/read-screen"

verify_page() {
  local route=$1 expected=$2 screenshot="$output/$1.png"
  xcrun simctl openurl "$device" "https://riskfree-desk.pages.dev/$route"
  for attempt in {1..12}; do
    xcrun simctl io "$device" screenshot "$screenshot" >/dev/null 2>&1
    if "$output/read-screen" "$screenshot" "$expected"; then
      printf 'iOS Safari rendered %s\n' "$route"
      return 0
    fi
    sleep 2
  done
  printf 'iOS Safari did not render the expected content for %s\n' "$route" >&2
  return 1
}

verify_page login 'RiskFree Desk'
verify_page privacy 'Privacy notice'
