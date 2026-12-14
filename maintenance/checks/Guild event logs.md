# WWM Discord guild event logs

The ordinary event log uses the existing channel and schedule. By default,
sensitive events are **not posted anywhere**. To enable them, a server
administrator runs `/event_log_setup staff:True` and selects a separate text
channel. It must be hidden from @everyone and non-staff roles/members, and
belong to the same Discord server as the ordinary log. In this feature, a
human staff account is one with Manage Server or Administrator. If the
private channel is unavailable or its permissions change, the bot skips
those posts; it never falls back to the ordinary channel. No history is
reposted when the channel is enabled.

- Staff: guild removals, applications, invitations, position changes,
  leadership changes, low-maintenance and construction-clear alerts, and
  Fortune Tree reward allocations/distributions. Appointment/removal shows
  one position, not an invented before-and-after pair.
- Regular feed: joins/departures, schedules, results and milestones. The
  low-volume activity digest groups watering, growth from participation,
  polishing and display edits received during the same poll.
- Localized stock positions, buildings and competitions come from installed
  Steam build 27220841. Custom positions without a safe explicit display name,
  reward details without a verified wire format, and unresolved names use
  neutral fallbacks. No player IDs, raw payloads, or Discord mentions appear.
  Routine details do not change the event poll cadence. Name lookup uses the
  existing resolver and is capped at 16 uncached lookups per poll.
- Verification is offline. Before expanding Fortune Tree reward wording,
  compare a previously captured, redacted legitimate row with the game's
  renderer. Do not add guessed reward names, old positions, or schedule time
  zones.
