"""Offline display tests; credentials, game requests and Discord are not used."""
import importlib.util
import logging
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch

from utility.guild_event_display import (
    CATEGORY_NAMES, TITLES, format_event, iter_event_rows, lookup_player,
)

PID = "FixturePlayer001"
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
                    self.assertEqual((event.visibility, event.title), ("channel", title))
                    self.assertNotIn(PID, event.body)
        self.assertNotIn("Invited + Joined", format_event(1, 5, []).title)
        self.assertIn("joined", format_event(1, 1, []).title)
        self.assertIn("automatically", format_event(2, 9, []).title)
        self.assertEqual(format_event(3, 10, [11]).category, "Construction")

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
                self.assertEqual(view.visibility, "channel")
                self.assertNotIn("10403", view.body)
        first = format_event(7, 35, [PID, 10403, 5, 500])
        weekly = format_event(7, 36, [PID, 10403, 5, 500])
        self.assertIn("first", first.title)
        self.assertIn("weekly", weekly.title)
        self.assertIn("500", first.body)
        self.assertEqual(format_event(4, 28, [11]).body, "Reached level 11.")
        for n in (39, 40, 42, 43, 45, 46):
            self.assertEqual(format_event(8, n, []).visibility, "channel")
        for n in (38, 41, 44):
            view = format_event(8, n, [PID, 10403])
            self.assertEqual(view.visibility, "channel")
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
        bot = types.SimpleNamespace(get_channel=lambda _: channel)
        cog = cogmod.EventLogCog(bot)
        cog._resolve_name = AsyncMock(return_value="@everyone *fixture*")
        payload = {"result": {"event_log": {"event_logs": {
            "1": [[5, TS + 2, [PID, 10403]], [2, TS + 4, [PID, 10403]], [3, TS + 8, [PID, 10403]]],
            "4": [[28, TS + 3, [11]]], "5": [[21, TS + 1, [3, 2]]],
            "7": [[35, TS + 6, [PID, 10403, 500, 500]], [31, TS + 9, [PID, 10403]],
                  [32, TS + 10, []], [33, TS + 11, [200]]],
            "8": [[38, TS + 5, [PID, 10403]]],
            "13": [[51, TS + 7, ["DO NOT SHOW THIS"]]],
        }}}}
        write_cursor = AsyncMock()
        with patch.multiple(cogmod, get_channel_id=AsyncMock(return_value=100),
                            get_last_timestamp=AsyncMock(return_value=TS),
                            set_last_timestamp=write_cursor, fetch_event_log_raw=AsyncMock(return_value=payload)):
            count = await cog._poll()
        self.assertEqual(count, 10)
        write_cursor.assert_awaited_once_with(TS + 11)
        self.assertEqual(channel.send.await_count, 10)
        cog._resolve_name.assert_awaited_once_with(PID, 10403)
        adapter._wwm_api_post.assert_not_called()
        calls = [call.kwargs for call in channel.send.await_args_list]
        self.assertEqual([k["embed"].footer.text for k in calls],
                         ["Guild War", "Members", "Events", "Members", "Wall of Glory",
                          "Fortune Tree", "Members", "Fortune Tree", "Fortune Tree", "Fortune Tree"])
        self.assertIn("Jesting Hero", calls[0]["embed"].description)
        self.assertIn("Member invited", calls[1]["embed"].title)
        self.assertIn("Reached level 11", calls[2]["embed"].description)
        self.assertIn("member left", calls[3]["embed"].title.lower())
        self.assertIn("Member removed", calls[6]["embed"].title)
        self.assertIn("watered", calls[7]["embed"].title)
        self.assertTrue(all(call["allowed_mentions"].to_dict() == {"parse": []} for call in calls))
        combined = " ".join(f"{call['embed'].title} {call['embed'].description}" for call in calls)
        for forbidden in ("10403", PID, "@everyone", "DO NOT SHOW THIS", "Invited + Joined"):
            self.assertNotIn(forbidden, combined)


if __name__ == "__main__":
    unittest.main()
