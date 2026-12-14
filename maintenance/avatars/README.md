# Game avatars for Discord

Player search and incoming live chat share one renderer. The reviewed release has 528 body variants, including 120 animated portraits, 392 stills and 16 stills whose original motion is unresolved. The panel lists the latter as **Still · motion pending**. These are WebP attachments. No application emoji setup or new game requests are involved.

## First deployment

1. Review and commit the staged changes. Keep the ignored `data/avatar-build` directory on the main computer. It holds 526 prepared layers (4,321,964,154 bytes). Git carries the manifest, release digest, 528 default stills and built panel.
2. Start the updated private **main** panel. The main bot can stay stopped. Open **Avatars → Verify layers**. Keep the main computer awake for the first transfer.
3. Pull the same commit on the Pi. Its ignored `control_panel/local.json` needs the existing machine switcher setting `other_url` pointing at the full main panel URL, e.g. `https://main.example.ts.net:8443`. Set it only on the Pi if absent. Keep the same authorized owner on both panels. The Pi device needs owner identity through Tailscale Serve. Tagged devices without a user identity cannot use this route. Keep at least 5 GiB free for the first install and cache.
4. Start the usual combined launcher `Start WWM Bot and Activity.sh` manually. A missing matching pack triggers a background sync on production. The Pi initially uses committed stills. For panel-only launches or interrupted transfers choose **Avatars → Sync or resume from main**. Watch verified file counts. The bot notices completion within 30 seconds. No restart is required after the transfer.
5. After sync the Pi can render independently. Select an animated portrait, choose a background, border and size, and click **Build WebP** twice. The second request should say **From cache**. Interactive builds and cache controls require the panel's own connected bot. The gallery works even with that bot stopped.

Sync only requests content-addressed layers through the authenticated peer. It rejects redirects, checks sizes and SHA-256, resumes partial files and reuses identical files across releases via hard links or verified local copies. Only a complete transfer publishes the matching manifest in `data/avatar_assets/<release>/`. Previous releases remain on disk for rollback. A failed new install leaves previews and compatible cache hits available. To roll back, restore the earlier commit with its matching pack and restart normally. Old directories and local cache data stay outside Git. If the private peer is unavailable, the same manifest and layers can be copied into an empty `data/avatar-build` folder while stopped, then verified with the panel.

## What users see

- The input is the game head ID and body (0 female, 1 male). Missing body uses a game variant only when both definitions are identical. Otherwise only shared or legacy local mappings apply.
- Optional local overrides go in `data/avatars/overrides/14-male.webp`, `14-female.png` or `14-shared.webp` using the corresponding ID. Use trusted PNG or WebP files. The order is override, rendered avatar, reviewed still, existing mapped image, then the previous missing-avatar flow.
- Chat reads the incoming `head_data` snapshot, falling back to the older `head_id` and `head_back_color`. Search uses the player response's `head`. Neither adds a game request. The level remains in the Discord header.
- The renderer uses `single_frame` (0 clears the border). When `carousel_enabled` is 2, it snapshots the first supported entry in `frames` instead of cycling. The pack has frames 100014 and 100021. Unknown frames fall back to the host choice. Background 0 selects the default, 1 selects black where available. Host defaults are `WWM_AVATAR_BACKGROUND` and `WWM_AVATAR_BORDER`.
- Matching `head_transform` settings adjust the portrait before the frame is drawn. Offsets use the portrait size with the game's Y axis pointing up. A mismatched head or invalid transform is ignored. Cache keys include the selected frame, background and normalized transform, without any player identifier.
- Chat uses 128 px and never edits old messages. Player search requests 256 px and can upgrade the unchanged overview once within 25 seconds. A new customized look waits up to 850 ms in chat or 1.5 seconds in search for the encoder's first frame. If the queue is busy, layers are missing or rendering fails, the bundled default preview can temporarily differ from the equipped look. Later cache hits use the completed WebP. Results above 8 MiB at 256 px are retried at 128 px.

## Cache and maintenance

Separate test and production caches live in `data/avatar_cache`. A key includes variant, selected layer hashes, clocks, playback, output size and encoder policy. Bump the policy in `pack.recipe` when changing output semantics. Cache metadata contains no player names, accounts or chat. Each process keeps compressed results in a 32 MiB memory cache plus the bundled stills. The 512 MiB disk cache batches metadata writes. Up to 2,048 combinations are tracked. Eviction favors recent frequent requests and expensive renders relative to file size. Popularity halves every three days. Unpinned entries age out after 30 days. **Clear unpinned older than 7 days** trims earlier. Pins have priority within the hard budget.

A Pi runs one encoder at a time, Windows two. Up to 32 jobs can wait. Profile and interactive requests have priority over chat, then idle warming. Identical requests share a job. Encoding times out at 60 seconds and failures cool down for five minutes. **Rebuild** bypasses a failed or cached result. Every 30 seconds the bot can warm the top 30 pinned or repeat combinations while idle and below 75% CPU. Default static chat portraits use their bundled bytes directly.

## Refresh on Windows

Use Python 3.11 with the repo dependencies from the bot root. Export into a new directory to preserve the active copy. The Studio input contains `release.json` and `bundle/manifest.json`.

```powershell
.venv/Scripts/python.exe -B maintenance/avatars/export.py ../WWM-Toolkit/output/avatar-dec14-studio-lean data/avatar-next --workers 4
```

Review previews, source digest and counts. With the main bot and panel stopped, retain the prior build as backup, promote the new directory to `data/avatar-build` and replace **only** `assets/avatars/manifest.json`, `release.sha256` and the entire `previews/` directory from that build. Never commit the layer directory. Run the checks below before committing. Smoke tests use this release's counts and example IDs, so review those fixtures on content updates.

```powershell
.venv/Scripts/python.exe -B maintenance/avatars/verify.py
.venv/Scripts/python.exe -B maintenance/avatars/smoke.py
.venv/Scripts/python.exe -B -m unittest maintenance.avatars.test_runtime maintenance.avatars.test_discord control_panel.tests.test_avatars
```

The Pi needs the existing bot dependencies including Pillow and psutil. No Node, game client, Studio or Toolkit is used there.
