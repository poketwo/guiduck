import io
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from helpers import checks

SLIDES = [path.read_bytes() for path in sorted(Path("assets/wrapped_2026").glob("*.webp"))]
REQUIRED_PERMISSIONS = ("view_channel", "attach_files")


def make_slide(page: int) -> discord.File:
    return discord.File(io.BytesIO(SLIDES[page - 1]), filename=f"wrapped_2026_{page}.webp")


class PageButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"persistent:wrapped_2026:page:(?P<page>\d+)",
):
    """Flips to `page`, which is stored in the custom ID so old messages keep working after a restart."""

    def __init__(self, page: int, label: str, **kwargs):
        self.page = page
        super().__init__(
            discord.ui.Button(
                label=label,
                custom_id=f"persistent:wrapped_2026:page:{page}",
                **kwargs,
            )
        )

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["page"]), item.label)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.edit_message(
            embed=None, attachments=[make_slide(self.page)], view=make_page_view(self.page)
        )


def make_page_view(page: int) -> discord.ui.View:
    # discord.py drops PageButton for everyone when a view with any other kind of button times out, so all
    # three are PageButtons and the view never expires. It also doesn't keep such views in memory.
    view = discord.ui.View(timeout=None)
    blurple = discord.ButtonStyle.blurple
    view.add_item(PageButton(page - 1, "◀", style=blurple, disabled=page == 1))
    view.add_item(PageButton(page, f"{page}/{len(SLIDES)}", disabled=True))
    view.add_item(PageButton(page + 1, "▶", style=blurple, disabled=page == len(SLIDES)))
    return view


class WrappedView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="View our 2026!", style=discord.ButtonStyle.blurple, custom_id="persistent:wrapped_2026:open"
    )
    async def open_wrapped(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(file=make_slide(1), view=make_page_view(1), ephemeral=True)


class Wrapped(commands.Cog):
    """For the Pokétwo Wrapped yearly recap."""

    def __init__(self, bot):
        self.bot = bot

    async def cog_load(self):
        self.view = WrappedView()
        self.bot.add_view(self.view)
        self.bot.add_dynamic_items(PageButton)

    async def cog_unload(self):
        self.view.stop()
        self.bot.remove_dynamic_items(PageButton)

    @commands.hybrid_command(description="Posts the Pokétwo Wrapped 2026 recap.")
    @app_commands.describe(channel="Where to post it. Defaults to this channel.")
    @commands.guild_only()
    @checks.is_admin()
    async def wrapped(self, ctx, channel: discord.TextChannel | discord.Thread = commands.CurrentChannel):
        """Posts the Pokétwo Wrapped 2026 recap, with a button to flip through it privately.

        You must be an admin to use this."""

        permissions = channel.permissions_for(ctx.guild.me)
        send_permission = "send_messages_in_threads" if isinstance(channel, discord.Thread) else "send_messages"
        missing = [x for x in (send_permission, *REQUIRED_PERMISSIONS) if not getattr(permissions, x)]
        if missing:
            raise commands.BotMissingPermissions(missing)

        message = await channel.send(file=make_slide(1), view=self.view)
        if ctx.interaction or channel != ctx.channel:
            await ctx.send(f"Posted: {message.jump_url}", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Wrapped(bot))
