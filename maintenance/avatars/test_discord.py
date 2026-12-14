"""Exercise the real Discord views using synthetic data and mocked edits."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch

from utility.avatars import service


class DiscordViews(unittest.IsolatedAsyncioTestCase):
    async def test_chat_and_profile(self):
        from cogs.live_chat_cog import ChatMessageView
        from cogs.wwm_cog import PlayerProfileView
        with tempfile.TemporaryDirectory() as tmp:
            app=service.Service(Path(tmp))
            app.load()
            preview=app.previews['14-male']
            chat=ChatMessageView(author_name='Fixture',body_text='Sample',ts=123,head_id='14',head_avatar_path=preview)
            upload=chat._resolve_files()[0]
            self.assertEqual(upload.fp.read(),preview)
            self.assertTrue(upload.filename.endswith('.webp'))
            upload.close()
            profile=PlayerProfileView('Fixture','0000000000',head_id='14',body_type=1,head_avatar_path=preview)
            key,_=app.default('14-male',256)
            replacement=app.previews['1-female']
            app.cache.remember(key,replacement)
            message=SimpleNamespace(edit=AsyncMock(),guild=None)
            with patch.object(service,'runtime',app):
                await profile.upgrade_avatar(message)
                await profile.upgrade_avatar(message)
            message.edit.assert_awaited_once()
            self.assertEqual(message.edit.await_args.kwargs['attachments'][0].fp.read(),replacement)
            profile.stop()

            # Personalized first frames must upgrade to their own animation, even
            # when a different look for the same portrait is already cached.
            key,_=app.default('14-male',256,dict(single_frame=100021))
            initial=service.Preview(app.previews['1-female'],key)
            equipped=PlayerProfileView('Fixture','0000000000',head_id='14',body_type=1,head_avatar_path=initial)
            app.cache.remember(key,preview)
            message.edit.reset_mock()
            with patch.object(service,'runtime',app):
                await equipped.upgrade_avatar(message)
            message.edit.assert_awaited_once()
            self.assertEqual(message.edit.await_args.kwargs['attachments'][0].fp.read(),preview)
            equipped.stop()
