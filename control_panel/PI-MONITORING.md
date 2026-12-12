# Pi rollout and observation checklist

## First launch

- Review the staged diff and the compiled panel entry point. The browser build ships in Git. No new dependencies are required on the Pi.
- After deployment, stop the original combined launcher through its usual shutdown procedure. Start once with `bash run.sh`. Check the launcher log and Services for the new PID, recent heartbeat, connected Discord client and successful cog loading. A launcher PID alone does not establish readiness.
- Keep maintenance actions off for the first week if host pressure permits. External processes are visible under Device → Processes and excluded from managed memory history and restarts. A tunnel route does not establish public reachability.
- In Maintenance verify asset checksums and compare the on-disk identity against the startup identities. A changed release or runtime blocks automatic bot restarts while the panel reports a pending deployment. Review changes before manually relaunching.
- Use Device → Backups to verify the registered database list. Optional daily snapshots run during 03:00 Singapore time, once per date. They use the existing per-database SQLite backup and integrity checks. Snapshots are independent, not transactionally simultaneous across files. The seven-archive and 1 GiB limits stop creation and preserve existing backups. Inspect maintenance history for failures.

## Follow-up measurements

Open **Resources → Check 24h, 72h and 7 days**. The report runs on demand with a one-minute cache. A continuous window requires both endpoints and every intervening minute from one bot process. Heartbeat readiness is counted separately. Missing swap counters appear as unavailable. Segment changes stop at gaps and process changes. Future samples are excluded.

For a JSON report run from the repository at 24 hours, 72 hours and seven days. The command reads the local SQLite file without making a network request.

```sh
.venv/bin/python -B -m control_panel.observe
```

- [ ] 24 hours — compare host available RAM, swap out and bot RSS before and after peak jobs. Check the number of samples and whether the bot process stayed the same.
- [ ] 72 hours — compare equivalent idle periods on successive days. Check private memory (USS), proportional memory (PSS), thread, descriptor and task counts. Compare Bot Activity job times, commands, lag and cached counts.
- [ ] Seven days — review the daily peak, any changes of process, missed samples, incidents and free disk. Record the reported sample count and segment lengths. A seven-day chart with a restart is not a continuous seven-day test. A large stable RSS can reflect retained allocator arenas or shared pages.
- [ ] If growth persists, run one optional 60-second Python allocation comparison during a repeatable workload. This can significantly increase memory and CPU. Avoid profiling under pressure. Only the ten leading positive filename, line and KiB changes are displayed. Native allocations and older allocations may be invisible.
- [ ] In a test environment, exercise skip, postpone, pause, active work deferral, intentional stop, crash recovery, failed readiness and restart limits. Check the new PID, successful jobs, connection and memory after recovery. Confirm alert delivery separately if desired.

The panel samples every five seconds. It stores the first observation in each minute, plus the latest sampled observation in each five-minute and hourly bucket. Retention is 7, 30 and 90 days respectively. Charts show up to 482 sampled points and can miss brief spikes. Private memory and child totals refresh once a minute when supported. Missing counters remain unavailable. RSS values can double count shared pages. Activity, tunnel, bot and panel are separate processes, so avoid adding child totals to those values.

The 15-minute warmup applies to trend calculations. The baseline and peak cover up to 24 hours of contiguous samples from one process. Growth requires three hourly means with consecutive increases of at least 8 MiB. Time to threshold extrapolates that rate and is only an estimate. Warnings default to 750 MiB and critical to 1,024 MiB for 15 minutes. Host alerts use 15% and 8% available memory or continuous swap-out activity. Host alerts and growth by themselves never restart a service.

## Optional policy

- Start with daily 04:00 Singapore time, minimum 12 hours uptime and two automatic attempts per rolling day. Weekdays and elapsed-hour schedules are also supported. A daily restart may mask a leak. Leave it off during uninterrupted measurement.
- Production changes require the machine name followed by a space and `production`. Enabling sustained critical RSS restarts, unexpected bot exit recovery, backups and owner DMs are separate decisions. Pause suspends automatic actions. Saving recalculates the schedule.
- Scheduled and memory restarts give a 60-second countdown and defer for up to 30 minutes. The panel checks recent heartbeat, readiness, observed command and job activity, imminent long-period or wall-clock jobs, other operations and backups. Short periodic polls do not reserve the next three minutes. Work can begin between heartbeat and shutdown. Uninstrumented tasks and in-memory interactions can be lost.
- Recovery runs only after an observed exit of a bot the current supervisor expected to be running. Backoff is 30 seconds, two minutes, then ten minutes, subject to the rolling cap. It cannot revive the panel, Pi, external services, Activity or tunnel. Manual stops and missed schedule windows are excluded.
- The supervisor rechecks deployment identity, current child, recent heartbeat and active work under its service lock before an automatic restart. A manual stop cancels the pending restart. Missing workload counters, a future heartbeat, a missing shutdown pipe or an expired window prevent shutdown. Automatic stops request cooperative shutdown and refuse forced termination. Attempts count against the daily limit even if the final check blocks shutdown or startup fails. The new bot must report readiness from the new child within five minutes. Check Services and Logs after a failed attempt. Manual service controls retain their original shutdown behavior.
- Opt-in Discord DMs cover sustained resource alerts and recovery, coalesced with an hour cooldown. Quiet hours follow Singapore time. Equal start and end disable quiet hours. Delivery requires a working connected bot. Check delivery status in Maintenance. Do not depend on this mechanism for outages.
- Local files live under ignored `control_panel/data/<environment>/`. Maintenance settings and up to 2,000 events over 180 days live in `maintenance.json`. The dashboard shows the latest 30. Resource history uses `resources.db` separately from the event database. Pause first for rollback, then restore the reviewed code and browser bundle together. Preserve the data directory.

## Offline checks

```sh
.venv/bin/python -B -m unittest discover -s control_panel/tests
.venv/bin/python -B -m control_panel.tests.fleet_benchmark
```

The benchmark uses temporary synthetic samples. Its timings and memory figures are not Pi observations. For frontend development run `npm test` and `npm run build` under `control_panel`.
