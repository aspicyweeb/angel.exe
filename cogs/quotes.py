import discord
from discord.ext import commands
import json
import os
import aiohttp
import io
import re
from typing import Optional, List, Tuple
from PIL import Image, ImageDraw, ImageFont

class QuoteCog(commands.Cog):
    """Quote messages by generating a Make it a Quote style image."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        base_dir = os.path.dirname(os.path.abspath(__file__))
        self.config_file = os.path.join(base_dir, "quote_config.json")
        self.font_file = os.path.join(base_dir, "quote_font.ttf")
        self.symbols_font = os.path.join(base_dir, "symbols_font.ttf")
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

    async def get_font(self, size: int) -> ImageFont.FreeTypeFont:
        # Prefer the symbols font (better for decorative / kaomoji characters)
        for path in [self.symbols_font, self.font_file]:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except Exception:
                    continue

        # Download Noto Sans Symbols 2
        if not os.path.exists(self.symbols_font):
            url = "https://github.com/notofonts/notofonts.github.io/raw/main/fonts/NotoSansSymbols2/full/ttf/NotoSansSymbols2-Regular.ttf"
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            with open(self.symbols_font, "wb") as f:
                                f.write(data)
            except Exception:
                pass

        # Fallback broader font
        if not os.path.exists(self.font_file):
            url = "https://github.com/satbyy/go-noto-universal/releases/download/v7.0/GoNotoCurrent-Regular.ttf"
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(url) as resp:
                        if resp.status == 200:
                            data = await resp.read()
                            with open(self.font_file, "wb") as f:
                                f.write(data)
            except Exception:
                pass

        # Try again after downloads
        for path in [self.symbols_font, self.font_file]:
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except Exception:
                    continue

        return ImageFont.load_default()

    def parse_segments(self, text: str) -> List[Tuple[str, Optional[str]]]:
        pattern = re.compile(r'<a?:(\w+):(\d+)>')
        segments = []
        last = 0
        for match in pattern.finditer(text):
            if match.start() > last:
                segments.append((text[last:match.start()], None))
            emote_id = match.group(2)
            segments.append((None, emote_id))
            last = match.end()
        if last < len(text):
            segments.append((text[last:], None))
        return segments

    async def download_emote(self, emote_id: str, session: aiohttp.ClientSession) -> Optional[Image.Image]:
        url = f"https://cdn.discordapp.com/emojis/{emote_id}.png"
        try:
            async with session.get(url) as resp:
                if resp.status == 200:
                    data = await resp.read()
                    return Image.open(io.BytesIO(data)).convert("RGBA")
        except Exception:
            pass
        return None

    async def generate_quote_image(self, avatar_url: str, quote_text: str, author_name: str, username: str) -> io.BytesIO:
        width, height = 1200, 675
        img = Image.new("RGB", (width, height), (0, 0, 0))
        draw = ImageDraw.Draw(img)

        async with aiohttp.ClientSession() as session:
            async with session.get(avatar_url) as resp:
                avatar_bytes = await resp.read()
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")

        left_width = int(width * 0.55)
        avatar_height = height
        avatar_width = int(avatar.width * (avatar_height / avatar.height))
        avatar = avatar.resize((avatar_width, avatar_height), Image.Resampling.LANCZOS)

        if avatar_width > left_width:
            crop_left = (avatar_width - left_width) // 2
            avatar = avatar.crop((crop_left, 0, crop_left + left_width, avatar_height))
        else:
            left_width = avatar_width

        fade_width = 180
        gradient = Image.new("L", avatar.size, 255)
        gradient_draw = ImageDraw.Draw(gradient)
        for x in range(fade_width):
            alpha = int(255 * (1 - x / fade_width))
            gradient_draw.line([(avatar.width - fade_width + x, 0), (avatar.width - fade_width + x, avatar.height)], fill=alpha)
        avatar.putalpha(gradient)

        img.paste(avatar, (0, 0), avatar)

        clean_len = len(quote_text)
        if clean_len < 40:
            quote_size = 64
        elif clean_len < 80:
            quote_size = 52
        elif clean_len < 140:
            quote_size = 42
        else:
            quote_size = 34

        font_quote = await self.get_font(quote_size)
        font_author = await self.get_font(32)
        font_small = await self.get_font(20)

        segments = self.parse_segments(quote_text)
        emote_size = max(40, quote_size - 8)

        emote_images = {}
        async with aiohttp.ClientSession() as session:
            for seg_text, emote_id in segments:
                if emote_id and emote_id not in emote_images:
                    emote_img = await self.download_emote(emote_id, session)
                    if emote_img:
                        emote_images[emote_id] = emote_img.resize((emote_size, emote_size), Image.Resampling.LANCZOS)

        text_x_start = left_width + 40
        max_line_width = width - text_x_start - 40
        lines = []
        current_line = []
        current_width = 0

        for seg_text, emote_id in segments:
            if emote_id:
                if current_width + emote_size > max_line_width and current_line:
                    lines.append(current_line)
                    current_line = []
                    current_width = 0
                current_line.append(("emote", emote_id))
                current_width += emote_size + 10
            else:
                words = seg_text.split()
                for word in words:
                    bbox = draw.textbbox((0, 0), word + " ", font=font_quote)
                    word_width = bbox[2] - bbox[0]
                    if current_width + word_width > max_line_width and current_line:
                        lines.append(current_line)
                        current_line = []
                        current_width = 0
                    current_line.append(("text", word + " "))
                    current_width += word_width
        if current_line:
            lines.append(current_line)

        line_height = quote_size + 16
        max_lines = 6
        total_height = min(len(lines), max_lines) * line_height
        y = (height - total_height) // 2 - 10

        for line in lines[:max_lines]:
            x = text_x_start
            for item_type, data in line:
                if item_type == "text":
                    draw.text((x, y), data, font=font_quote, fill=(255, 255, 255))
                    bbox = draw.textbbox((0, 0), data, font=font_quote)
                    x += bbox[2] - bbox[0]
                elif item_type == "emote" and data in emote_images:
                    emote_img = emote_images[data]
                    img.paste(emote_img, (int(x), int(y + 4)), emote_img)
                    x += emote_size + 8
            y += line_height

        author_y = y + 12
        draw.text((text_x_start, author_y), f"- {author_name}", font=font_author, fill=(255, 255, 255))
        draw.text((text_x_start, author_y + 38), f"@{username}", font=font_small, fill=(180, 180, 180))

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
            await ctx.message.add_reaction("<:whitecheck:1575025828222341242>")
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

    @commands.hybrid_command(name="fixquotes", description="Regenerate old quotes in the quote channel with the new font (edits in place)")
    @commands.guild_only()
    @commands.has_permissions(manage_messages=True)
    async def fix_quotes(self, ctx: commands.Context, limit: int = 200):
        """Scan the quote channel and re-generate images. Edits existing messages (does not re-post)."""
        channel_id = self.get_quote_channel(ctx.guild.id)
        if not channel_id:
            await ctx.send("No quote channel set.", ephemeral=True)
            return

        quote_channel = ctx.guild.get_channel(channel_id)
        if not quote_channel:
            await ctx.send("Quote channel not found.", ephemeral=True)
            return

        await ctx.send(f"Scanning last {limit} messages in {quote_channel.mention}...", ephemeral=True)

        fixed = 0
        failed = 0

        async for message in quote_channel.history(limit=limit):
            if not message.attachments or not message.content:
                continue

            full_match = re.search(r"https://discord\.com/channels/(\d+)/(\d+)/(\d+)", message.content)
            if not full_match:
                continue

            guild_id, chan_id, msg_id = map(int, full_match.groups())
            if guild_id != ctx.guild.id:
                failed += 1
                continue

            try:
                original_channel = ctx.guild.get_channel(chan_id)
                if not original_channel:
                    failed += 1
                    continue

                original = await original_channel.fetch_message(msg_id)

                image_buffer = await self.generate_quote_image(
                    avatar_url=original.author.display_avatar.url,
                    quote_text=original.content or " ",
                    author_name=original.author.display_name,
                    username=original.author.name
                )

                new_file = discord.File(image_buffer, filename="quote.png")

                # Edit in place — does not create a new message
                await message.edit(attachments=[new_file])
                fixed += 1

            except Exception:
                failed += 1
                continue

        await ctx.send(f"Done. Fixed: {fixed} | Failed/skipped: {failed}", ephemeral=True)

    @set_quote_channel_cmd.error
    async def set_error(self, ctx: commands.Context, error):
        if isinstance(error, commands.MissingPermissions):
            await ctx.send("You need Manage Channels permission to set the quote channel.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(QuoteCog(bot))