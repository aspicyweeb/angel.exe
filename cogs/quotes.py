import discord
from discord.ext import commands
import json
import os
from datetime import datetime, timezone
from typing import Optional

class QuoteCog(commands.Cog):
    """Quote messages by mentioning the bot in a reply. Sends to a set channel."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.config_file = "data/quote_config.json"
        os.makedirs("data", exist_ok=True)
        self.config = self._load_config()

    def _load_config(self) -> dict:
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, IOError):
                return {}
        return {}

    def _save_config(self):
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=2)

    def get_quote_channel(self, guild_id: int) -> Optional[int]:
        return self.config.get(str(guild_id), {}).get("channel_id")

    def set_quote_channel(self, guild_id: int, channel_id: int):
        gid = str(guild_id)
        if gid not in self.config:
            self.config[gid] = {}
        self.config[gid]["channel_id"] = channel_id
        self._save_config()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Ignore bots and DMs
        if message.author.bot or not message.guild:
            return

        # Must mention the bot AND be a reply to another message
        if not self.bot.user.mentioned_in(message):
            return

        if not message.reference or not message.reference.message_id:
            return

        # Don't trigger on actual commands that happen to mention the bot
        if message.content.startswith(self.bot.command_prefix) if isinstance(self.bot.command_prefix, str) else False:
            return

        # Fetch the message being quoted
        try:
            quoted = await message.channel.fetch_message(message.reference.message_id)
        except discord.NotFound:
            return

        # Skip if the quoted message is empty
        if not quoted.content and not quoted.attachments and not quoted.embeds:
            return

        # Get the configured quote channel
        channel_id = self.get_quote_channel(message.guild.id)
        if not channel_id:
            return  # No channel set, silently ignore

        quote_channel = message.guild.get_channel(channel_id)
        if not quote_channel or not isinstance(quote_channel, discord.TextChannel):
            return

        # Build the embed
        embed = discord.Embed(
            description=f">>> {quoted.content}" if quoted.content else None,
            color=quoted.author.color or discord.Color.blurple(),
            timestamp=quoted.created_at
        )
        embed.set_author(
            name=quoted.author.display_name,
            icon_url=quoted.author.display_avatar.url
        )
        embed.add_field(
            name="Quoted by",
            value=message.author.mention,
            inline=True
        )
        embed.add_field(
            name="Jump to message",
            value=f"[Click here]({quoted.jump_url})",
            inline=True
        )
        embed.set_footer(text=f"From #{quoted.channel.name}")

        # Add first image attachment if present
        for attachment in quoted.attachments:
            if attachment.content_type and attachment.content_type.startswith("image/"):
                embed.set_image(url=attachment.url)
                break

        try:
            await quote_channel.send(embed=embed)
            # Optional: react to confirm
            await message.add_reaction("✅")
        except discord.Forbidden:
            pass  # No permission to send in quote channel

    @commands.hybrid_command(name="setquotechannel", aliases=["qcset", "setquotes"], description="Set the channel quotes get sent to")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def set_quote_channel_cmd(self, ctx: commands.Context, channel: discord.TextChannel):
        """Set the channel where quoted messages will be posted."""
        self.set_quote_channel(ctx.guild.id, channel.id)
        await ctx.send(f"Quotes will now be sent to {channel.mention}.", ephemeral=True)

    @commands.hybrid_command(name="quotechannel", aliases=["qc", "quoteschannel"], description="Show the current quote channel")
    @commands.guild_only()
    async def show_quote_channel(self, ctx: commands.Context):
        """Show which channel quotes are currently sent to."""
        channel_id = self.get_quote_channel(ctx.guild.id)
        if not channel_id:
            await ctx.send("No quote channel has been set yet. Use `/setquotechannel #channel`.", ephemeral=True)
            return

        channel = ctx.guild.get_channel(channel_id)
        if channel:
            await ctx.send(f"Quotes are currently sent to {channel.mention}.", ephemeral=True)
        else:
            await ctx.send("The quote channel was deleted. Please set a new one.", ephemeral=True)

    @set_quote_channel_cmd.error
    async def set_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("You need Manage Channels permission to set the quote channel.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(QuoteCog(bot))