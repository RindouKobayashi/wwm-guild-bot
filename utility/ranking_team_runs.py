"""Read a single published team-ranking board without per-player API state."""

import asyncio
import logging
import math
import re
import time
from collections import Counter, OrderedDict
from dataclasses import dataclass

PAGE_SIZE = 20
MAX_BOARD_PAGES = 50
CACHE_SECONDS = 60
CACHE_BOARDS = 6
# The shared reader can take three 10s attempts, plus 2s/4s backoff.
PAGE_TIMEOUT_SECONDS = 40
MAX_CONSECUTIVE_POSITION_FAILURES = 2
logger = logging.getLogger("bot")


@dataclass(frozen=True)
class TeamRun:
    rank: int
    score: float | None
    timestamp: int | None
    captain: str | None
    leader_pid: str | None
    roster: tuple[tuple[str, int], ...]
    roster_complete: bool

    def includes(self, player_pid):
        return self.leader_pid == player_pid or any(pid == player_pid for pid, _ in self.roster)

    def as_detail_entry(self):
        """Exactly the fields the existing team detail action consumes."""
        ud = {pid: {"hostnum": hostnum} for pid, hostnum in self.roster}
        ud.update(members=[pid for pid, _ in self.roster], leader_id=self.leader_pid, ts=self.timestamp)
        return {"score": self.score, "ud": ud}


@dataclass(frozen=True)
class BoardSnapshot:
    rows: tuple[TeamRun, ...]
    pages_read: int
    pages_reported: int | None
    total_rows: int | None
    complete: bool

    def matches(self, player_pid):
        return tuple(row for row in self.rows if row.includes(player_pid))


def _nonnegative_int(value):
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 12:
        return int(value)
    return None


def _echo_metadata(result, name):
    raw = result.get(name)
    if raw is None:
        return "null" if name in result else "absent"
    value = _nonnegative_int(raw)
    # No raw text or giant values in logs. Both are unusable position metadata.
    return value if value is not None and value <= 1_000_000 else "invalid"


def _position_error(board, page, result):
    echo_board = result.get("rank_name")
    if echo_board is not None and echo_board != board:
        return "wrong-board"
    raw_page = _echo_metadata(result, "page")
    offset = _echo_metadata(result, "start")
    wire_page = page - 1
    start = wire_page * PAGE_SIZE
    # The native client sends page-1 and adds 1 to the raw response's page.
    # An exact start offset can independently identify a page when page is absent.
    # If both are present, fail closed instead of picking one conflicting echo.
    if raw_page == "invalid" or offset == "invalid":
        return "invalid-page-position"
    if isinstance(raw_page, int) and raw_page != wire_page:
        return "page-position-mismatch"
    if isinstance(offset, int) and offset != start:
        return "page-position-mismatch"
    if not isinstance(raw_page, int) and not isinstance(offset, int):
        return "missing-page-position"
    return None


def _position_sample(page, result, reason):
    # Exact small integers only; absent/null/invalid are constant strings. Do not
    # record names, response bodies, PID values, or any arbitrary echoed text.
    expected_start = (page - 1) * PAGE_SIZE
    return (
        f"display={page} sent={page - 1}/{expected_start}/{expected_start + PAGE_SIZE} "
        f"reply={_echo_metadata(result, 'page')}/{_echo_metadata(result, 'start')}/"
        f"{_echo_metadata(result, 'end')} reason={reason}"
    )


def _window_signature(rows):
    # Do not treat two tied runs, identical teams, or a homogeneous page as
    # duplicates. A complete, varied sequence repeated with identical timestamps
    # is strong evidence of an unreliable window; suppress that window only.
    if len(rows) != PAGE_SIZE or any(row is None or row.timestamp is None for row in rows):
        return None
    signature = tuple((row.score, row.timestamp, row.leader_pid, row.roster) for row in rows)
    return signature if len(set(signature)) > 1 else None


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _pid(value):
    return value if isinstance(value, str) and value else None


def _nickname(value):
    if not isinstance(value, dict):
        return None
    direct = value.get("base")
    candidates = (direct,) if isinstance(direct, dict) else (
        part.get("base") for part in value.values() if isinstance(part, dict)
    )
    for base in candidates:
        if isinstance(base, dict):
            nick = base.get("nickname")
            if isinstance(nick, str) and nick.strip():
                return " ".join(nick.split())[:48]
    return None


def _project(entry, rank):
    if not isinstance(entry, dict):
        return None
    ud = entry.get("ud")
    if not isinstance(ud, dict):
        ud = {}
    leader = _pid(ud.get("leader_id"))
    members = ud.get("members")
    valid_members = isinstance(members, (list, tuple)) and bool(members) and all(_pid(pid) for pid in members)
    roster = {}
    if isinstance(members, (list, tuple)):
        for pid in members:
            if not _pid(pid) or pid in roster:
                continue
            meta = ud.get(pid)
            host = _nonnegative_int(meta.get("hostnum")) if isinstance(meta, dict) else None
            roster[pid] = host or 10595  # existing team-details fallback
    # Keep the game roster in its original order. A separately reported leader
    # can identify a matching run, but is not an extra roster/profile entry.
    ts = _number(ud.get("ts"))
    # Retain only safe Discord timestamp values.
    timestamp = int(ts) if ts is not None and 0 < ts < 253402300800 else None
    player_info = entry.get("player_info")
    # A direct single-player base need not be the leader. Only label "Team" by
    # name when player_info explicitly keys this data to the reported leader.
    captain = _nickname(player_info.get(leader)) if leader and isinstance(player_info, dict) else None
    return TeamRun(rank, _number(entry.get("score")), timestamp, captain, leader, tuple(roster.items()), bool(valid_members))


