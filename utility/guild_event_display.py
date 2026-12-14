"""Offline formatting rules for WWM guild log rows (Steam build 27220841)."""
from collections.abc import Mapping
from dataclasses import dataclass
import math
import re


CATEGORY_NAMES = {
    1: "Members", 2: "Promotion", 3: "Construction", 4: "Events",
    5: "Guild War", 6: "Fun Competition", 7: "Fortune Tree", 8: "Wall of Glory",
}

# The game looks up club_combat_level_config[5 - value].
LEAGUE_GROUPS = {1: "Stealth Jester", 2: "Jesting Hero", 3: "Jesting God", 4: "Jesting Sage"}

# (category, event ID) is the identity. Never infer it from the shape of extra.
TITLES = {
    (1, 1): "Member joined", (1, 2): "Member left",
    (1, 3): "Member removed", (1, 4): "Application approved", (1, 5): "Member invited",
    (2, 6): "Guild position assigned", (2, 7): "Guild position removed",
    (2, 8): "Guild leadership transferred", (2, 9): "Guild leadership transferred automatically",
    (3, 10): "Guild leveled up", (3, 11): "Guild building upgraded",
    (3, 12): "Guild maintenance funds low", (3, 24): "Guild construction diagram applied",
    (3, 25): "Guild construction cleared for renovation",
    (4, 13): "Guild Party auto-start enabled", (4, 14): "Showdown rescheduled",
    (4, 15): "Breaking Army rescheduled", (4, 16): "Guild Party auto-start disabled",
    (4, 17): "Maintenance disabled Guild Party auto-start",
    (4, 18): "Maintenance rescheduled Showdown",
    (4, 19): "Maintenance rescheduled Breaking Army",
    (4, 26): "Skyward Bond team record",
    (4, 28): "Fortune Tree leveled up", (4, 29): "Fortune Tree reward allocated automatically",
    (4, 30): "Fortune Tree reward distributed",
    (4, 37): "Fortune Tree season reward pool updated",
    (5, 20): "Qualified for Guild League", (5, 21): "Guild League placement results",
    (5, 22): "Guild League round results", (5, 23): "Guild League season results",
    (6, 27): "Fun Competition first place",
    (7, 31): "Fortune Tree watered", (7, 32): "Fortune Tree growth: Guild Events",
    (7, 33): "Fortune Tree growth: Guild League", (7, 34): "Fortune Tree growth: ranked Guild War",
    (7, 35): "Fortune Tree growth: first Skyward Bond clear",
    (7, 36): "Fortune Tree growth: weekly Skyward Bond clear",
    (7, 47): "Fortune Tree growth: guild Hide and Seek",
    (8, 38): "Wall of Glory: Guild War honor",
    (8, 39): "Wall of Glory: Guild War polished", (8, 40): "Wall of Glory: Guild War display updated",
    (8, 41): "Wall of Glory: Skyward Bond honor",
    (8, 42): "Wall of Glory: Skyward Bond polished", (8, 43): "Wall of Glory: Skyward Bond display updated",
    (8, 44): "Wall of Glory: Guild Activity honor",
    (8, 45): "Wall of Glory: Guild Activity polished", (8, 46): "Wall of Glory: Guild Activity display updated",
}

# Only events that already resolved names in the old formatter use its resolver.
EXISTING_LOOKUPS = {(1, 2), (4, 13), (4, 14), (4, 15)}
# Verified by installed client callbacks and English tables (Steam 27220841).
ONE_PLAYER = EXISTING_LOOKUPS | {(1, 1), (4, 16), (7, 31), (7, 32), (7, 35), (7, 36),
                                (8, 39), (8, 40), (8, 42), (8, 43), (8, 45), (8, 46)}
TWO_PLAYERS = {(1, 3), (1, 4), (1, 5), (2, 6), (2, 7), (2, 8), (2, 9)}
STAFF_ONLY = TWO_PLAYERS | {(3, 12), (3, 25), (4, 29), (4, 30)}
DIGEST = {(7, 31), (7, 32), (8, 39), (8, 40), (8, 42), (8, 43), (8, 45), (8, 46)}
POSTS = {1:"Guild Leader", 2:"Vice Master", 3:"Members", 4:"Apprentice",
         5:"Commander", 7:"Halftime Performer", 9:"Guild Steward"}
BUILDINGS = {1:"Hall of Heroes", 2:"Chamber", 3:"Red Gold Boutique",
             4:"Cargo Warehouse of the Four Seas", 5:"Hall of Wonders"}
COMPETITIONS = {1:"Landlords", 2:"Mahjong Maestro Challenge", 3:"Guandan"}
_ID = re.compile(r"[0-9]{1,8}", re.ASCII)
_PID = re.compile(r"[A-Za-z0-9_+/\-=]{16}", re.ASCII)


