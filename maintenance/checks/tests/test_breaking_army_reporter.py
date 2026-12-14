"""Exercise Discord's actual V2 relay path without a token, database, or server."""
import ast
import logging
import os
from pathlib import Path
import subprocess
import types
import unittest
from unittest.mock import AsyncMock

import discord


class ChatCard:
    def __init__(self, **kwargs):
        self.values = kwargs

    def _resolve_files(self):
        return []


def posting_method():
    p = 'cogs/live_chat_cog.py'
    if os.getenv('WWM_TEST_STAGED_RELAY') == '1':
        code = subprocess.check_output(['git', 'show', ':'+p]).decode('utf8')
    else:
        code = (Path(__file__).resolve().parents[3] / p).read_text(encoding='utf8')
    cls = next(n for n in ast.parse(code).body if isinstance(n, ast.ClassDef) and n.name == 'LiveChatCog')
    method = next(n for n in cls.body if getattr(n, 'name', None) == '_post_v2_for_message')
    preamble = ast.parse('from __future__ import annotations').body
    namespace = dict(discord=discord, ChatMessageView=ChatCard,
                     HeadPickerRequestView=type('StubPicker',(),{}),
                     EmotionUploadView=type('StubEmote',(),{}),
                     ItemShareMessageView=type('StubItem',(),{}),
                     logger=logging.getLogger(__name__))
    exec(compile(ast.Module(body=preamble+[method],type_ignores=[]),p,'exec'),namespace)
    return namespace[method.name]


class BreakingArmyReporterTests(unittest.IsolatedAsyncioTestCase):
    async def render(self, msg, author):
        embed = discord.Embed(description="Breaking Army · Lin cleared in 2m 14s")
        if author:
            embed.set_author(name=author)
        cog = types.SimpleNamespace(format_message_embed=AsyncMock(return_value=embed),
            _get_rank_name=lambda _: 'Unknown', _get_discord_mention=lambda _: '<@123>',
            _avatar_path=lambda *_: 'avatar.png', _should_offer_avatar_picker=lambda *_: False)
        channel=types.SimpleNamespace(send=AsyncMock())
        await posting_method()(cog,channel,msg,None)
        channel.send.assert_awaited_once()
        return channel.send.await_args.kwargs['view'].values

    async def test_verified_clear_uses_the_system_reporter(self):
        view=await self.render({'ext':{'npc_msg_no':1082},'head_id':11},'Guild Steward')
        self.assertEqual(view['author_name'],'Guild Steward')
        self.assertIn('Lin cleared in 2m 14s',view['body_text'])
        for field in ('head_id','head_avatar_path','discord_mention'):
            self.assertIsNone(view[field])

    async def test_malformed_clear_keeps_the_old_fallback(self):
        view=await self.render({'ext':{'npc_msg_no':1082}},None)
        self.assertEqual(view['author_name'],'Unknown (Lv.0)')

    async def test_other_message_preserves_player_header(self):
        view=await self.render({'ext':{'npc_msg_no':1085},'nickname':'Mei','level':50},'Guild Steward')
        self.assertEqual(view['author_name'],'Mei (Lv.50)')
        self.assertEqual(view['discord_mention'],'<@123>')
