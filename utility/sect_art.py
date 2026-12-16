"""Optional scenery banners for the sect election commands."""
import json
from pathlib import Path
import re

import discord


BANNER_DIR = Path(__file__).resolve().parents[1] / "assets" / "wwm" / "sect-art" / "banners"


def _banner_path(school_id: int):
    try:
        banner_index = json.loads((BANNER_DIR / "index.json").read_text(encoding="utf-8"))
        name = banner_index["banners"][str(school_id)]["filename"]
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9-]+\.png", name):
            return None
        path = BANNER_DIR / name
        return path if path.is_file() else None
    except (OSError, UnicodeError, KeyError, TypeError, ValueError):
        return None


def sect_card(title, lines, colour, filename=None, *rows):
    """A player-search-style container with the optional cover as its first item."""
    container = discord.ui.Container(accent_colour=colour)
    if filename:
        gallery = discord.ui.MediaGallery()
        gallery.add_item(media=f"attachment://{filename}", description="Sect scenery")
        container.add_item(gallery)
    container.add_item(discord.ui.TextDisplay(f"## {title.strip()}"))
    # Chunk text for rendering; callers still must respect the combined text budget.
    chunk = ""
    for line in lines:
        if line is None:
            if chunk:
                container.add_item(discord.ui.TextDisplay(chunk))
                chunk = ""
            container.add_item(discord.ui.Separator())
            continue
        line = line[:1800]
        if len(chunk) + len(line) > 3700:
            container.add_item(discord.ui.TextDisplay(chunk))
            chunk = ""
        chunk = f"{chunk}\n{line}" if chunk else line
    if chunk:
        container.add_item(discord.ui.TextDisplay(chunk))
    for row in rows:
        container.add_item(row)
    return container


def sect_candidate_text(value, limit=100):
    single_line = " ".join(str(value).split())[:limit]
    return discord.utils.escape_mentions(discord.utils.escape_markdown(single_line))


def sect_display_units(text):
    """Count conservatively, including both UTF-16 units for supplementary characters."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def sect_clip_nickname(value, budget=100, *, markdown=True):
    name = " ".join(str(value or "Unknown").split()) or "Unknown"
    # Re-escape each shortened prefix so a backslash or style marker isn't cut in half.
    for size in range(min(len(name), 100), 0, -1):
        display = name[:size] + ("\u2026" if size < len(name) else "")
        if markdown:
            display = discord.utils.escape_mentions(discord.utils.escape_markdown(display, ignore_links=False))
        if sect_display_units(display) <= budget:
            return display
    return "\u2026" if budget > 0 else ""


def sect_profile_number_id(value):
    number_id = str(value)
    return number_id if re.fullmatch(r"[0-9]{10}", number_id) else None


async def respond_with_sect_banner(
    respond, build_view, interaction, school_id: int, *, edit: bool = False,
):
    """Send only the scenery banner, falling back to a text-only V2 card."""
    kwargs = {"allowed_mentions": discord.AllowedMentions.none()}
    if edit:
        kwargs.update(content=None, embed=None)

    permissions = getattr(interaction, "app_permissions", None)
    can_attach = permissions is None or getattr(permissions, "attach_files", True)
    raw_limit = getattr(interaction, "filesize_limit", None)
    limit = raw_limit if isinstance(raw_limit, int) else 8 * 1024 * 1024
    path = _banner_path(school_id) if can_attach else None
    banner = None
    if path is not None:
        try:
            if path.stat().st_size <= limit:
                banner = discord.File(path, filename=f"sect-{school_id}.png")
        except OSError:
            pass

    if banner is not None:
        try:
            card = build_view(banner.filename)
            if edit:
                await respond(view=card, attachments=[banner], **kwargs)
            else:
                await respond(view=card, file=banner, **kwargs)
            return banner.filename
        except discord.HTTPException as exc:
            if exc.status not in (400, 403, 413):
                raise
        finally:
            banner.close()

    await respond(view=build_view(None), **kwargs)
    return None