@dataclass(frozen=True)
class EventDisplay:
    category: str
    title: str
    body: str = ""
    visibility: str = "channel"


def _id(value):
    if type(value) is int and 0 < value < 100000000:
        return value
    if isinstance(value, str) and _ID.fullmatch(value) and int(value):
        return int(value)
    return None


def _num(value, low=1, high=100000000):
    if type(value) is int and low <= value <= high:
        return value
    return None


def _points(value):
    if type(value) in (int, float) and 0 <= value <= 1e8 and math.isfinite(value):
        return f"{value:,.2f}".rstrip("0").rstrip(".") if type(value) is float else f"{value:,}"
    return None


def _at(values, i):
    return values[i] if i < len(values) else None


def _text(value):
    if not isinstance(value, str):
        return None
    value = " ".join(value.split())
    if (not 0 < len(value) <= 48 or _PID.fullmatch(value) or value.isdecimal()
            or any(x in value for x in ("<", ">", "#Y", "$link", "://", "..."))):
        return None
    # Prevent markdown formatting and mentions, including @everyone.
    return re.sub(r"([\\*_~\x60|\[\]()#])", r"\\\1", value.replace("@", "@\u200b"))


def lookup_player(category, event_id, extra):
    if (_id(category), _id(event_id)) not in EXISTING_LOOKUPS or not isinstance(extra, (list, tuple)):
        return None
    pid, host = _at(extra, 0), _id(_at(extra, 1))
    return (pid, host) if isinstance(pid, str) and _PID.fullmatch(pid) and host else None


def lookup_players(category, event_id, extra):
    key = (_id(category), _id(event_id))
    if not isinstance(extra, (list, tuple)):
        return ()
    offsets = (0, 2) if key in TWO_PLAYERS else (0,) if key in ONE_PLAYER else ()
    pairs = []
    for offset in offsets:
        pid, host = _at(extra, offset), _id(_at(extra, offset + 1))
        pairs.append((pid, host) if isinstance(pid, str) and _PID.fullmatch(pid) and host else None)
    return tuple(pairs)


def _time(value, with_day=False):
    if not isinstance(value, (list, tuple)) or len(value) != (3 if with_day else 2):
        return None
    hour, minute = _num(value[-2], 0, 23), _num(value[-1], 0, 59)
    if hour is None or minute is None:
        return None
    day = _num(value[0], 1, 7) if with_day else None
    if with_day and day is None:
        return None
    return (f"Day {day}, " if with_day else "") + f"{hour:02d}:{minute:02d}"


def _boss_schedule(row, offset, boss_names):
    boss = _num(_at(row, offset))
    at = _time(_at(row, offset + 1), with_day=True)
    if not at:
        return None
    name = _text(boss_names.get(boss)) if boss is not None else None
    return f"{name}: {at}" if name else at


