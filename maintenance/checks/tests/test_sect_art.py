"""Offline command tests. No bot startup, credentials, Discord, or game traffic."""
import ast
import asyncio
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

from utility import sect_art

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
                    self.assertEqual(text.count("** votes"), displayed)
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

        resolve = AsyncMock(return_value=([{"rank": 1, "pid": "x", "votes": 42}], {"x": "Test"}, {"x": "9"}))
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
