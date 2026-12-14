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
from utility.guild_event_display import DIGEST, STAFF_ONLY, format_event, iter_event_rows, lookup_players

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


async def get_staff_channel_id() -> Optional[int]:
    val = await get_config("staff_channel_id", "0")
    return int(val) if val.isascii() and val.isdecimal() and int(val) > 0 else None


def is_staff_channel(channel, guild):
    """Fail closed: hidden from everyone and all non-managing human roles."""
    if not isinstance(channel, discord.TextChannel) or guild is None or channel.guild.id != guild.id:
        return False
    if channel.permissions_for(guild.default_role).view_channel:
        return False
    for role in guild.roles:
        if not role.is_bot_managed():
            permissions = channel.permissions_for(role)
            if permissions.view_channel and not (permissions.manage_guild or permissions.administrator):
                return False
    for member, overwrite in channel.overwrites.items():
        if isinstance(member, discord.Role) or overwrite.view_channel is not True:
            continue
        # Unresolved overwrite targets are not safe to treat as staff.
        if not isinstance(member, discord.Member):
            return False
        permissions = channel.permissions_for(member)
        if not (member.bot or permissions.manage_guild or permissions.administrator):
            return False
    return True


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
    async def event_log_setup(self, interaction: discord.Interaction, staff: bool = False):
        view = EventLogChannelSelect(self, staff=staff)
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
            await interaction.followup.send(f"✅ Posted {new_count} new event(s).", ephemeral=True)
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

        # No staff events can fall back to the ordinary guild event channel.
        staff_channel = None
        if any((e["category_id"], e["event_id"]) in STAFF_ONLY for e in new_events):
            staff_id = await get_staff_channel_id()
            candidate = self.bot.get_channel(staff_id) if staff_id else None
            if staff_id != channel_id and is_staff_channel(candidate, getattr(channel, "guild", None)):
                staff_channel = candidate
        posted = 0
        digest = []
        lookup_budget = [16]
        for event in new_events:
            try:
                key = (event["category_id"], event["event_id"])
                destination = staff_channel if key in STAFF_ONLY else channel
                if destination is None:
                    continue
                if key in DIGEST:
                    display = await self._describe_event(event, lookup_budget)
                    digest.append(f"**{display.title}** · <t:{event['timestamp']}:t>" +
                                  (f"\n{display.body}" if display.body else ""))
                elif await self._post_event(destination, event, lookup_budget):
                    posted += 1
            except Exception as e:
                logger.error(
                    "Guild event post failed (%s, %s): %s",
                    event["category_id"], event["event_id"], type(e).__name__,
                )

        if digest:
            # Conservative aggregate size; all individual display fields are bounded.
            page = ""
            for entry in digest:
                if len(page) + len(entry) + 2 > 3500:
                    await self._send_digest(channel, page)
                    posted += 1
                    page = ""
                page += ("\n\n" if page else "") + entry
            if page:
                await self._send_digest(channel, page)
                posted += 1
        max_ts = max(e["timestamp"] for e in new_events)
        await set_last_timestamp(max_ts)
        return posted

    async def _send_digest(self, channel, entries):
        await channel.send(embed=discord.Embed(title="Guild activity digest", description=entries),
                           allowed_mentions=discord.AllowedMentions.none())

    async def _describe_event(self, event, lookup_budget):
        cat, ev, extra = event["category_id"], event["event_id"], event["extra"]
        people = []
        for pair in lookup_players(cat, ev, extra):
            if pair is None:
                people.append(None)
                continue
            cached = f"{pair[0]}@{pair[1]}" in self._name_cache
            if not cached and lookup_budget[0] <= 0:
                people.append(None)
                continue
            if not cached:
                lookup_budget[0] -= 1
            people.append(await self._resolve_name(*pair))
        names = people + [None, None]
        return format_event(cat, ev, extra, actor=names[0], target=names[1], boss_names=BOSS_NAMES)

    async def _post_event(self, channel: discord.TextChannel, event: Dict, lookup_budget=None) -> bool:
        display = await self._describe_event(event, [16] if lookup_budget is None else lookup_budget)
        if display.visibility == "diagnostic":
            logger.debug("Unmapped guild event (%s, %s)", event["category_id"], event["event_id"])
            return False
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
        return True

    # --- Name Resolution ---

    async def _resolve_name(self, pid: str, hostnum: int = 10403) -> Optional[str]:
        """Return only a resolved name, never a raw identifier or prefix."""
        cache_key = f"{pid}@{hostnum}"
        if cache_key in self._name_cache:
            return self._name_cache[cache_key]
        name = await resolve_player_name(pid, hostnum)
        if name:
            if len(self._name_cache) >= 4096:
                self._name_cache.pop(next(iter(self._name_cache)))
            self._name_cache[cache_key] = name
        return name


# -----------------------------------------------------------------------------
# Channel Selector View
# -----------------------------------------------------------------------------
class EventLogChannelSelect(discord.ui.View):
    def __init__(self, cog: EventLogCog, *, staff: bool = False):
        super().__init__(timeout=120)
        self.cog = cog
        self.staff = staff

    @discord.ui.select(
        cls=ChannelSelect,
        channel_types=[discord.ChannelType.text],
        placeholder="Select a text channel...",
    )
    async def channel_select(self, interaction: discord.Interaction, select: ChannelSelect):
        selected = select.values[0]
        if not interaction.guild or not interaction.permissions.administrator:
            await interaction.response.send_message("Only a server administrator can configure this log.", ephemeral=True)
            return
        if self.staff:
            channel = interaction.guild.get_channel(selected.id)
            if selected.id == await get_channel_id() or not is_staff_channel(channel, interaction.guild):
                await interaction.response.send_message(
                    "Choose a separate text channel visible only to administrators or roles with Manage Server.",
                    ephemeral=True,
                )
                return
            await set_config("staff_channel_id", str(selected.id))
            message = f"Staff guild log channel set to {selected.mention}."
        else:
            if selected.id == await get_staff_channel_id():
                await interaction.response.send_message("Select a different channel from the staff log.", ephemeral=True)
                return
            await set_config("channel_id", str(selected.id))
            message = f"Event log channel set to {selected.mention}."
        await interaction.response.send_message(message, ephemeral=True)
        self.stop()


# -----------------------------------------------------------------------------
# Setup
# -----------------------------------------------------------------------------
async def setup(bot: commands.Bot):
    cog = EventLogCog(bot)
    await bot.add_cog(cog)
