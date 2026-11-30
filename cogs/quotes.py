import discord
from discord.ext import commands
from discord.ui import Button, View
import json
import os
from typing import Optional

class QuoteView(View):
    def __init__(self, jump_url: str):
        super().__init__(timeout=None)
        self.add_item(Button(
            label="Jump to original message",
            url=jump_url,
            style=discord.ButtonStyle.link
        ))
        self.add_item(Button(
            label="Remove my Quote",
            style=discord.ButtonStyle.danger,
            custom_id="remove_quote",
            emoji="🗑️"
        ))

class QuoteCog(commands.Cog):
    """Quote messages with !quote. Sends to a set channel."""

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

    @commands.hybrid_command(name="quote", aliases=["q"], description="Quote a message by replying to it")
    @commands.guild_only()
    async def quote(self, ctx: commands.Context):
        if not ctx.message.reference or not ctx.message.reference.message_id:
            await ctx.send("Reply to a message and use `!quote` to quote it.", ephemeral=True)
            return

        try:
            quoted = await ctx.channel.fetch_message(ctx.message.reference.message_id)
        except discord.NotFound:
            await ctx.send("Couldn't find the message you replied to.", ephemeral=True)
            return

        if not quoted.content and not quoted.attachments and not quoted.embeds:
            await ctx.send("That message has nothing to quote.", ephemeral=True)
            return

        channel_id = self.get_quote_channel(ctx.guild.id)
        if not channel_id:
            await ctx.send("No quote channel set. Use `!setquotechannel #channel` first.", ephemeral=True)
            return

        quote_channel = ctx.guild.get_channel(channel_id)
        if not quote_channel or not isinstance(quote_channel, discord.TextChannel):
            await ctx.send("The quote channel is missing. Set a new one with `!setquotechannel`.", ephemeral=True)
            return

        embed = discord.Embed(
            color=discord.Color.from_rgb(32, 34, 37),
            timestamp=quoted.created_at
        )

        quote_text = quoted.content or "*No text*"
        embed.description = f"**{quote_text}**"

        # Big profile picture
        embed.set_image(url=quoted.author.display_avatar.url)

        embed.set_author(
            name=quoted.author.display_name,
            icon_url=quoted.author.display_avatar.url
        )

        embed.set_footer(
            text=f"Quoted by {ctx.author.display_name} • #{quoted.channel.name}",
            icon_url=ctx.author.display_avatar.url
        )

        # If the message had an image, use that instead and put avatar as thumbnail
        for attachment in quoted.attachments:
            if attachment.content_type and attachment.content_type.startswith("image/"):
                embed.set_image(url=attachment.url)
                embed.set_thumbnail(url=quoted.author.display_avatar.url)
                break

        view = QuoteView(jump_url=quoted.jump_url)

        try:
            await quote_channel.send(embed=embed, view=view)
            await ctx.message.add_reaction("✅")
            await ctx.send("Quoted.", delete_after=2)
        except discord.Forbidden:
            await ctx.send("I don't have permission to send messages in the quote channel.", ephemeral=True)

    @commands.Cog.listener()
    async def on_interaction(self, interaction: discord.Interaction):
        if not interaction.data or interaction.data.get("custom_id") != "remove_quote":
            return

        if interaction.message and interaction.message.embeds:
            footer = interaction.message.embeds[0].footer.text or ""
            if f"Quoted by {interaction.user.display_name}" not in footer:
                await interaction.response.send_message("Only the person who quoted this can remove it.", ephemeral=True)
                return

        await interaction.message.delete()
        await interaction.response.send_message("Quote removed.", ephemeral=True)

    @commands.hybrid_command(name="setquotechannel", aliases=["qcset", "setquotes"], description="Set the channel quotes get sent to")
    @commands.guild_only()
    @commands.has_permissions(manage_channels=True)
    async def set_quote_channel_cmd(self, ctx: commands.Context, channel: discord.TextChannel):
        self.set_quote_channel(ctx.guild.id, channel.id)
        await ctx.send(f"Quotes will now be sent to {channel.mention}.", ephemeral=True)

    @commands.hybrid_command(name="quotechannel", aliases=["qc", "quoteschannel"], description="Show the current quote channel")
    @commands.guild_only()
    async def show_quote_channel(self, ctx: commands.Context):
        channel_id = self.get_quote_channel(ctx.guild.id)
        if not channel_id:
            await ctx.send("No quote channel has been set yet. Use `!setquotechannel #channel`.", ephemeral=True)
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