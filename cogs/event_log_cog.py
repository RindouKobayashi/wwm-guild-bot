import discord
from discord import app_commands, ButtonStyle
from discord.ext import commands, tasks
from discord.ui import ChannelSelect
import time
import aiosqlite
from typing import Dict, List, Any, Optional, Set, Tuple
from settings import logger, BASE_DIR, WWM_UID, WWM_FULL_GUILD_URL, CLUB_ID, WWM_REDIS_PLAYER_URL
from utility.wwm import _wwm_api_post
from utility.api_constants import BOSS_NAMES
from utility.guild_event_display import format_event, iter_event_rows, lookup_player

# -----------------------------------------------------------------------------
# Database path
# -----------------------------------------------------------------------------
DB_PATH = BASE_DIR / "data" / "event_log.db"

# -----------------------------------------------------------------------------
# Discord display helpers
# -----------------------------------------------------------------------------


def timestamp_line(ts: int) -> str:
    return f"\n<t:{ts}:F> (<t:{ts}:R>)"


def truncate_pid(pid: str) -> str:
    if isinstance(pid, str) and len(pid) >= 8:
        return pid[:8] + "..."
    return str(pid)


# -----------------------------------------------------------------------------
# Helper: fetch club event log from API
# -----------------------------------------------------------------------------
async def fetch_event_log_raw() -> Optional[Dict[str, Any]]:
    """Call the game API and return the full response dict, or None on failure."""
    payload = {
        "club_id": CLUB_ID,
        "uid": WWM_UID,
        "field_info": {"event_log": []},
        "hostnum": 10103,
    }
    return await _wwm_api_post(WWM_FULL_GUILD_URL, payload, timeout=15)


PLAYER_INFO_URL = WWM_REDIS_PLAYER_URL


async def resolve_player_name(pid: str, hostnum: int = 10403) -> Optional[str]:
    """Fetch a player's nickname by PID using the correct hostnum."""
    try:
        payload = {
            "fields": ["base"],
            "hostnum2pids": {hostnum: [pid]},
        }
        data = await _wwm_api_post(PLAYER_INFO_URL, payload)
        if data and 'result' in data and pid in data['result']:
            base = data['result'][pid].get('base', {})
            name = base.get('nickname')
            if name:
                return name
    except Exception as e:
        logger.debug(f"Name resolution failed for {truncate_pid(pid)}@{hostnum}: {e}")
    return None


