"""Offline command tests. No bot startup, credentials, Discord, or game traffic."""
import ast
import asyncio
import datetime
import io
import logging
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands
from discord.webhook.async_ import async_context, handle_message_parameters

from utility import sect_art, sect_history

ROOT = Path(__file__).resolve().parents[3]
BANNER_URL = "attachment://sect-1.png"


def load_node(file, name, nested=None, **scope):
    tree = ast.parse((ROOT / "cogs" / file).read_bytes())
    node = next(n for n in ast.walk(tree) if getattr(n, "name", None) == name)
    if nested:
        node = next(n for n in node.body if getattr(n, "name", None) == nested)
    node.decorator_list = []
    names = {"discord": discord, "json": json, "asyncio": asyncio, "logger": logging.getLogger(__name__),
             "respond_with_sect_banner": sect_art.respond_with_sect_banner,
             "sect_candidate_text": sect_art.sect_candidate_text,
             "sect_clip_nickname": sect_art.sect_clip_nickname,
             "sect_display_units": sect_art.sect_display_units,
             "sect_profile_number_id": sect_art.sect_profile_number_id,
             "archived_rankings": sect_history.archived_rankings,
             "history_result_lines": sect_history.history_result_lines,
             "live_election_cutoff": sect_history.live_election_cutoff,
             "live_election_score": sect_history.live_election_score,
             "sect_card": sect_art.sect_card, "LayoutView": discord.ui.LayoutView,
             "SCHOOL_NAMES": {1: "Well of Heaven"}, "SCHOOL_EMOTES": {},
             "PURPLE": 1, "BLURPLE": 2, **scope}
    data = ast.parse("from __future__ import annotations")
    data.body.append(node)
    exec(compile(data, file, "exec"), names)
    return names[node.name]


def serialize(args):
    params = handle_message_parameters(**args)
    if params.payload is not None:
        return params.payload
    return json.loads(next(p["value"] for p in params.multipart if p["name"] == "payload_json"))


def build_card(filename):
    view = discord.ui.LayoutView()
    view.add_item(sect_art.sect_card("Election", ["Test rankings"], 1, filename))
    return view


def assert_card(test, components, *, art):
    test.assertEqual(len(components), 1)
    test.assertEqual(components[0]["type"], 17)
    children = components[0]["components"]
    if art:
        test.assertEqual(children[0]["type"], 12)
        test.assertEqual(children[0]["items"][0]["media"]["url"], BANNER_URL)
        test.assertEqual(children[1]["type"], 10)
    else:
        test.assertEqual(children[0]["type"], 10)
        test.assertNotIn(12, [child["type"] for child in children])
    return children


