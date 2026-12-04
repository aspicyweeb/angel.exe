import logging
import uuid
import json
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import storage

log = logging.getLogger("polls")

POLLS_FILE = "polls_data.json"
CONFIG_FILE = "poll_config.json"
COLOR = 0xAEC6CF


def _legacy_file(name: str) -> Optional[dict]:
    root = Path(__file__).resolve().parent.parent
    current = storage.path(name)
    candidates = [
        Path(name),
        root / name,
        Path("/data") / name,
        root / "data" / name,
    ]
    for file in candidates:
        try:
            if not file.is_file():
                continue
            if file.resolve() == current.resolve():
                continue
            data = json.loads(file.read_text(encoding="utf-8"))
        except Exception:
            log.exception("skipped legacy %s", file)
            continue
        if isinstance(data, dict) and data:
            log.info("found legacy %s at %s", name, file)
            return data
    return None


def _choices(vote) -> list:
    raw = vote.get("choices", []) if isinstance(vote, dict) else vote if isinstance(vote, list) else []
    picked = []
    for item in raw:
        try:
            picked.append(int(item))
        except (TypeError, ValueError):
            continue
    return picked


def _clamp_votes(requested: int, option_count: int) -> int:
    try:
        requested = int(requested)
    except (TypeError, ValueError):
        requested = 1
    return max(1, min(requested, option_count, 25))


def _chunks(lines: list, limit: int = 1000) -> list:
    chunks = []
    buf = ""
    for line in lines:
        line = str(line).replace("\n", " ")
        if len(line) > limit:
            line = line[: limit - 1] + "…"
        if buf and len(buf) + 1 + len(line) > limit:
            chunks.append(buf)
            buf = line
        else:
            buf = f"{buf}\n{line}" if buf else line
    if buf:
        chunks.append(buf)
    return chunks


def _select_options(options: list, chosen=None) -> list:
    chosen = {int(i) for i in (chosen or [])}
    used = set()
    built = []
    for i, opt in enumerate(options):
        label = " ".join(str(opt).split())[:100] or f"Option {i + 1}"
        if label in used:
            suffix = f" ({i + 1})"
            label = label[: 100 - len(suffix)] + suffix
        while label in used:
            label = f"{i}-{len(used)}"
        used.add(label)
        built.append(discord.SelectOption(label=label, value=str(i), default=i in chosen))
    return built


def _snowflake(opt: str) -> Optional[int]:
    text = opt.strip()
    if text.startswith("<@"):
        cleaned = text.replace("<@", "").replace(">", "").replace("!", "").strip()
        if cleaned.isdigit():
            return int(cleaned)
        return None
    if text.isdigit() and 17 <= len(text) <= 22:
        return int(text)
    return None