# -----------------------------------------------------------------------------
# Database helpers
# -----------------------------------------------------------------------------
async def init_db():
    (BASE_DIR / "data").mkdir(exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        await db.commit()


async def get_config(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT value FROM config WHERE key = ?", (key,))
        row = await cursor.fetchone()
        return row[0] if row else default


async def set_config(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (key, value))
        await db.commit()


async def get_channel_id() -> Optional[int]:
    val = await get_config("channel_id", "0")
    return int(val) if val and int(val) > 0 else None


async def get_last_timestamp() -> int:
    val = await get_config("last_timestamp", "0")
    return int(val)


async def set_last_timestamp(ts: int):
    await set_config("last_timestamp", str(ts))


# -----------------------------------------------------------------------------
# Main Cog
# -----------------------------------------------------------------------------
class EventLogCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._name_cache: Dict[str, str] = {}

    # --- Setup / Teardown ---

    async def cog_load(self):
        await init_db()
        self.poll_event_log.start()
        logger.info("EventLogCog loaded, polling started (60s interval)")

    async def cog_unload(self):
        self.poll_event_log.cancel()
        logger.info("EventLogCog unloaded")

    # --- Tasks ---

    @tasks.loop(seconds=60.0)
    async def poll_event_log(self):
        try:
            await self._poll()
        except Exception as e:
            logger.error(f"Event poll error: {e}", exc_info=True)

    @poll_event_log.before_loop
    async def before_poll(self):
        await self.bot.wait_until_ready()

    # --- Commands ---

    @app_commands.command(name="event_log_setup", description="Set the channel for event log posts")
    @app_commands.default_permissions(administrator=True)
    async def event_log_setup(self, interaction: discord.Interaction):
        view = EventLogChannelSelect(self)
        await interaction.response.send_message(
            "📋 Select the channel where event log messages should be posted:",
            view=view, ephemeral=True,
        )

    @app_commands.command(name="event_log_poll", description="Manually trigger an event poll now")
    @app_commands.default_permissions(administrator=True)
    async def event_log_poll(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            new_count = await self._poll()
            await interaction.followup.send(f"✅ Polled. {new_count} new event(s) found.", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Poll error: {e}", ephemeral=True)

    # --- Core Polling Logic ---

    async def _poll(self) -> int:
        channel_id = await get_channel_id()
        if not channel_id:
            return 0

        channel = self.bot.get_channel(channel_id)
        if not channel:
            logger.warning(f"Event log channel {channel_id} not found")
            return 0

        raw = await fetch_event_log_raw()
        if not raw or 'result' not in raw:
            return 0

        event_log = raw['result'].get('event_log', {}).get('event_logs', {})
        if not event_log:
            return 0

        all_events = list(iter_event_rows(event_log))

        if not all_events:
            return 0

        all_events.sort(key=lambda e: e["timestamp"])
        last_ts = await get_last_timestamp()

        # First run: only last 24 hours
        if last_ts == 0:
            last_ts = int(time.time()) - 86400

        new_events = [e for e in all_events if e["timestamp"] > last_ts]
        if not new_events:
            return 0

        # Process events in chronological order
        for event in new_events:
            try:
                await self._post_event(channel, event)
            except Exception as e:
                logger.error(
                    "Guild event post failed (%s, %s): %s",
                    event["category_id"], event["event_id"], type(e).__name__,
                )

        max_ts = max(e["timestamp"] for e in new_events)
        await set_last_timestamp(max_ts)
        return len(new_events)

    async def _post_event(self, channel: discord.TextChannel, event: Dict):
        cat, ev, extra = event["category_id"], event["event_id"], event["extra"]
        display = format_event(cat, ev, extra, boss_names=BOSS_NAMES)
        if display.visibility == "diagnostic":
            logger.debug("Unmapped or unsupported guild event details (%s, %s)", cat, ev)
        if display.visibility != "channel":
            return  # No staff or digest destination has been configured.

        player = lookup_player(cat, ev, extra)
        if player:
            display = format_event(
                cat, ev, extra, actor=await self._resolve_name(*player), boss_names=BOSS_NAMES,
            )
        icon, color = {
            "Members": ("👥", discord.Color.green),
            "Construction": ("🏗️", discord.Color.orange),
            "Guild War": ("⚔️", discord.Color.gold),
            "Fun Competition": ("🏆", discord.Color.gold),
            "Wall of Glory": ("🏆", discord.Color.gold),
        }.get(display.category, ("📋", discord.Color.blue))
        embed = discord.Embed(
            title=f"{icon} {display.title}",
            description=(display.body + timestamp_line(event["timestamp"])).lstrip("\n"),
            color=color(),
        )
        embed.set_footer(text=display.category)
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    # --- Name Resolution ---

    async def _resolve_name(self, pid: str, hostnum: int = 10403) -> str:
        """Get player nickname from PID using the correct hostnum."""
        if not isinstance(pid, str) or len(pid) != 16:
            return truncate_pid(pid)
        cache_key = f"{pid}@{hostnum}"
        if cache_key in self._name_cache:
            return self._name_cache[cache_key]
        name = await resolve_player_name(pid, hostnum)
        if len(self._name_cache) >= 4096 and cache_key not in self._name_cache:
            self._name_cache.pop(next(iter(self._name_cache)))
        if name:
            self._name_cache[cache_key] = name
            return name
        self._name_cache[cache_key] = truncate_pid(pid)
        return truncate_pid(pid)


# -----------------------------------------------------------------------------
# Channel Selector View
# -----------------------------------------------------------------------------
class EventLogChannelSelect(discord.ui.View):
    def __init__(self, cog: EventLogCog):
        super().__init__(timeout=120)
        self.cog = cog

    @discord.ui.select(
        cls=ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Select a text channel...",
    )
    async def channel_select(self, interaction: discord.Interaction, select: ChannelSelect):
        channel = select.values[0]
        await set_config("channel_id", str(channel.id))
        await interaction.response.send_message(f"✅ Event log channel set to {channel.mention}", ephemeral=True)
        self.stop()


# -----------------------------------------------------------------------------
# Setup
# -----------------------------------------------------------------------------
async def setup(bot: commands.Bot):
    cog = EventLogCog(bot)
    await bot.add_cog(cog)