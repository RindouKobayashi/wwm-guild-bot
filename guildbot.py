import discord
import settings
import asyncio
import logging
from discord.ext import commands
from settings import logger
from control_panel.commands import ObservedTree, install as install_command_observers
from context_menus import translate_context_menu

# Discord Bot Permission
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(
    command_prefix=";",
    intents=intents,
    tree_cls=ObservedTree,
)
install_command_observers(bot)

@bot.event
async def setup_hook():
    from control_panel.telemetry import enabled, heartbeat
    if enabled():
        from control_panel.action_bridge import Bridge
        bot.panel_bridge = Bridge(bot)
        await bot.panel_bridge.start()
        bot.panel_heartbeat = asyncio.create_task(heartbeat(bot))
    # Import cog modules that have persistent views so their module-level
    # register() calls execute BEFORE register_all_views is called.
    from cogs.view_registry import register_all_views
    import cogs.guild_verification_cog  # noqa: F401 — registers VerificationStartView, VerificationAdminView
    import cogs.leaderboard_cog         # noqa: F401 — registers LeaderboardView
    import cogs.wwm_cog                 # noqa: F401 — registers GuildStatusBoard
    import cogs.giveaway_cog            # noqa: F401 — registers PersistentGiveawayView, EndedGiveawayView
    import cogs.market_cog              # noqa: F401 — registers MarketReportView
    register_all_views(bot)
    logger.info("Registered persistent views in setup_hook")

@bot.event
async def on_ready():
    logger.info(f"User: {bot.user} (ID: {bot.user.id})")
    bot.owner_id = settings.BOT_OWNER_ID

    bot.panel_ready = False
    failures = 0
    # Loading cogs
    for cog_file in settings.COGS_DIR.glob("*cog.py"):
        if cog_file.name != "__init__.py":
            ext_name = f"cogs.{cog_file.name[:-3]}"
            if ext_name not in bot.extensions: # Check if extension is already loaded
                try:
                    await bot.load_extension(ext_name)
                    logger.info(f"Loaded cog: {cog_file.name}")
                except Exception as e:
                    failures += 1
                    logger.error(f"Failed to load cog {cog_file.name}: {e}")
            else:
                logger.debug(f"Cog {cog_file.name} already loaded.") # Optional: Log if already loaded

    bot.panel_cog_failures = failures
    # Loading context menus
    translate_context_menu.setup_contextmenu(bot)

    from utility.activity_commands import sync_with_activity
    await sync_with_activity(bot) # Preserve the Portal-managed Activity Launch command.
    bot.panel_ready = not failures and bool(bot.cogs)

async def main():
    import signal
    import os
    loop = asyncio.get_running_loop()
    from control_panel.shutdown import install_shutdown
    install_shutdown(loop, lambda: asyncio.create_task(bot.close()))
    def shutdown_signal(*_):
        loop.call_soon_threadsafe(lambda: asyncio.create_task(bot.close()))
    if os.name == 'nt' and hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, shutdown_signal)
    elif os.name != 'nt':
        loop.add_signal_handler(signal.SIGTERM, shutdown_signal)
    try:
        from utility.emoji_startup import startup as sync_reviewed_icons
        environment = 'production' if settings.branch == 'main' else 'test'
        from utility.game_assets import current as current_assets
        published_assets = current_assets()
        icon_sync = await sync_reviewed_icons(environment, settings.DISCORD_API_TOKEN, assets=published_assets)
        if icon_sync['state'] == 'incomplete':
            logger.warning(icon_sync['message'])
        else:
            logger.info('Reviewed icon sync: %s', icon_sync['state'])
        from control_panel.telemetry import emit
        emit('log', {'level':'WARNING' if icon_sync['state']=='incomplete' else 'INFO',
                     'message':'Reviewed icon sync: '+icon_sync['state'], 'service':'bot'})
        inline_sync = await sync_reviewed_icons(environment, settings.DISCORD_API_TOKEN, kind='inline', assets=published_assets)
        logger.log(logging.WARNING if inline_sync['state']=='incomplete' else logging.INFO,
                   'Reviewed inline emoji sync: %s', inline_sync['state'])
        emit('log', {'level':'WARNING' if inline_sync['state']=='incomplete' else 'INFO',
                     'message':'Reviewed inline emoji sync: '+inline_sync['state'], 'service':'bot'})
        from utility.avatars import service as avatars
        await avatars.start(environment)
        await bot.start(settings.DISCORD_API_TOKEN)
    except KeyboardInterrupt:
        logger.info("Keyboard Interrupt received. Shutting down the bot.")
    finally:
        task = getattr(bot, 'panel_heartbeat', None)
        if task:
            task.cancel()
        bridge = getattr(bot, "panel_bridge", None)
        if bridge:
            await bridge.close()
        from utility.avatars import service as avatars
        await avatars.close()
        logger.info("Closing bot...")
        await bot.close()
        from utility.wwm import close_session
        await close_session()
        logger.info("Bot closed successfully.")

@bot.listen('on_disconnect')
async def panel_disconnect():
    from control_panel.telemetry import emit
    emit('log', {'level': 'WARNING', 'module': 'discord', 'message': 'Discord gateway disconnected'})

@bot.listen('on_command_error')
async def panel_command_error(context, error):
    from control_panel.telemetry import emit
    emit('log', {'level': 'ERROR', 'module': 'discord', 'message': 'Command failed', 'exception': type(error).__name__})

def run():
    loop = asyncio.get_event_loop()
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        logger.info("Keyboard Interrupt received. Shutting down the bot.")
    except RuntimeError as e:
        if "Event loop is closed" not in str(e):
            raise
    finally:
        if not loop.is_closed():
            loop.close()
        logger.info("The bot has been shut down successfully.")

if __name__ == "__main__":
    from control_panel.locks import FileLock
    bot_lock = FileLock(settings.BASE_DIR / 'data' / 'bot-process.lock')
    try:
        run()
    finally:
        bot_lock.close()