class PollVoteButton(discord.ui.Button):
    def __init__(self, poll_id: str):
        super().__init__(
            label="Vote",
            style=discord.ButtonStyle.primary,
            custom_id=f"pollvote_{poll_id}",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Polls")  # type: Optional[Polls]
        if cog is None:
            return await interaction.response.send_message("Polls aren't loaded.", ephemeral=True)
        try:
            await cog.open_ballot(interaction, self.poll_id)
        except Exception:
            log.exception("couldn't open ballot %s", self.poll_id)
            if interaction.response.is_done():
                return
            await interaction.response.send_message("Couldn't open the vote menu.", ephemeral=True)


class PollView(discord.ui.View):
    """Public persistent button. One per poll, works from any device."""

    def __init__(self, poll_id: str):
        super().__init__(timeout=None)
        self.add_item(PollVoteButton(poll_id))


class LegacyPollSelect(discord.ui.Select):
    """Old menus that were stuck on the poll message. Still accepts a vote, then swaps to the button."""

    def __init__(self, poll_id: str, options: list, max_votes: int):
        max_votes = _clamp_votes(max_votes, len(options))
        super().__init__(
            placeholder=f"Pick up to {max_votes}"[:150],
            min_values=1,
            max_values=max_votes,
            options=_select_options(options),
            custom_id=f"pollsel_{poll_id}",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Polls")  # type: Optional[Polls]
        if cog is None:
            return await interaction.response.send_message("Polls aren't loaded.", ephemeral=True)
        try:
            await cog.cast_vote(interaction, self.poll_id, [int(v) for v in self.values], legacy=True)
        except Exception:
            log.exception("poll vote failed for %s", self.poll_id)
            if interaction.response.is_done():
                return
            await interaction.response.send_message("Couldn't save that vote.", ephemeral=True)


class LegacyPollView(discord.ui.View):
    def __init__(self, poll_id: str, options: list, max_votes: int):
        super().__init__(timeout=None)
        self.add_item(LegacyPollSelect(poll_id, options, max_votes))


class BallotSelect(discord.ui.Select):
    def __init__(self, poll_id: str, options: list, max_votes: int, chosen: list):
        max_votes = _clamp_votes(max_votes, len(options))
        chosen = [i for i in chosen if 0 <= i < len(options)][:max_votes]
        super().__init__(
            placeholder=f"Pick up to {max_votes}"[:150],
            min_values=1,
            max_values=max_votes,
            options=_select_options(options, chosen),
            custom_id=f"pollpick_{poll_id}",
        )
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Polls")  # type: Optional[Polls]
        if cog is None:
            return await interaction.response.send_message("Polls aren't loaded.", ephemeral=True)
        try:
            await cog.cast_vote(interaction, self.poll_id, [int(v) for v in self.values], legacy=False)
        except Exception:
            log.exception("poll vote failed for %s", self.poll_id)
            if interaction.response.is_done():
                return
            await interaction.response.send_message("Couldn't save that vote.", ephemeral=True)


class ClearVoteButton(discord.ui.Button):
    def __init__(self, poll_id: str):
        super().__init__(label="Clear my vote", style=discord.ButtonStyle.secondary)
        self.poll_id = poll_id

    async def callback(self, interaction: discord.Interaction):
        cog = interaction.client.get_cog("Polls")  # type: Optional[Polls]
        if cog is None:
            return await interaction.response.send_message("Polls aren't loaded.", ephemeral=True)
        try:
            await cog.clear_vote(interaction, self.poll_id)
        except Exception:
            log.exception("couldn't clear vote %s", self.poll_id)
            if interaction.response.is_done():
                return
            await interaction.response.send_message("Couldn't clear that vote.", ephemeral=True)


class BallotView(discord.ui.View):
    def __init__(self, poll_id: str, options: list, max_votes: int, chosen: list):
        super().__init__(timeout=300)
        self.add_item(BallotSelect(poll_id, options, max_votes, chosen))
        if chosen:
            self.add_item(ClearVoteButton(poll_id))


class Polls(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.polls = {}
        self.number_emotes = []
        self.bar_empty = "⬜"
        self.bar_fill = "🟥"
        self.bar_length = 10
        self._can_save_polls = True
        self._can_save_config = True
        self.load_all()

    def load_all(self):
        self._load_config()
        self._load_polls()
        if self._normalize_polls() and self._can_save_polls:
            self.save_polls()

    def _load_config(self):
        try:
            if storage.path(CONFIG_FILE).exists():
                self._apply_config(storage.load_obj(CONFIG_FILE))
                return
        except storage.DataError:
            log.exception("poll config is unreadable, leaving it alone")
            self._can_save_config = False
            return
        legacy = _legacy_file(CONFIG_FILE)
        self._apply_config(legacy or {})
        if legacy and self._can_save_config:
            self.save_config()

    def _apply_config(self, data: dict):
        emotes = data.get("number_emotes", [])
        self.number_emotes = [str(e) for e in emotes] if isinstance(emotes, list) else []
        self.bar_empty = str(data.get("bar_empty") or "⬜")
        self.bar_fill = str(data.get("bar_fill") or "🟥")
        try:
            length = int(data.get("bar_length", 10))
        except (TypeError, ValueError):
            length = 10
        self.bar_length = max(1, min(20, length))

    def _load_polls(self):
        try:
            if storage.path(POLLS_FILE).exists():
                data = storage.load_obj(POLLS_FILE)
            else:
                data = _legacy_file(POLLS_FILE) or {}
                self.polls = data if isinstance(data, dict) else {}
                if self.polls:
                    self.save_polls()
                return
        except storage.DataError:
            log.exception("polls file is unreadable, leaving it alone")
            self._can_save_polls = False
            self.polls = {}
            return
        self.polls = data if isinstance(data, dict) else {}

    def _normalize_polls(self) -> bool:
        changed = False
        clean = {}
        for key, poll in self.polls.items():
            if not isinstance(poll, dict):
                changed = True
                continue
            options = poll.get("options")
            if not isinstance(options, list) or not options:
                changed = True
                continue
            pid = str(poll.get("id") or key)
            votes_in = poll.get("votes") if isinstance(poll.get("votes"), dict) else {}
            votes = {}
            for uid, vote in votes_in.items():
                choices = [c for c in _choices(vote) if 0 <= c < len(options)]
                name = str(vote.get("name") or "") if isinstance(vote, dict) else ""
                votes[str(uid)] = {"choices": choices, "name": name}
                if not isinstance(vote, dict) or "choices" not in vote:
                    changed = True
            try:
                max_votes = int(poll.get("max_votes") or 1)
            except (TypeError, ValueError):
                max_votes = 1
                changed = True
            normalized = {
                "id": pid,
                "question": str(poll.get("question") or "Poll"),
                "options": [str(opt) for opt in options],
                "votes": votes,
                "max_votes": max(1, min(25, max_votes)),
                "blind": bool(poll.get("blind")),
                "closed": bool(poll.get("closed")),
            }
            for extra in ("channel_id", "message_id", "guild_id"):
                if poll.get(extra) is not None:
                    try:
                        normalized[extra] = int(poll[extra])
                    except (TypeError, ValueError):
                        changed = True
            if normalized != poll:
                changed = True
            clean[pid] = normalized
        if set(clean) != set(self.polls):
            changed = True
        self.polls = clean
        return changed

    def save_config(self):
        if not self._can_save_config:
            raise storage.DataError("poll config file is corrupt, not overwriting it")
        storage.save(CONFIG_FILE, {
            "number_emotes": self.number_emotes,
            "bar_empty": self.bar_empty,
            "bar_fill": self.bar_fill,
            "bar_length": self.bar_length,
        })

    def save_polls(self):
        if not self._can_save_polls:
            raise storage.DataError("polls file is corrupt, not overwriting it")
        storage.save(POLLS_FILE, self.polls)

    async def cog_load(self):
        self._migrated = False
        self._register_views()
        if self.bot.is_ready():
            await self._migrate_messages()

    def _register_views(self):
        for poll in self.polls.values():
            options = poll.get("options") or []
            if not options:
                continue
            message_id = poll.get("message_id")
            try:
                message_id = int(message_id) if message_id else None
            except (TypeError, ValueError):
                message_id = None
            try:
                self.bot.add_view(PollView(poll["id"]), message_id=message_id)
            except Exception:
                log.exception("couldn't restore vote button %s", poll.get("id"))
            try:
                self.bot.add_view(
                    LegacyPollView(poll["id"], options, poll["max_votes"]),
                    message_id=message_id,
                )
            except Exception:
                log.exception("couldn't restore old menu %s", poll.get("id"))

    @commands.Cog.listener()
    async def on_ready(self):
        await self._migrate_messages()

    async def _migrate_messages(self):
        if self._migrated:
            return
        self._migrated = True
        for poll in list(self.polls.values()):
            if not poll.get("message_id"):
                continue
            if poll.get("closed"):
                await self._edit_poll_message(poll, remove_view=True)
            else:
                await self._edit_poll_message(poll, set_view=True)

    def number_emote(self, index: int) -> str:
        if 0 <= index < len(self.number_emotes) and self.number_emotes[index]:
            return self.number_emotes[index]
        if 0 <= index < 26:
            return chr(65 + index)
        return str(index + 1)

    def progress_bar(self, count: int, max_count: int) -> str:
        length = self.bar_length
        if length <= 0:
            return ""
        if max_count <= 0:
            return self.bar_empty * length
        filled = round(count / max_count * length)
        filled = max(0, min(length, filled))
        return self.bar_fill * filled + self.bar_empty * (length - filled)

    def _counts(self, poll: dict) -> list:
        return [
            sum(1 for vote in poll["votes"].values() if i in vote.get("choices", []))
            for i in range(len(poll["options"]))
        ]

    def results_embed(self, poll: dict) -> discord.Embed:
        options = poll["options"]
        counts = self._counts(poll)
        voters = len(poll["votes"])
        max_count = max(counts) if counts else 0
        title = "Final Result:" if poll["closed"] else "Results:"

        blocks = []
        for i, name in enumerate(options):
            count = counts[i]
            pct = (count / voters * 100) if voters else 0
            blocks.append(
                f"{self.number_emote(i)} • {self.progress_bar(count, max_count)}\n"
                f"**{name}** — {pct:.1f}% ({count})"
            )

        embed = discord.Embed(title=title, description=self._fit_description(poll["question"], blocks), color=COLOR)
        votes_value = self._votes_field(poll)
        if votes_value:
            embed.add_field(name="Votes:", value=votes_value, inline=False)
        embed.set_footer(text=f"{voters} voters • {sum(counts)} votes • {poll['id']}")
        return embed

    def _fit_description(self, question: str, blocks: list) -> str:
        question = (question or "Poll").strip()

        def join(parts: list) -> str:
            body = "\n\n".join(parts)
            return f"{question}\n\n{body}" if body else f"{question}\n\nNo votes yet"

        text = join(blocks)
        if len(text) <= 4000:
            return text

        short = [block.split("\n")[-1][:300] for block in blocks]
        text = join(short)
        if len(text) <= 4000:
            return text

        while short and len(join(short)) > 4000:
            short.pop()
        text = join(short)
        if len(text) > 3990:
            return text[:3997] + "…"
        if short and len(short) < len(blocks) and len(text) + 2 <= 4000:
            return text + "\n…"
        return text

    def _votes_field(self, poll: dict) -> str:
        rows = []
        for uid, vote in poll["votes"].items():
            picked = [
                self.number_emote(i)
                for i in vote.get("choices", [])
                if 0 <= i < len(poll["options"])
            ]
            if not picked:
                continue
            name = vote.get("name") or f"<@{uid}>"
            rows.append(f"{name}: {' '.join(picked)}")
        if not rows:
            return ""
        kept = []
        for row in rows:
            trial = "\n".join(kept + [row[:200]])
            if len(trial) > 1000:
                break
            kept.append(row[:200])
        text = "\n".join(kept)
        if len(kept) < len(rows) and len(text) + 2 <= 1024:
            text += "\n…"
        return text[:1024]

    def question_embed(self, poll: dict) -> discord.Embed:
        embed = discord.Embed(
            title="Question:",
            description=(poll["question"] or "Poll")[:1800],
            color=COLOR,
        )
        lines = [f"{self.number_emote(i)} • {opt}" for i, opt in enumerate(poll["options"])]
        for idx, chunk in enumerate(_chunks(lines)[:5]):
            name = "Choices:" if idx == 0 else f"Choices ({idx + 1}):"
            embed.add_field(name=name, value=chunk[:1024], inline=False)
        voters = len(poll["votes"])
        voter_line = f"\nVoters: **{voters}**" if voters else ""
        embed.add_field(
            name="Settings:",
            value=(
                f"Max votes: **{poll['max_votes']}**\n"
                f"Blind: **{'Yes' if poll['blind'] else 'No'}**\n"
                f"ID: `{poll['id']}`{voter_line}\n"
                "Hit Vote to choose. Hit it again to change it."
            )[:1024],
            inline=False,
        )
        embed.set_footer(text=str(poll["id"])[:2048])
        return embed

    def public_embed(self, poll: dict) -> discord.Embed:
        if poll["closed"] or not poll["blind"]:
            return self.results_embed(poll)
        return self.question_embed(poll)

    async def _resolve_options(self, interaction: discord.Interaction, raw_opts: list) -> list:
        resolved = []
        for opt in raw_opts:
            user_id = _snowflake(opt)
            if user_id is None:
                resolved.append(opt)
                continue
            user = None
            if interaction.guild is not None:
                user = interaction.guild.get_member(user_id)
            if user is None:
                try:
                    user = await interaction.client.fetch_user(user_id)
                except Exception:
                    user = None
            resolved.append((user.display_name or user.name) if user else opt)
        return resolved

    def _find(self, poll_id: str) -> Optional[dict]:
        cleaned = poll_id.strip().strip("`").lower()
        return self.polls.get(cleaned)

    async def _edit_poll_message(self, poll: dict, *, remove_view: bool = False, set_view: bool = False) -> bool:
        channel_id = poll.get("channel_id")
        message_id = poll.get("message_id")
        if not channel_id or not message_id:
            return False
        channel = self.bot.get_channel(int(channel_id))
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(channel_id))
            except Exception:
                log.exception("poll channel missing %s", channel_id)
                return False
        try:
            message = await channel.fetch_message(int(message_id))
        except Exception:
            log.exception("poll message missing %s", message_id)
            return False
        kwargs = {"embed": self.public_embed(poll)}
        if remove_view or poll["closed"]:
            kwargs["view"] = None
        elif set_view:
            kwargs["view"] = PollView(poll["id"])
        try:
            await message.edit(**kwargs)
        except Exception:
            log.exception("couldn't edit poll %s", poll["id"])
            return False
        return True

    def _remember_message(self, interaction: discord.Interaction, poll: dict):
        message = interaction.message
        if message is None or message.flags.ephemeral:
            return
        current = poll.get("message_id")
        if current and int(current) != message.id:
            return
        poll["message_id"] = message.id
        channel = interaction.channel or message.channel
        if channel is not None:
            poll["channel_id"] = channel.id

    async def open_ballot(self, interaction: discord.Interaction, poll_id: str):
        poll = self.polls.get(poll_id)
        if not poll:
            return await interaction.response.send_message(
                "That poll isn't loaded.",
                ephemeral=True,
            )
        if poll["closed"]:
            return await interaction.response.send_message("Poll is closed.", ephemeral=True)

        saved = poll["votes"].get(str(interaction.user.id), {})
        option_count = len(poll["options"])
        allowed = _clamp_votes(poll["max_votes"], option_count)
        chosen = [i for i in saved.get("choices", []) if 0 <= i < option_count][:allowed]
        if chosen:
            picked = ", ".join(poll["options"][i] for i in chosen)
            content = f"Your vote is **{picked}**. Change it below. Same vote on every device."
        elif int(poll["max_votes"]) > option_count:
            content = f"Pick up to {allowed}. This poll only has {option_count} choices."
        else:
            content = f"Pick up to {allowed}."
        await interaction.response.send_message(
            content,
            view=BallotView(poll["id"], poll["options"], poll["max_votes"], chosen),
            ephemeral=True,
        )

    async def clear_vote(self, interaction: discord.Interaction, poll_id: str):
        poll = self.polls.get(poll_id)
        if not poll:
            return await interaction.response.send_message("That poll isn't loaded.", ephemeral=True)
        if poll["closed"]:
            return await interaction.response.send_message("Poll is closed.", ephemeral=True)
        poll["votes"].pop(str(interaction.user.id), None)
        self.save_polls()
        await self._edit_poll_message(poll)
        await interaction.response.edit_message(content="Vote cleared.", view=None)

    async def cast_vote(self, interaction: discord.Interaction, poll_id: str, values: list, *, legacy: bool = False):
        poll = self.polls.get(poll_id)
        if not poll:
            return await interaction.response.send_message(
                "That poll isn't loaded. The save file was missing, so this menu has nothing to write to.",
                ephemeral=True,
            )
        if poll["closed"]:
            return await interaction.response.send_message("Poll is closed.", ephemeral=True)

        n = len(poll["options"])
        choices = []
        for value in values:
            if 0 <= value < n and value not in choices:
                choices.append(value)
        if not choices:
            return await interaction.response.send_message("Those options aren't on this poll.", ephemeral=True)

        allowed = _clamp_votes(poll["max_votes"], n)
        choices = choices[:allowed]
        had_vote = str(interaction.user.id) in poll["votes"]
        poll["votes"][str(interaction.user.id)] = {
            "choices": choices,
            "name": interaction.user.display_name or interaction.user.name,
        }
        if legacy:
            self._remember_message(interaction, poll)
        self.save_polls()

        if poll["blind"]:
            note = "Vote updated." if had_vote else "Vote saved. Results stay hidden until it closes."
        else:
            note = "Vote updated." if had_vote else "Vote saved."

        if legacy:
            try:
                await interaction.response.edit_message(
                    embed=self.public_embed(poll),
                    view=PollView(poll["id"]),
                )
            except Exception:
                log.exception("couldn't refresh poll %s", poll_id)
                if not interaction.response.is_done():
                    await interaction.response.send_message("Vote saved, but I couldn't update the message.", ephemeral=True)
                return
            try:
                await interaction.followup.send(note + " Use the Vote button to change it.", ephemeral=True)
            except Exception:
                log.exception("vote followup failed")
            return

        await self._edit_poll_message(poll)
        if interaction.response.is_done():
            return
        await interaction.response.edit_message(content=note, view=None)

    @app_commands.command(name="pollsetnumbers", description="Set custom number emotes (space-separated)")
    @app_commands.describe(emotes="Emotes separated by spaces, in order (A B C …)")
    async def set_numbers(self, interaction: discord.Interaction, emotes: str):
        self.number_emotes = emotes.split()
        self.save_config()
        await interaction.response.send_message(
            f"Set {len(self.number_emotes)} number emotes:\n" + " ".join(self.number_emotes),
            ephemeral=True,
        )

    @app_commands.command(name="pollsetbar", description="Set the progress bar emotes")
    @app_commands.describe(
        empty="Emote used for empty segments",
        fill="Emote used for filled segments",
        length="How many segments wide (1–20)",
    )
    async def set_bar(
        self,
        interaction: discord.Interaction,
        empty: str,
        fill: str,
        length: app_commands.Range[int, 1, 20] = 10,
    ):
        self.bar_empty = empty
        self.bar_fill = fill
        self.bar_length = length
        self.save_config()
        preview = self.progress_bar(6, 10)
        await interaction.response.send_message(
            f"Bar updated.\nEmpty: {empty}\nFill: {fill}\nLength: {length}\nPreview: {preview}",
            ephemeral=True,
        )

    @app_commands.command(name="pollshowconfig", description="Show current emote config")
    async def show_config(self, interaction: discord.Interaction):
        nums = " ".join(self.number_emotes) if self.number_emotes else "(none — using letters)"
        await interaction.response.send_message(
            f"**Numbers:** {nums}\n"
            f"**Bar empty:** {self.bar_empty}\n"
            f"**Bar fill:** {self.bar_fill}\n"
            f"**Bar length:** {self.bar_length}",
            ephemeral=True,
        )

    @app_commands.command(name="poll", description="Create a poll")
    @app_commands.describe(
        question="Poll question",
        options="Options separated by |",
        max_votes="How many choices one person can pick",
        blind="Hide results until closed",
    )
    async def create(
        self,
        interaction: discord.Interaction,
        question: str,
        options: str,
        max_votes: app_commands.Range[int, 1, 25] = 1,
        blind: bool = False,
    ):
        raw_opts = [o.strip() for o in options.split("|") if o.strip()]
        if not 2 <= len(raw_opts) <= 25:
            return await interaction.response.send_message("Need 2–25 options.", ephemeral=True)

        if any(_snowflake(opt) for opt in raw_opts):
            await interaction.response.defer()

        resolved = await self._resolve_options(interaction, raw_opts)
        asked = max_votes
        max_votes = min(max_votes, len(resolved))
        pid = uuid.uuid4().hex[:8]
        self.polls[pid] = {
            "id": pid,
            "question": question,
            "options": resolved,
            "votes": {},
            "max_votes": max_votes,
            "blind": blind,
            "closed": False,
            "guild_id": interaction.guild_id,
        }
        self.save_polls()

        embed = self.question_embed(self.polls[pid])
        view = PollView(pid)
        if interaction.response.is_done():
            msg = await interaction.followup.send(embed=embed, view=view, wait=True)
        else:
            await interaction.response.send_message(embed=embed, view=view)
            msg = await interaction.original_response()

        try:
            self.polls[pid]["channel_id"] = msg.channel.id
            self.polls[pid]["message_id"] = msg.id
            self.save_polls()
        except Exception:
            log.exception("poll %s posted but message id was not saved", pid)

        if asked > max_votes:
            await interaction.followup.send(
                f"Max votes is {max_votes}. There are only {max_votes} choices, so it can't be {asked}.",
                ephemeral=True,
            )

    @app_commands.command(name="pollclose", description="Close a poll")
    async def close(self, interaction: discord.Interaction, poll_id: str):
        poll = self._find(poll_id)
        if not poll:
            return await interaction.response.send_message("Not found.", ephemeral=True)
        if poll["closed"]:
            return await interaction.response.send_message("Already closed.", ephemeral=True)

        poll["closed"] = True
        self.save_polls()
        edited = await self._edit_poll_message(poll, remove_view=True)
        if edited:
            return await interaction.response.send_message("Poll closed.", ephemeral=True)
        await interaction.response.send_message(embed=self.results_embed(poll))

    @app_commands.command(name="pollresults", description="Show poll results")
    async def results(self, interaction: discord.Interaction, poll_id: str):
        poll = self._find(poll_id)
        if not poll:
            return await interaction.response.send_message("Not found.", ephemeral=True)
        if poll["blind"] and not poll["closed"]:
            return await interaction.response.send_message("Blind poll — results locked until close.", ephemeral=True)
        await interaction.response.send_message(embed=self.results_embed(poll))


async def setup(bot: commands.Bot):
    await bot.add_cog(Polls(bot))