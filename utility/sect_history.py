"""Units and formatting for live and archived sect-election results."""
from utility.sect_art import sect_clip_nickname, sect_display_units

ARCHIVED_METRICS = {
    1: ("Hall Masters", "votes"),
    2: ("Virtuosos", "Iridescent Flag votes"),
    3: ("Marshals", "wine votes"),
    4: ("Divine Healers", "votes"),
    6: ("Sufferers' Trials", "Karma Points"),
    11: ("Clan Masters", "votes"),
    12: ("Flower Messengers", "votes"),
    13: ("Grand Artisans", "weighted review score"),
}
# Only split standings at a verified cutoff for that live leaderboard.
_LIVE_CUTOFFS = {
    1: (10, None),
    2: (7, "Virtuoso spots"),
    3: (10, None),
    4: (10, None),
    6: (10, "Sufferer Commander spots"),
    11: (10, None),
    12: (10, None),
    13: (10, None),
}
INKBOUND_TRACKS = (
    ("rank_wjg_elder_hl", "Erudition · Scholars' Hearth", "Erudition points", "Erudition"),
    ("rank_wjg_elder_education", "Teaching", "Teaching points", "Teaching"),
    ("hs_rank", "Debate · War of Words", None, "War of Words"),
)
_MEDALS = ("🥇", "🥈", "🥉")
_HISTORY_ROW_LIMIT = 20
# Leave room for the title, session date, and footer in Discord's 4,000-unit limit.
_HISTORY_TEXT_BUDGET = 3500


def archived_rankings(chief_dict):
    """Copy usable rank data; retain Inkbound track entries without touching the saved payload."""
    rankings = []
    if not isinstance(chief_dict, dict):
        return rankings
    for key, entry in chief_dict.items():
        if not isinstance(entry, list) or len(entry) < 3:
            continue
        try:
            rank = int(key)
        except (TypeError, ValueError):
            continue
        if not 0 < rank <= 1_000_000:
            continue
        pid = entry[0]
        host = entry[1]
        tracks = entry[3] if len(entry) > 3 and isinstance(entry[3], dict) else {}
        rankings.append({
            "rank": rank,
            "pid": pid if isinstance(pid, str) and pid else None,
            "hostnum": host if type(host) is int and host > 0 else None,
            "score": entry[2],
            "tracks": tracks,
        })
    return sorted(rankings, key=lambda row: row["rank"])


def _display_score(value):
    if type(value) is int and 0 <= value <= 0xFFFFFFFFFFFFFFFF:
        return f"{value:,}"
    if type(value) is float and 0 <= value < 1e18:
        return f"{value:,}"
    return None


def live_election_cutoff(school_id):
    return _LIVE_CUTOFFS.get(school_id, (None, None))


def live_election_score(school_id, value):
    score = _display_score(value)
    if score is None:
        return "Score unavailable"
    # Inkbound's generic campaign score is not its three archived track results.
    if school_id not in ARCHIVED_METRICS:
        return f"Score: **{score}**"
    return f"**{score}** {ARCHIVED_METRICS[school_id][1]}"


def _track_place(raw):
    if isinstance(raw, list) and raw and type(raw[0]) is int and 0 < raw[0] <= 1_000_000:
        return raw[0]
    return None


def _inkbound_groups(rankings):
    groups = []
    incomplete = False
    known = {key for key, _, _, _ in INKBOUND_TRACKS}
    for row in rankings:
        if set(row["tracks"]) - known or not row["tracks"]:
            incomplete = True
    for track, title, unit, _ in INKBOUND_TRACKS:
        entries = []
        for row in rankings:
            if track not in row["tracks"]:
                continue
            raw = row["tracks"][track]
            place = _track_place(raw)
            if place is None:
                incomplete = True
                continue
            score = _display_score(raw[1]) if unit is not None and len(raw) >= 2 else None
            if unit and score is None:
                incomplete = True
            details = (
                f" · **{score}** {unit}" if score is not None else " · value unavailable"
            ) if unit is not None else ""
            entries.append((place, row, details))
        if entries:
            # Stable by archive order on ties; no new tiebreak rule or cross-track sum.
            groups.append((title, sorted(entries, key=lambda item: item[0])))
    return groups, incomplete