def format_event(category, event_id, extra, *, actor=None, target=None, boss_names=None):
    cat, ev = _id(category), _id(event_id)
    key = (cat, ev)
    name = CATEGORY_NAMES.get(cat, "Unmapped")
    title = TITLES.get(key)
    if title is None:
        return EventDisplay(name, "Unmapped guild event", visibility="diagnostic")
    visibility = "staff" if key in STAFF_ONLY else "digest" if key in DIGEST else "channel"
    if not isinstance(extra, (list, tuple)):
        return EventDisplay(name, title, visibility=visibility)
    a, b = _at(extra, 0), _at(extra, 1)
    display_actor = _text(actor) or "A guild member"
    person, affected = _text(actor), _text(target)
    body = ""

    if key == (1, 1):
        body = f"{display_actor} joined the guild."
    elif key == (1, 2):
        body = f"{display_actor} left the guild."
    elif key in ((1, 3), (1, 4), (1, 5)):
        if person and affected:
            body = {(1, 3): f"{person} removed {affected} from the guild.",
                    (1, 4): f"{person} approved {affected}'s application.",
                    (1, 5): f"{person} invited {affected} to the guild."}[key]
        elif key == (1, 5):
            body = "A member was invited. This does not confirm that they joined."
    elif key in ((2, 6), (2, 7)):
        role_value = _at(extra, 4)
        role = POSTS.get(_id(role_value)) or _text(role_value)
        if person and affected and role:
            body = (f"{person} appointed {affected} as **{role}**." if ev == 6 else
                    f"{person} removed {affected} from the **{role}** position.")
        elif role:
            body = f"Position: **{role}**."
    elif key in ((2, 8), (2, 9)):
        if person and affected:
            body = f"Guild leadership transferred from {person} to {affected}."
        if ev == 9:
            body = (body[:-1] + " automatically after 15 consecutive offline days." if body else
                    "Guild leadership changed automatically after 15 consecutive offline days.")
    elif key in ((3, 10), (4, 28)):
        level = _num(a)
        if level is not None:
            body = f"Reached level {level}."
    elif key == (3, 11):
        building = BUILDINGS.get(_num(a))
        level = _num(b)
        if building and level is not None:
            body = f"**{building}** upgraded to level **{level}**."
    elif key in ((3, 24), (3, 25)) and len(extra) == 1:
        operator = _text(a)
        if operator:
            body = f"{operator} " + ("applied a new construction diagram." if ev == 24 else
                                     "cleared construction for renovation.")
    elif key == (3, 12):
        body = "The game warns of dissolution after seven days of low maintenance."
    elif key == (4, 13):
        at = _time(_at(extra, 2))
        if at:
            body = f"{display_actor} enabled auto-start at **{at}**."
    elif key in ((4, 14), (4, 18)):
        start = 2 if ev == 14 else 0
        times = [_time(_at(extra, i), with_day=True) for i in range(start, start + 2)]
        body = " · ".join(t for t in times if t)
        if body and ev == 14:
            body = f"{display_actor} changed the schedule: {body}."
    elif key in ((4, 15), (4, 19)):
        start = 2 if ev == 15 else 0
        items = [_boss_schedule(extra, i, boss_names or {}) for i in (start, start + 2)]
        body = " · ".join(t for t in items if t)
        if body and ev == 15:
            body = f"{display_actor} changed the schedule: {body}."
    elif key == (4, 16):
        if person:
            body = f"{person} disabled Guild Party auto-start."
    elif key == (4, 26):
        leader, stage = _text(a), _num(b)
        if leader and stage is not None and len(extra) in (2, 3):
            body = f"{leader}'s team set a Skyward Bond record: stage **{stage}**."
        else:
            body = "See the in-game log for team and stage details."
    elif key == (6, 27):
        winner, contest = _text(a), COMPETITIONS.get(_num(b))
        if winner and contest and len(extra) == 2:
            body = f"{winner} took first place in **{contest}**."
        else:
            body = "See the in-game log for the winner and competition."
    elif key == (7, 31) and person:
        body = f"{person} watered the Fortune Tree."
    elif key == (7, 32) and person:
        body = f"{person} helped the Fortune Tree grow through Guild Events."
    elif key in DIGEST and cat == 8 and person:
        area = {39:"Guild War", 40:"Guild War", 42:"Skyward Bond", 43:"Skyward Bond",
                45:"Guild Activity", 46:"Guild Activity"}[ev]
        verb = "polished" if ev in (39, 42, 45) else "updated"
        body = f"{person} {verb} the {area} display."
    elif key == (4, 37):
        level = _num(a)
        if level is not None:
            body = f"Season milestone: level {level}. See the in-game log for rewards."
    elif cat == 5 and ev in (21, 22, 23):
        rank = _num(a)
        group = LEAGUE_GROUPS.get(_num(b))
        bits = [f"Rank: **{rank}**"] if rank is not None else []
        if group:
            label = {21: "Placed in", 22: "Advances to", 23: "Finished in"}[ev]
            bits.append(f"{label}: **{group}**")
        body = " · ".join(bits)
    elif key in ((7, 33), (7, 34), (7, 47)):
        points = _points(a)
        if points is not None:
            body = f"**{points}** growth points."
    elif key in ((7, 35), (7, 36)):
        # Client uses a player/host pair, then the stage field and award.
        stage, points = _num(_at(extra, 2)), _points(_at(extra, 3))
        if stage is not None and points is not None:
            if person:
                when = "for the first time" if ev == 35 else "for the weekly clear"
                body = f"{person}'s team cleared stage **{stage}** {when}: **{points}** growth points."
            else:
                body = f"Stage **{stage}** · **{points}** growth points."
    elif key in ((8, 38), (8, 41), (8, 44)):
        honoree = _text(a) if len(extra) == 1 else None
        body = (f"**{honoree}** earned this week's honor." if honoree
                else "A guild member earned this week's honor. See the in-game log for the recipient.")

    # Show every recognized event, even when only its title and timestamp are safe.
    return EventDisplay(name, title, body, visibility)


def iter_event_rows(event_logs):
    """Normalize positive numeric category keys and skip malformed row envelopes."""
    if not isinstance(event_logs, Mapping):
        return
    for cat, rows in event_logs.items():
        category = _id(cat)
        if category is None or not isinstance(rows, (list, tuple)):
            continue
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 2:
                continue
            event_id, timestamp = _id(row[0]), _num(row[1], high=4102444800)
            if event_id is not None and timestamp is not None:
                yield dict(timestamp=timestamp, category_id=category, event_id=event_id,
                           extra=row[2] if len(row) > 2 else [])
