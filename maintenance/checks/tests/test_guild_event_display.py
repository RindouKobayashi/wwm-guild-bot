"""Offline display tests; credentials, game requests and Discord are not used."""
import importlib.util
import logging
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

from utility.guild_event_display import (
    CATEGORY_NAMES, DIGEST, STAFF_ONLY, TITLES, format_event, iter_event_rows, lookup_player, lookup_players,
)

PID = "FixturePlayer001"
OTHER = "FixturePlayer002"
TS = 1796939880
ROOT = Path(__file__).resolve().parents[3]


class GuildEventDisplayTests(unittest.TestCase):
    def test_all_47_installed_pairs_are_visible(self):
        self.assertEqual(set(CATEGORY_NAMES), set(range(1, 9)))
        self.assertEqual({ev for _, ev in TITLES}, set(range(1, 48)))
        self.assertEqual(len(TITLES), 47)
        for key, title in TITLES.items():
            with self.subTest(key=key):
                for extra in ([], [PID, 10403], None):
                    event = format_event(*key, extra)
                    self.assertEqual((event.visibility, event.title), ("staff" if key in STAFF_ONLY else
                                     "digest" if key in DIGEST else "channel", title))
                    self.assertNotIn(PID, event.body)
        self.assertNotIn("Invited + Joined", format_event(1, 5, []).title)
        self.assertIn("joined", format_event(1, 1, []).title)
        self.assertIn("automatically", format_event(2, 9, []).title)
        self.assertEqual(format_event(3, 10, [11]).category, "Construction")

    def test_role_events_keep_actor_target_and_one_position(self):
        extra = [PID, 10403, OTHER, 11003, 9]
        self.assertEqual(lookup_players(2, 6, extra), ((PID, 10403), (OTHER, 11003)))
        self.assertEqual(format_event(2, 6, extra, actor="Mei", target="Lin").body,
                         "Mei appointed Lin as **Guild Steward**.")
        self.assertEqual(format_event(2, 7, extra, actor="Mei", target="Lin").body,
                         "Mei removed Lin from the **Guild Steward** position.")
        self.assertIn("from Mei to Lin automatically", format_event(2, 9, extra[:4], actor="Mei", target="Lin").body)
        view = format_event(2, 6, [*extra[:4], 10001], actor="Mei", target="Lin")
        self.assertEqual(view.body, "")
        self.assertEqual(view.visibility, "staff")
        self.assertNotIn(PID, format_event(2, 6, extra, actor=PID, target=OTHER).body)
        self.assertEqual(lookup_players(2, 7, [PID, True, OTHER, 11003]), (None, (OTHER, 11003)))

    def test_approved_non_role_details_require_valid_fields(self):
        self.assertIn("Hall of Heroes", format_event(3, 11, [1, 3]).body)
        self.assertIn("Lin", format_event(3, 24, ["Lin"]).body)
        self.assertIn("stage **5**", format_event(4, 26, ["Lin", 5]).body)
        self.assertIn("Landlords", format_event(6, 27, ["Lin", 1]).body)
        self.assertIn("Lin watered", format_event(7, 31, [PID, 10403], actor="Lin").body)
        self.assertNotIn(PID, format_event(8, 38, [PID, 10403]).body)
        self.assertEqual(format_event(4, 29, ["unverified reward details"]).body, "")

    def test_league_uses_installed_group_names_not_bosses(self):
        fixtures = [(21, 1, "Placed in", "Stealth Jester"),
                    (22, 2, "Advances to", "Jesting Hero"),
                    (23, 3, "Finished in", "Jesting God"),
                    (23, 4, "Finished in", "Jesting Sage")]
        for event, group, verb, label in fixtures:
            with self.subTest(event=event, group=group):
                view = format_event(5, event, [3, group], boss_names={3: "Lucky Seventeen"})
                self.assertIn("Rank: **3**", view.body)
                self.assertIn(f"{verb}: **{label}**", view.body)
                self.assertNotIn("Boss", view.body)
                self.assertNotIn("Lucky Seventeen", view.body)
        self.assertEqual(format_event(5, 21, [3, 550]).body, "Rank: **3**")
        self.assertEqual(format_event(5, 21, ["oops", True]).body, "")

    def test_fortune_and_wall_routine_events_are_visible(self):
        for n in (31, 32, 33, 34, 35, 36, 47):
            with self.subTest(event=n):
                view = format_event(7, n, [PID, 10403, 500, 500])
                self.assertEqual(view.visibility, "digest" if n in (31, 32) else "channel")
                self.assertNotIn("10403", view.body)
        first = format_event(7, 35, [PID, 10403, 5, 500])
        weekly = format_event(7, 36, [PID, 10403, 5, 500])
        self.assertIn("first", first.title)
        self.assertIn("weekly", weekly.title)
        self.assertIn("500", first.body)
        self.assertEqual(format_event(4, 28, [11]).body, "Reached level 11.")
        for n in (39, 40, 42, 43, 45, 46):
            self.assertEqual(format_event(8, n, []).visibility, "digest")
        for n in (38, 41, 44):
            view = format_event(8, n, [PID, 10403])
            self.assertEqual(view.visibility, "digest" if n in (31, 32) else "channel")
            self.assertNotIn(PID, view.body)

    def test_scheduled_times_and_safe_player_names(self):
        view = format_event("4", "13", [PID, 10403, [19, 15]], actor="@everyone *example*")
        self.assertIn("19:15", view.body)
        self.assertNotIn("@everyone", view.body)
        self.assertIn(r"\*example\*", view.body)
        self.assertEqual(lookup_player(4, 13, [PID, 10403, [19, 15]]), (PID, 10403))
        self.assertIsNone(lookup_player(7, 35, [PID, 10403]))
        self.assertIn("Day 6, 20:30", format_event(4, 18, [[6, 20, 30], [7, 19, 15]]).body)
        self.assertIn("Day 2, 18:15", format_event(4, 19, [5, [2, 18, 15]]).body)
        self.assertEqual(format_event(4, 19, [5, [8, 25, 61]]).body, "")

    def test_malformed_or_future_data_never_gets_published(self):
        self.assertEqual(format_event(13, 51, ["SECRET"]).visibility, "diagnostic")
        self.assertEqual(format_event(7, 21, [3, 2]).visibility, "diagnostic")
        self.assertEqual(format_event(5, 21, {"raw": "SECRET"}).body, "")
        rows = list(iter_event_rows({"5": [[21, TS, [3, 2]], [True, TS], [22, None], "malformed"],
                                     None: [[22, TS]], "7": None}))
        self.assertEqual(rows, [{"timestamp": TS, "category_id": 5, "event_id": 21, "extra": [3, 2]}])


class GuildEventCogTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_poll_entry_point_with_isolated_inputs(self):
        # Use the actual discord.Embed implementation, but stub settings and
        # the existing request adapter before importing the cog. Nothing logs in.
        settings = types.ModuleType("settings")
        settings.logger = logging.getLogger("guild_event_offline")
        settings.BASE_DIR = ROOT
        for name in ("WWM_UID", "WWM_FULL_GUILD_URL", "CLUB_ID", "WWM_REDIS_PLAYER_URL"):
            setattr(settings, name, None)
        adapter = types.ModuleType("utility.wwm")
        adapter._wwm_api_post = AsyncMock(side_effect=AssertionError("network forbidden"))
        constants = types.ModuleType("utility.api_constants")
        constants.BOSS_NAMES = {3: "Lucky Seventeen"}
        spec = importlib.util.spec_from_file_location("_offline_event_log_cog", ROOT / "cogs/event_log_cog.py")
        cogmod = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"settings": settings, "utility.wwm": adapter,
                                     "utility.api_constants": constants}):
            spec.loader.exec_module(cogmod)

        channel = types.SimpleNamespace(send=AsyncMock())
        staff = types.SimpleNamespace(send=AsyncMock())
        bot = types.SimpleNamespace(get_channel=lambda id: {100: channel, 101: staff}.get(id))
        cog = cogmod.EventLogCog(bot)
        names = {PID: "@everyone *fixture*", OTHER: "Lin"}
        resolver = AsyncMock(side_effect=lambda pid, host: names.get(pid))
        with patch.object(cogmod, "resolve_player_name", resolver):
            self.assertEqual(await cog._resolve_name(PID, 10403), names[PID])
            self.assertIsNone(await cog._resolve_name("InvalidPlayer001", 10403))
        cog._resolve_name = AsyncMock(side_effect=lambda pid, host: names.get(pid))
        payload = {"result": {"event_log": {"event_logs": {
            "1": [[5, TS + 2, [PID, 10403, OTHER, 11003]], [2, TS + 4, [PID, 10403]], [3, TS + 8, [PID, 10403, OTHER, 11003]]],
            "2": [[6, TS + 12, [PID, 10403, OTHER, 11003, 9]]],
            "4": [[28, TS + 3, [11]]], "5": [[21, TS + 1, [3, 2]]],
            "7": [[35, TS + 6, [PID, 10403, 500, 500]], [31, TS + 9, [PID, 10403]],
                  [32, TS + 10, []], [33, TS + 11, [200]]],
            "8": [[38, TS + 5, [PID, 10403]]],
            "13": [[51, TS + 7, ["DO NOT SHOW THIS"]]],
        }}}}
        write_cursor = AsyncMock()
        options = dict(get_channel_id=AsyncMock(return_value=100),
                       get_staff_channel_id=AsyncMock(return_value=101),
                       get_last_timestamp=AsyncMock(return_value=TS),
                       set_last_timestamp=write_cursor, fetch_event_log_raw=AsyncMock(return_value=payload))
        with patch.multiple(cogmod, **options, is_staff_channel=lambda *_: True):
            count = await cog._poll()
        self.assertEqual(count, 10)
        write_cursor.assert_awaited_once_with(TS + 12)
        self.assertEqual(channel.send.await_count, 7)
        self.assertEqual(staff.send.await_count, 3)
        adapter._wwm_api_post.assert_not_called()
        public = [call.kwargs for call in channel.send.await_args_list]
        private = [call.kwargs for call in staff.send.await_args_list]
        self.assertIn("Jesting Hero", public[0]["embed"].description)
        self.assertIn("Reached level 11", public[1]["embed"].description)
        self.assertIn("member left", public[2]["embed"].title.lower())
        self.assertIn("Guild activity digest", public[-1]["embed"].title)
        self.assertIn("watered", public[-1]["embed"].description)
        self.assertIn("Member removed", private[1]["embed"].title)
        self.assertIn("Guild Steward", private[-1]["embed"].description)
        self.assertIn("Lin", private[-1]["embed"].description)
        self.assertTrue(all(k["allowed_mentions"].to_dict() == {"parse": []} for k in public + private))
        combined = " ".join(f"{k['embed'].title} {k['embed'].description}" for k in public + private)
        for forbidden in ("10403", PID, "@everyone", "DO NOT SHOW THIS", "Invited + Joined"):
            self.assertNotIn(forbidden, combined)
        channel.send.reset_mock()
        staff.send.reset_mock()
        cog._resolve_name.reset_mock()
        with patch.multiple(cogmod, **options, is_staff_channel=lambda *_: False):
            self.assertEqual(await cog._poll(), 7)
        staff.send.assert_not_awaited()
        self.assertNotIn("Guild Steward", str(channel.send.await_args_list))
        self.assertFalse(any(call.args[0] == OTHER for call in cog._resolve_name.await_args_list))


if __name__ == "__main__":
    unittest.main()