class TeamBoardCache:
    """Bounded team-only snapshots; never share PID-scoped responses across players."""

    def __init__(self, fetch_page, *, ttl=CACHE_SECONDS, clock=time.monotonic,
                 page_timeout=PAGE_TIMEOUT_SECONDS, scan_timeout=90, page_delay=0.10,
                 max_pages=MAX_BOARD_PAGES):
        self._fetch_page = fetch_page
        self._ttl = ttl
        self._clock = clock
        self._page_timeout = page_timeout
        self._scan_timeout = scan_timeout
        self._page_delay = page_delay
        self._max_pages = max_pages
        self._cache = OrderedDict()
        self._inflight = {}
        self._limit = asyncio.Semaphore(2)

    async def get(self, board, *, player_pid=None):
        key = (board, player_pid)
        now = self._clock()
        for expired_key, (expiry, _) in tuple(self._cache.items()):
            if expiry <= now:
                self._cache.pop(expired_key, None)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached[1]
        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._scan_and_store(key))
            self._inflight[key] = task
        # An expired Discord interaction must not cancel another player's scan.
        return await asyncio.shield(task)

    async def _scan_and_store(self, key):
        try:
            result = await self._scan(*key)
            if result.complete:
                self._cache[key] = (self._clock() + self._ttl, result)
                self._cache.move_to_end(key)
                while len(self._cache) > CACHE_BOARDS:
                    self._cache.popitem(last=False)
            return result
        finally:
            self._inflight.pop(key, None)

    async def _scan(self, board, player_pid):
        deadline = self._clock() + self._scan_timeout
        total = None
        pages = None
        rows = []
        pages_read = 0
        complete = True
        page = 1
        failures = Counter()
        first_page_failure = None
        position_samples = []
        position_streak = 0
        seen_windows = set()

        def issue(reason):
            nonlocal complete, first_page_failure
            complete = False
            failures[reason] += 1
            if page == 1 and first_page_failure is None:
                first_page_failure = reason

        def position_issue(reason, result):
            nonlocal position_streak
            issue(reason)
            position_streak += 1
            if len(position_samples) < MAX_CONSECUTIVE_POSITION_FAILURES:
                position_samples.append(_position_sample(page, result, reason))

        while page <= min(pages or 1, self._max_pages):
            async def request():
                async with self._limit:
                    kwargs = {"page": page}
                    if player_pid is not None:
                        kwargs["pid"] = player_pid
                    return await self._fetch_page(board, **kwargs)

            request_issue = None
            try:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    issue("scan-deadline")
                    break
                response = await asyncio.wait_for(request(), timeout=min(self._page_timeout, remaining))
            except asyncio.TimeoutError:
                response = None
                request_issue = "page-timeout"
            except Exception:
                response = None
                request_issue = "reader-exception"

            result = response.get("result") if isinstance(response, dict) and response.get("code") == 0 else None
            entries = result.get("rank_list") if isinstance(result, dict) else None
            observed_total = _nonnegative_int(result.get("rank_total_len")) if isinstance(result, dict) else None
            start = (page - 1) * PAGE_SIZE
            if not isinstance(entries, list) or observed_total is None:
                position_streak = 0
            if request_issue:
                issue(request_issue)
            elif response is None:
                issue("no-reply")
            elif isinstance(response, dict) and "code" in response and response["code"] != 0:
                issue("service-error")
            elif not isinstance(result, dict):
                issue("invalid-result")
            elif not isinstance(entries, list) or observed_total is None:
                issue("invalid-page-shape")
            else:
                if total is None:
                    total = observed_total
                    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
                if observed_total != total:
                    # An active board can move during a scan. Show observed runs,
                    # but do not promise a complete snapshot after a count change.
                    issue("board-count-changed")
                if len(entries) != max(0, min(PAGE_SIZE, observed_total - start)):
                    issue("unexpected-row-count")
                reason = _position_error(board, page, result)
                if reason:
                    position_issue(reason, result)
                else:
                    projected = [_project(raw, start + slot) for slot, raw in enumerate(entries[:PAGE_SIZE], 1)]
                    window = _window_signature(projected)
                    if window is not None and window in seen_windows:
                        position_issue("repeated-window", result)
                    else:
                        position_streak = 0
                        if window is not None:
                            seen_windows.add(window)
                        pages_read += 1
                        for row in projected:
                            if row is None or not row.roster_complete:
                                issue("invalid-roster")
                            if row is not None:
                                rows.append(row)
                if position_streak >= MAX_CONSECUTIVE_POSITION_FAILURES:
                    issue("pagination-validation-stopped")
                    break
            page += 1
            if pages is not None and page <= min(pages, self._max_pages) and self._page_delay:
                await asyncio.sleep(self._page_delay)

        if pages is not None and pages > self._max_pages:
            issue("page-limit")
        if failures:
            # Only bounded labels, counts and internally formatted board name.
            # No player names/IDs, payloads, credentials, URLs or exception strings.
            safe_board = board if isinstance(board, str) and re.fullmatch(
                r"rank_team(?:10)?_dungeon_[0-9]{1,12}", board) else "unknown-board"
            logger.warning(
                "Team leaderboard scan incomplete: board=%s pages=%s/%s first_page=%s reasons=%s position(page/start/end)=%s",
                safe_board, pages_read, pages, first_page_failure or "none",
                ",".join(f"{reason}:{count}" for reason, count in sorted(failures.items())),
                " | ".join(position_samples) or "none",
            )
        return BoardSnapshot(
            tuple(rows), pages_read, pages, total,
            complete and pages is not None and pages_read == pages,
        )
