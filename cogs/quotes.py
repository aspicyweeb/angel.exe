import discord
from discord.ext import commands
import json
import os
import aiohttp
import io
import re
from typing import Optional
from PIL import Image, ImageDraw, ImageFont

class QuoteCog(commands.Cog):
    """Quote messages by generating a Make it a Quote style image."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        # Always save next to this file so it survives restarts no matter the working directory
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.config_file = os.path.join(base_dir, "quote_config.json")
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

    def clean_text(self, text: str) -> str:
        text = re.sub(r'<a?:(\w+):\d+>', r':\1:', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    async def generate_quote_image(self, avatar_url: str, quote_text: str, author_name: str, username: str) -> io.BytesIO:
        width, height = 1200, 675
        img = Image.new("RGB", (width, height), (0, 0, 0))
        draw = ImageDraw.Draw(img)

        async with aiohttp.ClientSession() as session:
            async with session.get(avatar_url) as resp:
                avatar_bytes = await resp.read()
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")

        # Avatar only takes the left ~55% of the image
        left_width = int(width * 0.55)
        avatar_height = height
        avatar_width = int(avatar.width * (avatar_height / avatar.height))
        avatar = avatar.resize((avatar_width, avatar_height), Image.Resampling.LANCZOS)

        if avatar_width > left_width:
            crop_left = (avatar_width - left_width) // 2
            avatar = avatar.crop((crop_left, 0, crop_left + left_width, avatar_height))
        else:
            left_width = avatar_width

        # Soft fade on the right edge of the avatar
        fade_width = 180
        gradient = Image.new("L", avatar.size, 255)
        gradient_draw = ImageDraw.Draw(gradient)
        for x in range(fade_width):
            alpha = int(255 * (1 - x / fade_width))
            gradient_draw.line([(avatar.width - fade_width + x, 0), (avatar.width - fade_width + x, avatar.height)], fill=alpha)
        avatar.putalpha(gradient)

        img.paste(avatar, (0, 0), avatar)

        # Larger fonts
        try:
            font_quote = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 52)
            font_author = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 32)
            font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
        except:
            font_quote = ImageFont.load_default()
            font_author = ImageFont.load_default()
            font_small = ImageFont.load_default()

        quote_text = self.clean_text(quote_text)
        text_area_width = width - left_width - 80
        words = quote_text.split()
        lines = []
        current = ""
        for word in words:
            test = f"{current} {word}".strip()
            bbox = draw.textbbox((0, 0), test, font=font_quote)
            if bbox[2] - bbox[0] <= text_area_width:
                current = test
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)

        # Text fully on the black right side
        text_x = left_width + 40
        line_height = 68
        total_text_height = min(len(lines), 5) * line_height
        y_start = (height - total_text_height) // 2 - 50

        for i, line in enumerate(lines[:5]):
            draw.text((text_x, y_start + i * line_height), line, font=font_quote, fill=(255, 255, 255))

        author_y = y_start + min(len(lines), 5) * line_height + 30
        draw.text((text_x, author_y), f"- {author_name}", font=font_author, fill=(255, 255, 255))
        draw.text((text_x, author_y + 40), f"@{username}", font=font_small, fill=(180, 180, 180))

        # Watermark
        draw.text((width - 260, height - 35), "ANGEL.EXE", font=font_small, fill=(90, 90, 90))

        buffer = io.BytesIO()
        img.save(buffer, format="PNG", quality=95)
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
            author_name=quoted.author.display_name,
            username=quoted.author.name
        )

        file = discord.File(image_buffer, filename="quote.png")
        jump_text = f"[Jump to message]({quoted.jump_url})"

        try:
            await quote_channel.send(content=jump_text, file=file)
            await ctx.message.add_reaction("✅")
            await ctx.send("Quoted.", delete_after=2)
        except discord.Forbidden:
            await ctx.send("I don't have permission to send messages in the quote channel.", ephemeral=True)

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