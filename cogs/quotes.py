import discord
from discord.ext import commands
from discord.ui import Button, View
import json
import os
import aiohttp
import io
from typing import Optional
from PIL import Image, ImageDraw, ImageFont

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
    """Quote messages by generating a quote image. Sends to a set channel."""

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

    async def generate_quote_image(self, avatar_url: str, quote_text: str, author_name: str) -> io.BytesIO:
        width, height = 800, 450
        img = Image.new("RGB", (width, height), (20, 20, 22))
        draw = ImageDraw.Draw(img)

        async with aiohttp.ClientSession() as session:
            async with session.get(avatar_url) as resp:
                avatar_bytes = await resp.read()
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
        avatar = avatar.resize((280, 280), Image.Resampling.LANCZOS)

        mask = Image.new("L", avatar.size, 0)
        mask_draw = ImageDraw.Draw(mask)
        mask_draw.ellipse((0, 0, avatar.size[0], avatar.size[1]), fill=255)
        avatar.putalpha(mask)

        img.paste(avatar, (40, 85), avatar)

        try:
            font_quote = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 32)
            font_author = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
        except:
            font_quote = ImageFont.load_default()
            font_author = ImageFont.load_default()

        max_width = 420
        words = quote_text.split()
        lines = []
        current = ""
        for word in words:
            test = current + " " + word if current else word
            bbox = draw.textbbox((0, 0), test, font=font_quote)
            if bbox[2] - bbox[0] <= max_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)

        y = 120
        for line in lines[:5]:
            draw.text((360, y), line, font=font_quote, fill=(255, 255, 255))
            y += 42

        draw.text((360, y + 20), f"— {author_name}", font=font_author, fill=(180, 180, 180))

        buffer = io.BytesIO()
        img.save(buffer, format="PNG")
        buffer.seek(0)
        return buffer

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

        if not quoted.content and not quoted.attachments:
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

        await ctx.typing()

        image_buffer = await self.generate_quote_image(
            avatar_url=quoted.author.display_avatar.url,
            quote_text=quoted.content or " ",
            author_name=quoted.author.display_name
        )

        file = discord.File(image_buffer, filename="quote.png")

        embed = discord.Embed(color=discord.Color.from_rgb(32, 34, 37))
        embed.set_image(url="attachment://quote.png")
        embed.set_footer(
            text=f"Quoted by {ctx.author.display_name} • #{quoted.channel.name}",
            icon_url=ctx.author.display_avatar.url
        )

        view = QuoteView(jump_url=quoted.jump_url)

        try:
            await quote_channel.send(embed=embed, file=file, view=view)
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