def _inkbound_roster(rankings):
    # Keep each Dean's first archived place. A missing PID is not evidence that
    # two unnamed records are the same player.
    entries = []
    by_pid = {}
    known = {key for key, _, _, _ in INKBOUND_TRACKS}
    incomplete = False
    for row in rankings:
        pid = row["pid"]
        if pid is not None and pid in by_pid:
            places = by_pid[pid]
            incomplete = True
        else:
            places = {}
            entries.append((row, places))
            if pid is not None:
                by_pid[pid] = places
        if pid is None or set(row["tracks"]) - known:
            incomplete = True
        for track, _, _, badge in INKBOUND_TRACKS:
            if track not in row["tracks"]:
                continue
            place = _track_place(row["tracks"][track])
            if place is None:
                incomplete = True
            else:
                places.setdefault(badge, place)
    roster = []
    for row, places in entries:
        badges = " · ".join(f"{badge} #{places[badge]}" for _, _, _, badge in INKBOUND_TRACKS if badge in places)
        if not badges:
            incomplete = True
        roster.append((row["rank"], row, f" · {badges}" if badges else " · Track placement unavailable"))
    return roster, incomplete


def history_result_lines(school_id, rankings, nicknames, number_ids, *, inkbound_tracks=False):
    """Render the archive order by default and let Inkbound expose its tracks separately."""
    if not rankings:
        return ["No ranking data found in this session."]
    lines = []
    if school_id == 8:
        if inkbound_tracks:
            groups, incomplete = _inkbound_groups(rankings)
            if not groups:
                return ["### Track results", "No verified track results in this archive."]
        else:
            roster, incomplete = _inkbound_roster(rankings)
            groups = [("Dean roster", roster)]
    else:
        heading, unit = ARCHIVED_METRICS.get(school_id, ("Archived standings", "score"))
        entries = []
        for row in rankings:
            score = _display_score(row["score"])
            details = f" · **{score}** {unit}" if score is not None else " · value unavailable"
            entries.append((row["rank"], row, details))
        groups = [(heading, entries)]
        incomplete = False

    total = sum(len(entries) for _, entries in groups)
    # Pick up to twenty, cycling through the tracks so one long track cannot hide another.
    limits = [0] * len(groups)
    for _ in range(min(total, _HISTORY_ROW_LIMIT)):
        eligible = (j for j, (_, entries) in enumerate(groups) if limits[j] < len(entries))
        j = min(eligible, key=limits.__getitem__)
        limits[j] += 1

    name_slots = []
    for (title, entries), limit in zip(groups, limits):
        if not limit:
            continue
        lines.extend([None, f"### {title}"])
        for rank, row, result in entries[:limit]:
            pid = row["pid"]
            if school_id != 8 and 1 <= rank <= len(_MEDALS):
                prefix = _MEDALS[rank - 1]
            else:
                prefix = f"**#{rank}**"
            number = str(number_ids.get(pid, "")).strip()
            details = f" (`{number}`)" if 0 < len(number) <= 32 and number.isascii() and number.isdecimal() else ""
            details += result
            name_slots.append((len(lines), prefix, details, nicknames.get(pid, "Unknown")))
            lines.append(f"{prefix} ****{details}")
    if total > _HISTORY_ROW_LIMIT:
        lines.append(f"-# Showing {_HISTORY_ROW_LIMIT} of {total} saved results.")
    if incomplete:
        lines.append("-# Some archive entries or track details were incomplete, duplicated or unrecognized.")
    fixed = sum(sect_display_units(line) + 1 for line in lines if line is not None)
    if fixed >= _HISTORY_TEXT_BUDGET:
        return ["Saved results exceed the available display space."]
    budget = min(100, (_HISTORY_TEXT_BUDGET - fixed) // max(1, len(name_slots)))
    for position, prefix, details, raw_name in name_slots:
        lines[position] = f"{prefix} **{sect_clip_nickname(raw_name, budget)}**{details}"
    return lines