class SectBannerTests(unittest.IsolatedAsyncioTestCase):
    def test_index_matches_pngs(self):
        banners = json.loads((sect_art.BANNER_DIR / "index.json").read_text())["banners"]
        self.assertEqual(len(banners), 11)
        runtime = ast.parse((ROOT / "utility/api_constants.py").read_bytes())
        schools = next(ast.literal_eval(n.value) for n in runtime.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "SCHOOL_NAMES" for t in n.targets))
        self.assertTrue(set(schools) - {100} <= set(map(int, banners)))
        for sid, item in banners.items():
            path = sect_art._banner_path(int(sid))
            self.assertEqual(path.name, item["filename"])
            data = path.read_bytes()
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
        self.assertIsNone(sect_art._banner_path(100))

    async def test_upload_is_v2_and_gallery_is_first(self):
        for edit in (False, True):
            send = AsyncMock()
            name = await sect_art.respond_with_sect_banner(
                send, build_card, SimpleNamespace(), 1, edit=edit,
            )
            self.assertEqual(name, "sect-1.png")
            args = send.await_args.kwargs
            payload = serialize(args)
            self.assertEqual(payload["flags"] & 32768, 32768)
            self.assertFalse(payload.get("content"))
            self.assertFalse(payload.get("embeds"))
            self.assertEqual(payload["attachments"], [{"id": 0, "filename": name}])
            children = assert_card(self, payload["components"], art=True)
            self.assertEqual(children[1]["content"], "## Election")

    async def test_missing_asset_or_attach_permission(self):
        for interface, sid in ((SimpleNamespace(), 100),
                               (SimpleNamespace(app_permissions=discord.Permissions.none()), 1),
                               (SimpleNamespace(filesize_limit=1), 1)):
            send = AsyncMock()
            self.assertIsNone(await sect_art.respond_with_sect_banner(send, build_card, interface, sid))
            send.assert_awaited_once()
            payload = serialize(send.await_args.kwargs)
            assert_card(self, payload["components"], art=False)
            self.assertNotIn("attachments", payload)

    async def test_upload_rejection_retries_v2_without_gallery(self):
        failure = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "No files")
        edit = AsyncMock(side_effect=[failure, None])
        result = await sect_art.respond_with_sect_banner(
            edit, build_card, SimpleNamespace(), 1, edit=True,
        )
        self.assertIsNone(result)
        self.assertEqual(edit.await_count, 2)
        for call, art in zip(edit.await_args_list, (True, False)):
            payload = serialize(call.kwargs)
            assert_card(self, payload["components"], art=art)
            self.assertEqual("attachments" in payload, art)

    async def test_default_election_renders_two_lines_per_rank_and_only_the_banner(self):
        rows = [
            {"score": 3000 - rank, "player_info": {
                "base": {"nickname": f"Player {rank}", "level": 90 + rank,
                         "number_id": f"{rank:010d}", "body_type": 0},
                "head": {"head": 1013},
            }} for rank in range(1, 16)
        ]
        fetch = AsyncMock(return_value={"code": 0, "result": {"rank_list": rows, "rank_total_len": 32}})
        action = load_node("wwm_cog.py", "sect_election", get_sect_election_ranking=fetch)
        interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()),
                                      edit_original_response=AsyncMock())
        await action(None, interaction, SimpleNamespace(value="1"))
        fetch.assert_awaited_once_with(1, limit=15)
        interaction.edit_original_response.assert_awaited_once()
        payload = serialize(interaction.edit_original_response.await_args.kwargs)
        self.assertEqual(payload["attachments"], [{"id": 0, "filename": "sect-1.png"}])
        children = assert_card(self, payload["components"], art=True)
        self.assertEqual([item["type"] for item in children], [12, 10, 10, 14, 10, 14, 10, 1])
        body = "\n".join(item["content"] for item in children if item["type"] == 10)
        self.assertIn("Showing 15 of 32 candidates", body)
        self.assertNotIn("\n\n", body)
        top, outside = children[4]["content"], children[6]["content"]
        self.assertTrue(top.startswith("### Top 10\n"))
        self.assertIn("**#4** **Player 4**", top)
        self.assertIn("**#10** **Player 10**", top)
        self.assertNotIn("**#11**", top)
        self.assertTrue(outside.startswith("### Outside the top 10\n**#11** **Player 11**"))
        self.assertNotIn("**#10**", outside)
        for rank in range(1, 16):
            prefix = f"**#{rank}** " if rank > 3 else ""
            self.assertIn(
                f"{prefix}**Player {rank}** · **{3000 - rank:,}** votes\n"
                f"Lv. {90 + rank} · ID `{rank:010d}`", body,
            )

    async def test_sect_election_uses_the_cutoff_for_each_leaderboard(self):
        rows = [{"score": 1500 - rank, "player_info": {
            "base": {"nickname": f"Candidate {rank}", "level": 100, "number_id": f"{rank:010d}"},
        }} for rank in range(1, 26)]
        schools = {2: "Masked Troupe", 6: "Midnight Blades"}
        for school_id, cutoff, role in ((2, 7, "Virtuoso spots"), (6, 10, "Sufferer Commander spots")):
            for requested, displayed in ((0, 1), (cutoff, cutoff), (cutoff + 1, cutoff + 1), (25, 20)):
                with self.subTest(sect=schools[school_id], requested=requested):
                    fetch = AsyncMock(return_value={"code": 0, "result": {
                        "rank_list": rows, "rank_total_len": len(rows),
                    }})
                    action = load_node("wwm_cog.py", "sect_election", SCHOOL_NAMES=schools,
                                       get_sect_election_ranking=fetch)
                    interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()),
                                                  edit_original_response=AsyncMock())
                    await action(None, interaction, SimpleNamespace(value=str(school_id)), requested)
                    fetch.assert_awaited_once_with(school_id, limit=displayed)
                    payload = serialize(interaction.edit_original_response.await_args.kwargs)
                    self.assertEqual(payload["attachments"], [{"id": 0, "filename": f"sect-{school_id}.png"}])
                    self.assertEqual(len(payload["components"]), 1)
                    children = payload["components"][0]["components"]
                    self.assertEqual(children[0]["items"][0]["media"]["url"], f"attachment://sect-{school_id}.png")
                    types = [12, 10, 10, 14, 10] + ([14, 10] if displayed > cutoff else []) + [1]
                    self.assertEqual([item["type"] for item in children], types)
                    text = "\n".join(item["content"] for item in children if item["type"] == 10)
                    self.assertIn(f"Showing {displayed} of 25 candidates", text)
                    unit = "Iridescent Flag votes" if school_id == 2 else "Karma Points"
                    self.assertEqual(text.count(f"** {unit}"), displayed)
                    self.assertNotIn("** votes", text)
                    top = children[4]["content"]
                    self.assertTrue(top.startswith(f"### Top {cutoff} · {role}\n"))
                    if displayed >= cutoff:
                        self.assertIn(f"**#{cutoff}** **Candidate {cutoff}** ", top)
                    if displayed > cutoff:
                        outside = children[6]["content"]
                        self.assertNotIn(f"**#{cutoff + 1}**", top)
                        self.assertTrue(outside.startswith(
                            f"### Outside the top {cutoff}\n**#{cutoff + 1}** **Candidate {cutoff + 1}** "
                        ))
                        self.assertIn(f"Lv. 100 · ID `{cutoff + 1:010d}`", outside)

    async def test_live_election_labels_all_eleven_schools_and_does_not_invent_scores_or_cutoffs(self):
        expected = {
            1: ("Well of Heaven", "votes", 10),
            2: ("Masked Troupe", "Iridescent Flag votes", 7),
            3: ("Raging Tides", "wine votes", 10),
            4: ("Silver Needle", "votes", 10),
            5: ("Lone Cloud", None, None),
            6: ("Midnight Blades", "Karma Points", 10),
            8: ("Inkbound Order", None, None),
            10: ("Hollow Vale", None, None),
            11: ("Nine Mortal Ways", "votes", 10),
            12: ("Velvet Shade", "votes", 10),
            13: ("Mohist Hill", "weighted review score", 10),
        }
        table = json.loads((ROOT / "assets/wwm/current/tables.json").read_text(encoding="utf-8"))
        self.assertEqual(set(expected), {int(sid) for sid in table["api_constants"]["school_names"] if int(sid) != 100})
        for sid, (school, unit, cutoff) in expected.items():
            with self.subTest(school=school):
                rows = [{
                    "player_info": {"base": {"nickname": f"Candidate {i}", "number_id": str(4000000000+i)}},
                    "ud": {"ts": 1781234567},
                } for i in range(12)]
                rows[0]["score"] = 12345
                rows[2]["score"] = 0
                rows[3]["score"] = {"rank_wjg_elder_hl": [1, 20, 3]}
                fetch = AsyncMock(return_value={"code": 0, "result": {"rank_list": rows}})
                cmd = load_node("wwm_cog.py", "sect_election",
                                SCHOOL_NAMES={sid: school}, get_sect_election_ranking=fetch)
                interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()),
                                              edit_original_response=AsyncMock())
                await cmd(None, interaction, SimpleNamespace(value=str(sid)), 12)
                fetch.assert_awaited_once_with(sid, limit=12)
                children = serialize(interaction.edit_original_response.await_args.kwargs)["components"][0]["components"]
                text = "\n".join(item["content"] for item in children if item["type"] == 10)
                self.assertIn(f"**12,345** {unit}" if unit else "Score: **12,345**", text)
                self.assertIn(f"**0** {unit}" if unit else "Score: **0**", text)
                self.assertEqual(text.count("Score unavailable"), 10)
                if cutoff:
                    self.assertIn(f"### Top {cutoff}", text)
                    self.assertIn(f"### Outside the top {cutoff}", text)
                else:
                    self.assertIn("### Current standings", text)
                    self.assertNotIn("Outside the top", text)
                    self.assertNotIn("votes", text)
                self.assertNotIn("1781234567", text)
                self.assertNotIn("Erudition", text)
                self.assertEqual(len(children[-1]["components"][0]["options"]), 12)

    async def test_masked_troupe_keeps_its_cutoff_when_banner_is_rejected(self):
        rows = [
            {"score": 1, "player_info": {"base": {"nickname": "Candidate", "number_id": str(4000100000 + i)}}}
            for i in range(8)
        ]
        fetch = AsyncMock(return_value={"code": 0, "result": {"rank_list": rows}})
        action = load_node("wwm_cog.py", "sect_election", SCHOOL_NAMES={2: "Masked Troupe"},
                           get_sect_election_ranking=fetch)
        sent = []
        async def edit(**kwargs):
            sent.append(serialize(kwargs))
            if len(sent) == 1:
                raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "No files")
        interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()),
                                      edit_original_response=edit)
        await action(None, interaction, SimpleNamespace(value="2"), 8)
        self.assertEqual(len(sent), 2)
        self.assertIn("attachments", sent[0])
        self.assertNotIn("attachments", sent[1])
        children = sent[1]["components"][0]["components"]
        self.assertEqual([item["type"] for item in children], [10, 10, 14, 10, 14, 10, 1])
        self.assertEqual(children[-1]["components"][0]["options"],
                         sent[0]["components"][0]["components"][-1]["components"][0]["options"])
        self.assertEqual(len(children[-1]["components"][0]["options"]), 8)
        self.assertIn("### Top 7 · Virtuoso spots", children[3]["content"])
        self.assertTrue(children[5]["content"].startswith("### Outside the top 7\n**#8**"))

    async def test_twenty_adversarial_names_with_all_valid_profile_options_fit_card(self):
        nickname = "*" * 50 + "\U0001F980" * 50 + "\n@everyone"
        rows = [
            {"score": 18446744073709551615, "player_info": {"base": {
                "nickname": nickname, "level": "\U0001F980" * 24, "number_id": str(4000010000+i),
            }}}
            for i in range(20)
        ]
        fetch = AsyncMock(return_value={"code": 0, "result": {"rank_list": rows}})
        action = load_node("wwm_cog.py", "sect_election", get_sect_election_ranking=fetch)
        interaction = SimpleNamespace(user=SimpleNamespace(id=11), response=SimpleNamespace(send_message=AsyncMock()),
                                      edit_original_response=AsyncMock())
        await action(None, interaction, SimpleNamespace(value="1"), 20)
        fetch.assert_awaited_once_with(1, limit=20)
        args = interaction.edit_original_response.await_args.kwargs
        view = args["view"]
        text = "\n".join(item.content for item in view.walk_children() if isinstance(item, discord.ui.TextDisplay))
        self.assertLessEqual(sect_art.sect_display_units(text), 3900)
        self.assertLessEqual(view.total_children_count, 40)
        self.assertEqual(text.count("**18,446,744,073,709,551,615** votes"), 20)
        self.assertEqual(text.count("Lv. " + "\U0001F980" * 24), 20)
        self.assertIn("### Outside the top 10", text)
        select = next(item for item in view.walk_children() if isinstance(item, discord.ui.Select))
        self.assertEqual([o.value for o in select.options], [str(4000010000+i) for i in range(20)])
        self.assertTrue(all(sect_art.sect_display_units(o.label) <= 100 for o in select.options))
        self.assertTrue(all(o.label.startswith(f"#{i} ") for i,o in enumerate(select.options,1)))
        self.assertIn("\u2026", text)
        payload = serialize(args)
        self.assertEqual(payload["allowed_mentions"]["parse"], [])

    async def test_dropdown_opens_real_handler_only_for_listed_ids_and_owner(self):
        rows = []
        for value in ("4000000009", "4000000009", "12", None, "\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19\uff10"):
            rows.append({"score": 7, "player_info": {"base": {"nickname": "Name", "number_id": value}}})
        fetch = AsyncMock(return_value={"code": 0, "result": {"rank_list": rows}})
        action = load_node("wwm_cog.py", "sect_election", get_sect_election_ranking=fetch)
        show = load_node("wwm_cog.py", "_open_sect_candidate_profile", WWM_UID="test", WWM_TOKEN="test")
        actor = SimpleNamespace(_sect_profile_pending=set(), _sect_profile_cooldowns=
            commands.CooldownMapping.from_cooldown(1, 10, lambda i: i.user.id))
        profile = SimpleNamespace(upgrade_avatar=AsyncMock())
        opened = discord.File(io.BytesIO(b"demo"), filename="test.jpg")
        async def build_profile(_number_id, click, *, ephemeral):
            self.assertIs(click.response.type, discord.InteractionResponseType.deferred_message_update)
            self.assertFalse(ephemeral)
            return profile, [opened]
        actor._build_player_profile_view = AsyncMock(side_effect=build_profile)
        actor._open_sect_candidate_profile = lambda click, number_id: show(actor, click, number_id)
        command = SimpleNamespace(user=SimpleNamespace(id=11), response=SimpleNamespace(send_message=AsyncMock()),
                                  edit_original_response=AsyncMock())
        await action(actor, command, SimpleNamespace(value="1"))
        view = command.edit_original_response.await_args.kwargs["view"]
        select = next(item for item in view.walk_children() if isinstance(item, discord.ui.Select))
        self.assertEqual([o.value for o in select.options], ["4000000009"])
        actor._build_player_profile_view.assert_not_awaited()

        def click(user_id):
            return SimpleNamespace(user=SimpleNamespace(id=user_id),
                                   response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                                   edit_original_response=AsyncMock(),
                                   followup=SimpleNamespace(send=AsyncMock(return_value=object())))
        select._values = ["4000000009"]
        stranger = click(12)
        await select.callback(stranger)
        stranger.response.send_message.assert_awaited_once()
        self.assertTrue(stranger.response.send_message.await_args.kwargs["ephemeral"])
        select._values = ["4000000000"]
        invalid = click(11)
        await select.callback(invalid)
        invalid.response.send_message.assert_awaited_once()
        self.assertTrue(invalid.response.send_message.await_args.kwargs["ephemeral"])
        actor._build_player_profile_view.assert_not_awaited()

        select._values = ["4000000009"]
        owner = click(11)
        owner.type = discord.InteractionType.component
        owner.id, owner.token, owner._session = 83, "fake-interaction-token", object()
        owner._state = SimpleNamespace(http=SimpleNamespace(proxy=None, proxy_auth=None))
        owner.response = discord.InteractionResponse(owner)
        adapter = SimpleNamespace(create_interaction_response=AsyncMock(return_value={"interaction": {"id": "83"}}))
        adapter_context = async_context.set(adapter)
        try:
            await select.callback(owner)
        finally:
            async_context.reset(adapter_context)
        adapter.create_interaction_response.assert_awaited_once()
        self.assertEqual(adapter.create_interaction_response.await_args.kwargs["params"].payload, {"type": 6})
        actor._build_player_profile_view.assert_awaited_once_with("4000000009", owner, ephemeral=False)
        owner.followup.send.assert_awaited_once()
        public = owner.followup.send.await_args.kwargs
        self.assertFalse(public["ephemeral"])
        self.assertTrue(public["wait"])
        self.assertIs(public["view"], profile)
        self.assertEqual(public["files"], [opened])
        self.assertEqual(public["allowed_mentions"].to_dict()["parse"], [])
        owner.edit_original_response.assert_not_awaited()
        await profile.avatar_task
        profile.upgrade_avatar.assert_awaited_once_with(profile._original_message)
        # discord.File doesn't own a caller-provided BytesIO; close() restores its close method.
        self.assertEqual(opened.fp.close, opened._closer)
        self.assertEqual(actor._sect_profile_pending, set())

        repeat = click(11)
        await select.callback(repeat)
        repeat.response.send_message.assert_awaited_once()
        self.assertTrue(repeat.response.send_message.await_args.kwargs["ephemeral"])
        actor._build_player_profile_view.assert_awaited_once()
        repeat.followup.send.assert_not_awaited()
        fetch.assert_awaited_once_with(1, limit=15)
        command.edit_original_response.assert_awaited_once()

    async def test_selected_profile_unavailable_or_failed_leaves_private_recovery_message(self):
        show = load_node("wwm_cog.py", "_open_sect_candidate_profile", WWM_UID="test", WWM_TOKEN="test",
                         logger=SimpleNamespace(exception=lambda *_: None))
        for builder_error in (False, True):
            with self.subTest(builder_error=builder_error):
                builder = AsyncMock(side_effect=RuntimeError("internal") if builder_error else None,
                                    return_value=(None, None))
                actor = SimpleNamespace(_sect_profile_pending=set(), _sect_profile_cooldowns=
                    commands.CooldownMapping.from_cooldown(1, 10, lambda i: i.user.id),
                    _build_player_profile_view=builder)
                click = SimpleNamespace(user=SimpleNamespace(id=11),
                                        response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                                        edit_original_response=AsyncMock(),
                                        followup=SimpleNamespace(send=AsyncMock()))
                await show(actor, click, "4000000009")
                click.response.defer.assert_awaited_once_with(thinking=False)
                [call] = click.followup.send.await_args_list
                self.assertTrue(call.kwargs["ephemeral"])
                self.assertNotIn("internal", call.args[0])
                self.assertNotIn("view", call.kwargs)
                click.edit_original_response.assert_not_awaited()
                self.assertEqual(actor._sect_profile_pending, set())

    async def test_profile_reply_upload_failure_closes_file_and_clears_pending(self):
        show = load_node("wwm_cog.py", "_open_sect_candidate_profile", WWM_UID="test", WWM_TOKEN="test",
                         logger=SimpleNamespace(exception=lambda *_: None))
        f = discord.File(io.BytesIO(b"sample"), filename="sample.webp")
        profile = SimpleNamespace(upgrade_avatar=AsyncMock())
        actor = SimpleNamespace(_sect_profile_pending=set(), _sect_profile_cooldowns=
            commands.CooldownMapping.from_cooldown(1, 10, lambda i: i.user.id),
            _build_player_profile_view=AsyncMock(return_value=(profile, [f])))
        failure = discord.HTTPException(SimpleNamespace(status=413, reason="Too large"), "Upload rejected")
        click = SimpleNamespace(user=SimpleNamespace(id=11),
                                response=SimpleNamespace(send_message=AsyncMock(), defer=AsyncMock()),
                                edit_original_response=AsyncMock(),
                                followup=SimpleNamespace(send=AsyncMock(side_effect=[failure, None])))
        await show(actor, click, "4000000009")
        click.response.defer.assert_awaited_once_with(thinking=False)
        first, second = click.followup.send.await_args_list
        self.assertFalse(first.kwargs["ephemeral"])
        self.assertEqual(first.kwargs["files"], [f])
        self.assertTrue(second.kwargs["ephemeral"])
        self.assertNotIn("files", second.kwargs)
        self.assertIn("Couldn't open", second.args[0])
        click.edit_original_response.assert_not_awaited()
        self.assertEqual(f.fp.close, f._closer)
        self.assertEqual(actor._sect_profile_pending, set())
        profile.upgrade_avatar.assert_not_awaited()

    async def test_no_retry_on_uncertain_delivery(self):
        send = AsyncMock(side_effect=OSError("connection dropped"))
        with self.assertRaises(OSError):
            await sect_art.respond_with_sect_banner(send, build_card, SimpleNamespace(), 1)
        send.assert_awaited_once()

    async def test_election_command_keeps_rankings_and_only_uploads_on_success(self):
        fetch = AsyncMock()
        action = load_node("wwm_cog.py", "sect_election", get_sect_election_ranking=fetch)
        entry = {"score": 42, "player_info": {"base": {
            "nickname": "Test Candidate", "level": 12, "number_id": 99}}}
        for rows in ([entry] * 20, [entry] * 11, [entry] * 10, [entry], []):
            fetch.reset_mock(return_value=True)
            fetch.return_value = {"code": 0, "result": {"rank_list": rows}}
            interaction = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()),
                                          edit_original_response=AsyncMock())
            await action(None, interaction, SimpleNamespace(value="1"), 25)
            fetch.assert_awaited_once_with(1, limit=20)
            args = interaction.edit_original_response.await_args.kwargs
            if rows:
                payload = serialize(args)
                children = assert_card(self, payload["components"], art=True)
                body = " ".join(child["content"] for child in children if child["type"] == 10)
                self.assertEqual(body.count("Test Candidate"), len(rows))
                self.assertIn("**42** votes", body)
                self.assertIn(f"Showing {len(rows)} of {len(rows)} candidates", body)
                self.assertEqual(body.count("Lv. 12 · ID `99`"), len(rows))
                self.assertEqual(body.count("### Top 10"), 1)
                self.assertEqual(sum(child["type"] == 14 for child in children), 2 if len(rows) > 10 else 1)
                self.assertEqual("### Outside the top 10" in body, len(rows) > 10)
            else:
                self.assertIn("No election data", args["embed"].description)
                self.assertNotIn("attachments", args)

    async def test_status_labels_existing_scores_without_extra_requests_or_false_zeroes(self):
        expected = {
            1: "votes", 2: "Iridescent Flag votes", 3: "wine votes", 4: "votes",
            5: None, 6: "Karma Points", 8: None, 10: None, 11: "votes", 12: "votes",
            13: "weighted review score",
        }
        for sid, unit in expected.items():
            with self.subTest(sid=sid):
                cmd = load_node("sect_cog.py", "sect_status", SCHOOL_NAMES={sid: "Test school"},
                                settings=SimpleNamespace(SECT_CHANNELS={"example": 124}),
                                WELL_OF_HEAVEN_ID=1, GMT8_TZ=datetime.timezone(datetime.timedelta(hours=8)),
                                datetime=datetime)
                actor = SimpleNamespace(sect_states={sid: {"last_snapshot": [
                    {"nickname": "Player 1", "votes": 10000},
                    {"nickname": "Player 2", "votes": 0},
                    {"nickname": "Player 3", "votes": None},
                    {"nickname": "Player 4", "votes": 4},
                ], "last_snapshot_ts": 1797162675, "thread_id": 125}},
                                        sect_hourly_task=SimpleNamespace(is_running=lambda:True),
                                        _resolve_school_id_from_key=lambda k:sid)
                send = AsyncMock()
                await cmd(actor, SimpleNamespace(response=SimpleNamespace(send_message=send)), str(sid))
                send.assert_awaited_once()
                data = send.await_args.kwargs
                self.assertTrue(data["ephemeral"])
                fields = {f.name:f.value for f in data["embed"].fields}
                self.assertIn("<#124>",fields["Channel"])
                self.assertIn("<#125>",fields["Thread"])
                self.assertIn("1797162675",fields["Last Snapshot"])
                top = fields["Current Top 3"]
                self.assertIn(f"**10,000** {unit}" if unit else "Score: **10,000**", top)
                self.assertIn(f"**0** {unit}" if unit else "Score: **0**", top)
                self.assertIn("**Player 3** · Score unavailable", top)
                self.assertNotIn("Player 4", top)
                self.assertLessEqual(sect_art.sect_display_units(top),1024)
                actor.sect_states[sid]["last_snapshot"] = [{"nickname": "_" * 1000}, None]
                await cmd(actor, SimpleNamespace(response=SimpleNamespace(send_message=send)), str(sid))
                top = next(f.value for f in send.await_args.kwargs["embed"].fields if f.name == "Current Top 3")
                self.assertEqual(top.count("Score unavailable"), 2)
                self.assertIn("**Unknown**", top)
                self.assertLessEqual(sect_art.sect_display_units(top),1024)

    async def test_history_renders_saved_places_even_when_identity_lookup_is_partial_or_fails(self):
        chief = {
            "1": ["internal-a", 101, 0, {"hs_rank": [1, 0, 1794743734]}],
            "2": ["internal-b", 101, 0, {"rank_wjg_elder_hl": [1, 131400, 1794661200]}],
            "3": ["internal-c", 102, 0, {"rank_wjg_elder_education": [1, 4858065, 1794661200]}],
        }
        partial = {"code": 0, "result": {
            "internal-a":{"base":None}, "internal-b": None,
            "internal-c":{"base":{"nickname":"Teacher","number_id":4000000001}},
            "unrequested":{"base":{"nickname":"Do not show","number_id":"1234567890"}},
        }}
        for incoming in (partial, {"code": 0, "result": None}, {"code": 0, "result":[]},
                         {"code": 0, "result": {"internal-a": {"base":{"nickname":[], "number_id":{}}}}},
                         None, TimeoutError("simulated timeout"), OSError("simulated connection failure")):
            with self.subTest(incoming=type(incoming).__name__):
                lookup = AsyncMock(side_effect=incoming) if isinstance(incoming, Exception) else AsyncMock(return_value=incoming)
                resolver = load_node("sect_cog.py", "_resolve_player_info_for_history",
                                     get_bulk_players_info_multi_hostnum=lookup)
                cursor = SimpleNamespace(fetchone=AsyncMock(return_value=(1794743734,json.dumps(chief))))
                db = AsyncMock()
                db.__aenter__.return_value = SimpleNamespace(execute=AsyncMock(return_value=cursor))
                view_type = load_node("sect_cog.py", "SectCog", "SectHistoryView",
                                      aiosqlite=SimpleNamespace(connect=lambda _:db),
                                      SCHOOL_NAMES={8:"Inkbound Order"})
                cog = SimpleNamespace(db_path="unused",_resolve_player_info_for_history=lambda data: resolver(None,data))
                view = view_type(cog, 8, 7)
                view._loaded = True
                view.total_sessions = 1
                view.banner_filename = "sect-8.png"
                edits=[]
                async def record(**kwargs):
                    edits.append(serialize(kwargs))
                interaction = SimpleNamespace(response=SimpleNamespace(edit_message=record),
                                              edit_original_response=record,user=SimpleNamespace(id=7))
                with self.assertLogs(level=logging.DEBUG) if isinstance(incoming, Exception) else patch.object(asyncio, "wait_for", wraps=asyncio.wait_for) as checked:
                    await view._show_session(interaction, 1)
                if not isinstance(incoming, Exception):
                    checked.assert_awaited_once()
                    self.assertEqual(checked.await_args.kwargs["timeout"], 10)
                self.assertEqual(len(edits),2)
                roster = "\n".join(x["content"] for x in edits[-1]["components"][0]["components"] if x["type"] == 10)
                self.assertIn("**#1** **Unknown** · War of Words #1", roster)
                self.assertIn("**#2** **Unknown** · Erudition #1", roster)
                if incoming is partial:
                    self.assertIn("**#3** **Teacher** (`4000000001`) · Teaching #1", roster)
                    self.assertNotIn("Player details unavailable",roster)
                else:
                    self.assertIn("**#3** **Unknown** · Teaching #1", roster)
                    self.assertIn("Player details unavailable", roster)
                self.assertNotIn("internal-", roster)
                self.assertNotIn("Do not show", roster)
                btn = next(x for x in view.walk_children() if isinstance(x,discord.ui.Button) and x.label=="View tracks")
                await btn.callback(interaction)
                tracks = "\n".join(x["content"] for x in edits[-1]["components"][0]["components"] if x["type"] == 10)
                self.assertIn("131,400** Erudition points", tracks)
                self.assertIn("4,858,065** Teaching points", tracks)
                self.assertIn("### Debate · War of Words\n**#1** **Unknown**", tracks)
                lookup.assert_awaited_once_with({101:["internal-a","internal-b"],102:["internal-c"]},fields=["base"])
                cursor.fetchone.assert_awaited_once()

    async def test_inkbound_archived_session_shows_two_track_placements_for_same_dean(self):
        # Shape observed in saved session 1: one Dean appeared in two tracks.
        chief = {
            "3": ["b", 101, 0, {"hs_rank": [2, 0, 1794743734]}],
            "1": ["a", 101, 0, {
                "hs_rank": [1, 0, 1794743734],
                "rank_wjg_elder_hl": [1, 131400, 1794661200],
            }],
            "2": ["t", 102, 0, {"rank_wjg_elder_education": [1, 4858065, 1794661200]}],
        }
        lookup = AsyncMock(return_value={"result": {
            "a": {"base": {"nickname": "Two Tracks", "number_id": "0123456789"}},
            "b": {"base": {"nickname": "Debater"}},
            "t": {"base": {"nickname": "Teacher"}},
        }})
        resolver = load_node("sect_cog.py", "_resolve_player_info_for_history",
                             get_bulk_players_info_multi_hostnum=lookup)
        cursor = SimpleNamespace(fetchone=AsyncMock(return_value=(1794743734, json.dumps(chief))))
        db = AsyncMock()
        db.__aenter__.return_value = SimpleNamespace(execute=AsyncMock(return_value=cursor))
        view_type = load_node("sect_cog.py", "SectCog", "SectHistoryView",
                              aiosqlite=SimpleNamespace(connect=lambda _: db),
                              SCHOOL_NAMES={8: "Inkbound Order"})
        cog = SimpleNamespace(db_path="unused", _resolve_player_info_for_history=lambda data: resolver(None, data))
        view = view_type(cog, 8, 7)
        view._loaded = True
        view.sessions = [(1, 1794743734)]
        view.total_sessions = 1
        view.banner_filename = "sect-8.png"
        edits = []
        async def record(**kwargs):
            edits.append(serialize(kwargs))
        interaction = SimpleNamespace(response=SimpleNamespace(edit_message=record, send_message=AsyncMock()),
                                      edit_original_response=record, user=SimpleNamespace(id=7))
        await view._show_session(interaction, 1)

        def view_text():
            final = edits[-1]["components"][0]["components"]
            return "\n".join(x["content"] for x in final if x["type"] == 10)

        self.assertEqual(len(edits), 2)
        roster = view_text()
        self.assertIn("### Dean roster", roster)
        self.assertEqual(roster.count("Two Tracks"), 1)
        self.assertIn("**#1** **Two Tracks** (`0123456789`) · Erudition #1 · War of Words #1", roster)
        self.assertIn("**#2** **Teacher** · Teaching #1", roster)
        self.assertIn("**#3** **Debater** · War of Words #2", roster)
        self.assertLess(roster.index("Teacher"), roster.index("Debater"))
        self.assertIn("**3** archived entries", roster)

        tracks_button = next(i for i in view.walk_children() if isinstance(i, discord.ui.Button)
                             and i.label == "View tracks")
        denied = SimpleNamespace(response=SimpleNamespace(send_message=AsyncMock()), user=SimpleNamespace(id=8))
        await tracks_button.callback(denied)
        self.assertTrue(denied.response.send_message.await_args.kwargs["ephemeral"])
        self.assertEqual(len(edits), 2)
        await tracks_button.callback(interaction)
        tracks = view_text()
        self.assertEqual(tracks.count("Two Tracks"), 2)
        self.assertIn("**#1** **Two Tracks** (`0123456789`) · **131,400** Erudition points", tracks)
        self.assertIn("**#1** **Teacher** · **4,858,065** Teaching points", tracks)
        self.assertIn("### Debate · War of Words\n**#1** **Two Tracks** (`0123456789`)\n**#2** **Debater**", tracks)
        back = next(i for i in view.walk_children() if isinstance(i, discord.ui.Button)
                    and i.label == "Back to roster")
        await back.callback(interaction)
        self.assertEqual(view_text(), roster)
        self.assertEqual(len(edits), 4)
        lookup.assert_awaited_once_with({101: ["a", "b"], 102: ["t"]}, fields=["base"])
        cursor.fetchone.assert_awaited_once()
        for out in edits:
            self.assertNotIn("attachments", out)
            media = out["components"][0]["components"][0]
            self.assertEqual(media["items"][0]["media"]["url"], "attachment://sect-8.png")
        for content in (roster, tracks):
            self.assertEqual(content.count("<t:"), 1)
            self.assertNotIn("1794661200", content)
            self.assertNotIn("votes", content)
        self.assertEqual(edits[-1]["components"][0]["components"][-1]["components"][0]["custom_id"], "back_to_index")

    def test_inkbound_roster_keeps_first_archived_place_merges_badges_and_does_not_merge_unknowns(self):
        chief = {
            "11": [None, 101, 0, {"hs_rank": [5, 0, 1]}],
            "6": ["a", 101, 0, {"hs_rank": [3, 0, 1], "rank_wjg_elder_hl": [1, 1250, 1]}],
            "2": ["a", 101, 0, {"hs_rank": [2, 0, 1]}],
            "9": [None, 101, 0, {}],
            "12": ["b", 101, 0, {"made_up": [1, 999999, 1]}],
        }
        rows = sect_history.archived_rankings(chief)
        text = "\n".join(x or "" for x in sect_history.history_result_lines(
            8, rows, {"a": "Dean A", "b": "Dean B"}, {},
        ))
        self.assertEqual(text.count("Dean A"), 1)
        self.assertIn("**#2** **Dean A** · Erudition #1 · War of Words #2", text)
        self.assertIn("**#9** **Unknown** · Track placement unavailable", text)
        self.assertIn("**#11** **Unknown** · War of Words #5", text)
        self.assertIn("**#12** **Dean B** · Track placement unavailable", text)
        self.assertNotIn("**#6**", text)
        self.assertNotIn("999", text)
        self.assertIn("incomplete, duplicated or unrecognized", text)

    def test_inkbound_roster_and_track_card_budgets(self):
        chief = {str(i): [str(i), 100, 0, {
            "rank_wjg_elder_hl": [i, 2200 + i, 1],
            "rank_wjg_elder_education": [i, 4400 + i, 1],
            "hs_rank": [i, 0, 1],
        }] for i in range(1, 25)}
        rows = sect_history.archived_rankings(chief)
        names = {str(i): "_" * 60 + "🦀" * 40 for i in range(1, 25)}
        number_ids = {str(i): str(4000000000 + i) for i in range(1, 25)}
        for show_tracks in (False, True):
            with self.subTest(show_tracks=show_tracks):
                view = discord.ui.LayoutView()
                lines = ["**Recorded:** <t:1797162675:f>"] + sect_history.history_result_lines(
                    8, rows, names, number_ids, inkbound_tracks=show_tracks,
                )
                view.add_item(sect_art.sect_card("Inkbound Order - Election Session #2", lines, 1, "sect-8.png",
                                                discord.ui.ActionRow(discord.ui.Button(label="Back"),
                                                                     discord.ui.Button(label="Toggle"))))
                parts = [i.content for i in view.walk_children() if isinstance(i, discord.ui.TextDisplay)]
                combined = "\n".join(parts)
                self.assertLessEqual(sect_art.sect_display_units(combined), 3900)
                self.assertLessEqual(view.total_children_count, 40)
                if show_tracks:
                    self.assertIn("Erudition · Scholars' Hearth", combined)
                    self.assertIn("### Teaching", combined)
                    self.assertIn("Debate · War of Words", combined)
                    self.assertIn("Showing 20 of 72 saved results", combined)
                else:
                    self.assertIn("Dean roster", combined)
                    self.assertIn("`4000000020`) · Erudition #20 · Teaching #20 · War of Words #20", combined)
                    self.assertIn("Showing 20 of 24 saved results", combined)

    def test_history_units_only_use_votes_where_supported(self):
        expected = {
            1:("Hall Masters","votes"), 2:("Virtuosos","Iridescent Flag votes"),
            3:("Marshals","wine votes"), 4:("Divine Healers","votes"),
            6:("Sufferers' Trials","Karma Points"), 11:("Clan Masters","votes"),
            12:("Flower Messengers","votes"), 13:("Grand Artisans","weighted review score"),
            5:("Archived standings","score"), 10:("Archived standings","score"),
        }
        data=sect_history.archived_rankings({"1":["x",10,3445,{}]})
        for sid, (group,unit) in expected.items():
            with self.subTest(sid=sid):
                lines = sect_history.history_result_lines(sid,data,{"x":"Candidate"},{})
                self.assertIn(f"### {group}",lines)
                self.assertTrue(any(f"**3,445** {unit}" in (line or "") for line in lines))

    def test_history_unknown_fields_do_not_become_votes_or_totals(self):
        raw = {"bogus": ["ignored", 101, 37, {}], "2": ["a", 101, 0, {"future_track":[1,9000]}],
               "1": ["b", 101, "n/a", {"rank_wjg_elder_hl":[1,None,7], "hs_rank": [2,0,7]}],
               "3": ["c", 101, 0, {"rank_wjg_elder_education":[False,4,7]}]}
        rows = sect_history.archived_rankings(raw)
        self.assertEqual([r["rank"] for r in rows], [1,2,3])
        text = "\n".join(x or "" for x in sect_history.history_result_lines(8, rows, {"b":"Candidate"}, {}, inkbound_tracks=True))
        self.assertIn("value unavailable", text)
        self.assertIn("unrecognized", text)
        self.assertIn("**#2** **Candidate**", text)
        self.assertNotIn("9,000", text)
        self.assertNotIn("votes", text)
        self.assertEqual(sect_history.archived_rankings({"1":[{},2]}), [])
        self.assertEqual(sect_history.archived_rankings([]), [])

    def test_history_measures_escaped_text_and_component_limits(self):
        rows = sect_history.archived_rankings({str(i):[f"p{i}",10,2000+i,{}] for i in range(1,24)})
        names={f"p{i}":"_"*60+"\U0001F980"*40 for i in range(1,24)}
        number_ids={f"p{i}":str(4000000000+i) for i in range(1,24)}
        lines=["**Recorded:** <t:1797162675:f>"] + sect_history.history_result_lines(1,rows,names,number_ids)
        view = discord.ui.LayoutView()
        view.add_item(sect_art.sect_card("Well of Heaven - Election Session #48", lines, 1, "sect-1.png",
                                        discord.ui.ActionRow(discord.ui.Button(label="Back"))))
        parts=[i.content for i in view.walk_children() if isinstance(i,discord.ui.TextDisplay)]
        combined="\n".join(parts)
        self.assertLessEqual(sect_art.sect_display_units(combined), 3900)
        self.assertLessEqual(view.total_children_count, 40)
        self.assertEqual(combined.count("** votes"),20)
        self.assertIn("**2,020** votes", combined)
        self.assertIn("`4000000020`", combined)
        self.assertIn("Showing 20 of 23 saved results",combined)

    async def test_empty_history_stays_ephemeral_with_optional_banner(self):
        async def run(allowed):
            cursor = SimpleNamespace(fetchall=AsyncMock(return_value=[]))
            db = AsyncMock()
            db.__aenter__.return_value = SimpleNamespace(execute=AsyncMock(return_value=cursor))
            view_type = load_node("sect_cog.py", "SectCog", "SectHistoryView",
                                  aiosqlite=SimpleNamespace(connect=lambda _: db), SCHOOL_NAMES={5:"Lone Cloud"})
            cmd = load_node("sect_cog.py", "sect_history")
            cog = SimpleNamespace(db_path="unused", SectHistoryView=view_type)
            send = AsyncMock()
            interaction = SimpleNamespace(response=SimpleNamespace(send_message=send),
                                          user=SimpleNamespace(id=7),
                                          original_response=AsyncMock(),
                                          app_permissions=SimpleNamespace(attach_files=allowed))
            await cmd(cog,interaction,"5")
            cursor.fetchall.assert_awaited_once()
            send.assert_awaited_once()
            args = dict(send.await_args.kwargs)
            self.assertTrue(args.pop("ephemeral"))
            payload = serialize(args)
            children = payload["components"][0]["components"]
            self.assertEqual([x["type"] for x in children], [12,10,10] if allowed else [10,10])
            self.assertIn("No saved results",children[-1]["content"])
            self.assertEqual("attachments" in payload, allowed)
        await run(True)
        await run(False)

    async def test_history_initial_and_navigation_keep_gallery_no_reupload(self):
        class RecordingResponse:
            def __init__(self):
                self.edits = []
            async def edit_message(self, **kwargs):
                self.edits.append(serialize(kwargs))

        view_type = load_node("sect_cog.py", "SectCog", "SectHistoryView",
                              aiosqlite=SimpleNamespace(connect=lambda _: db))
        cursor = SimpleNamespace(fetchone=AsyncMock(return_value=(1234567890, "{}")))
        db = AsyncMock()
        db.__aenter__.return_value = SimpleNamespace(execute=AsyncMock(return_value=cursor))
        def session_select(_, options):
            return discord.ui.Select(options=options)

        resolve = AsyncMock(return_value=(sect_history.archived_rankings({"1": ["x", 7, 42, {}]}),
                                          {"x": "Test"}, {"x": "9"}))
        cog = SimpleNamespace(db_path="unused", SessionSelect=session_select, _resolve_player_info_for_history=resolve)
        view = view_type(cog, 1, 7)
        view._loaded = True
        view.sessions = [(i, 1234567890) for i in range(1, 12)]
        view.total_sessions = 11
        send = AsyncMock()
        await sect_art.respond_with_sect_banner(send, await view._show_index(), SimpleNamespace(), 1)
        initial = serialize(send.await_args.kwargs)
        self.assertEqual(view.banner_filename, "sect-1.png")
        children = assert_card(self, initial["components"], art=True)
        self.assertEqual([c["type"] for c in children][-2:], [1, 1])
        self.assertEqual(children[-1]["components"][0]["type"], 3)

        response = RecordingResponse()
        edits = []
        async def edit_original_response(**kwargs):
            edits.append(serialize(kwargs))
        interaction = SimpleNamespace(response=response, edit_original_response=edit_original_response,
                                      user=SimpleNamespace(id=7))
        await next(i for i in view.walk_children() if isinstance(i, discord.ui.Button)
                   and i.label.startswith("Next")).callback(interaction)
        self.assertEqual(view.current_page, 1)
        self.assertIn("Page **2/2**", response.edits[-1]["components"][0]["components"][2]["content"])
        await view._show_session(interaction, 11)
        self.assertEqual(view.children[0].children[-1].children[0].custom_id, "back_to_index")
        await view.children[0].children[-1].children[0].callback(interaction)
        resolve.return_value = ([], {}, {})
        await view._show_session(interaction, 11)
        self.assertIn("No ranking data", edits[-1]["components"][0]["components"][2]["content"])
        for payload in (*response.edits, *edits):
            assert_card(self, payload["components"], art=True)
            self.assertNotIn("attachments", payload)
            self.assertNotIn("embeds", payload)

    async def test_history_rejected_gallery_keeps_controls_and_clears_banner_state(self):
        view_type = load_node("sect_cog.py", "SectCog", "SectHistoryView")
        cog = SimpleNamespace(SessionSelect=lambda _, options: discord.ui.Select(options=options))
        view = view_type(cog, 1, 7)
        view._loaded = True
        view.sessions = [(1, 1234567890)]
        view.total_sessions = 1
        snapshots = []
        async def reject_first(**kwargs):
            snapshots.append(serialize(kwargs))
            if len(snapshots) == 1:
                raise discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "No files")
        await sect_art.respond_with_sect_banner(reject_first, await view._show_index(), SimpleNamespace(), 1)
        self.assertIsNone(view.banner_filename)
        children = assert_card(self, snapshots[1]["components"], art=False)
        self.assertEqual([item["type"] for item in children][-2:], [1, 1])


if __name__ == "__main__":
    unittest.main()
