import os
import discord
import asyncpg

from discord.ext import commands
from discord import app_commands


TOKEN = os.getenv("DISCORD_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")


if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN is missing.")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing.")


# ============================================================
# INTENTS
# ============================================================

intents = discord.Intents.default()

intents.guilds = True
intents.members = True
intents.messages = True
intents.message_content = True


# ============================================================
# BOT
# ============================================================

class ModmailBot(commands.Bot):

    def __init__(self):

        super().__init__(
            command_prefix="!",
            intents=intents
        )

        self.db = None

    async def setup_hook(self):

        self.db = await asyncpg.create_pool(
            DATABASE_URL,
            min_size=1,
            max_size=5
        )

        await self.create_tables()

        await self.tree.sync()

        print("Slash commands synced.")

    async def create_tables(self):

        async with self.db.acquire() as conn:

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS guild_settings (
                    guild_id BIGINT PRIMARY KEY,
                    category_id BIGINT NOT NULL,
                    staff_role_id BIGINT
                )
            """)

            await conn.execute("""
                CREATE TABLE IF NOT EXISTS tickets (
                    channel_id BIGINT PRIMARY KEY,
                    guild_id BIGINT NOT NULL,
                    user_id BIGINT NOT NULL,
                    claimed_by BIGINT
                )
            """)


bot = ModmailBot()


# ============================================================
# DATABASE FUNCTIONS
# ============================================================

async def get_settings(guild_id):

    async with bot.db.acquire() as conn:

        return await conn.fetchrow(
            """
            SELECT *
            FROM guild_settings
            WHERE guild_id = $1
            """,
            guild_id
        )


async def get_ticket(channel_id):

    async with bot.db.acquire() as conn:

        return await conn.fetchrow(
            """
            SELECT *
            FROM tickets
            WHERE channel_id = $1
            """,
            channel_id
        )


async def get_user_ticket(guild_id, user_id):

    async with bot.db.acquire() as conn:

        return await conn.fetchrow(
            """
            SELECT *
            FROM tickets
            WHERE guild_id = $1
            AND user_id = $2
            """,
            guild_id,
            user_id
        )


async def save_ticket(
    channel_id,
    guild_id,
    user_id
):

    async with bot.db.acquire() as conn:

        await conn.execute(
            """
            INSERT INTO tickets
            (channel_id, guild_id, user_id, claimed_by)
            VALUES ($1, $2, $3, NULL)
            """,
            channel_id,
            guild_id,
            user_id
        )


async def remove_ticket(channel_id):

    async with bot.db.acquire() as conn:

        await conn.execute(
            """
            DELETE FROM tickets
            WHERE channel_id = $1
            """,
            channel_id
        )


# ============================================================
# CREATE TICKET
# ============================================================

async def create_ticket(
    user,
    guild,
    category,
    staff_role
):

    existing = await get_user_ticket(
        guild.id,
        user.id
    )

    if existing:

        channel = guild.get_channel(
            existing["channel_id"]
        )

        if channel:

            return channel

        await remove_ticket(
            existing["channel_id"]
        )


    # --------------------------------------------------------
    # PERMISSIONS
    # --------------------------------------------------------

    overwrites = {

        guild.default_role:
            discord.PermissionOverwrite(
                view_channel=False
            ),

        user:
            discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True
            ),

        guild.me:
            discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                manage_channels=True,
                manage_messages=True,
                attach_files=True,
                embed_links=True
            )
    }


    # Staff role
    if staff_role:

        overwrites[staff_role] = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True
        )


    safe_name = "".join(
        c for c in user.name.lower()
        if c.isalnum() or c == "-"
    )

    if not safe_name:

        safe_name = "user"


    channel = await guild.create_text_channel(

        name=f"ticket-{safe_name}",

        category=category,

        overwrites=overwrites,

        topic=(
            f"Modmail ticket | "
            f"User: {user} | "
            f"ID: {user.id}"
        )
    )


    await save_ticket(
        channel.id,
        guild.id,
        user.id
    )


    embed = discord.Embed(

        title="📩 New Modmail Ticket",

        description=(
            f"**User:** {user.mention}\n"
            f"**Username:** `{user}`\n"
            f"**User ID:** `{user.id}`\n\n"

            f"`!reply <message>` — Reply to user\n"
            f"`!claim` — Claim ticket\n"
            f"`!unclaim` — Unclaim ticket\n"
            f"`!close` — Close ticket"
        ),

        color=discord.Color.blurple()
    )


    await channel.send(
        embed=embed
    )


    await channel.send(
        f"📨 **New ticket from {user.mention}**\n"
        f"Waiting for their message..."
    )


    return channel


# ============================================================
# SERVER SELECT MENU
# ============================================================

class ServerSelect(discord.ui.Select):

    def __init__(
        self,
        servers,
        user
    ):

        self.user = user

        options = []

        for guild in servers[:25]:

            options.append(
                discord.SelectOption(
                    label=guild.name[:100],
                    value=str(guild.id),
                    description="Open a Modmail ticket here"
                )
            )


        super().__init__(
            placeholder="Select a server...",
            options=options,
            min_values=1,
            max_values=1
        )


    async def callback(
        self,
        interaction
    ):

        if interaction.user.id != self.user.id:

            await interaction.response.send_message(
                "❌ This menu isn't for you.",
                ephemeral=True
            )

            return


        guild_id = int(
            self.values[0]
        )

        guild = bot.get_guild(
            guild_id
        )

        if not guild:

            await interaction.response.send_message(
                "❌ I can't access that server.",
                ephemeral=True
            )

            return


        settings = await get_settings(
            guild.id
        )

        if not settings:

            await interaction.response.send_message(
                "❌ Modmail isn't configured in that server.",
                ephemeral=True
            )

            return


        category = guild.get_channel(
            settings["category_id"]
        )


        if not isinstance(
            category,
            discord.CategoryChannel
        ):

            await interaction.response.send_message(
                "❌ The configured ticket category no longer exists.",
                ephemeral=True
            )

            return


        staff_role = None

        if settings["staff_role_id"]:

            staff_role = guild.get_role(
                settings["staff_role_id"]
            )


        existing = await get_user_ticket(
            guild.id,
            interaction.user.id
        )


        if existing:

            channel = guild.get_channel(
                existing["channel_id"]
            )

            if channel:

                await interaction.response.send_message(
                    f"⚠️ You already have an open ticket in "
                    f"**{guild.name}**.",
                    ephemeral=True
                )

                return


            await remove_ticket(
                existing["channel_id"]
            )


        channel = await create_ticket(
            interaction.user,
            guild,
            category,
            staff_role
        )


        await interaction.response.send_message(
            f"✅ Your ticket has been opened in "
            f"**{guild.name}**!",
            ephemeral=True
        )


        try:

            await interaction.user.send(
                f"✅ Your Modmail ticket in "
                f"**{guild.name}** has been opened.\n\n"
                f"Send your message here and staff will receive it."
            )

        except discord.Forbidden:

            pass


class ServerSelectView(discord.ui.View):

    def __init__(
        self,
        servers,
        user
    ):

        super().__init__(
            timeout=120
        )

        self.add_item(
            ServerSelect(
                servers,
                user
            )
        )


# ============================================================
# /SETUP
# ============================================================

@bot.tree.command(
    name="setup",
    description="Set up Modmail for this server."
)
@app_commands.describe(
    category="Category where tickets will be created.",
    staff_role="Role that can access tickets."
)
@app_commands.checks.has_permissions(
    manage_guild=True
)
async def setup(

    interaction: discord.Interaction,

    category: discord.CategoryChannel,

    staff_role: discord.Role

):

    await interaction.response.defer(
        ephemeral=True
    )


    async with bot.db.acquire() as conn:

        await conn.execute(
            """
            INSERT INTO guild_settings
            (
                guild_id,
                category_id,
                staff_role_id
            )

            VALUES ($1, $2, $3)

            ON CONFLICT (guild_id)

            DO UPDATE SET
                category_id = EXCLUDED.category_id,
                staff_role_id = EXCLUDED.staff_role_id
            """,

            interaction.guild.id,

            category.id,

            staff_role.id
        )


    await interaction.followup.send(

        f"✅ **Modmail setup complete!**\n\n"

        f"📁 Ticket category: {category.mention}\n"
        f"👮 Staff role: {staff_role.mention}\n\n"

        f"Users can now DM me to open a ticket.",

        ephemeral=True
    )


# ============================================================
# DM HANDLING
# ============================================================

@bot.event
async def on_message(message):

    if message.author.bot:
        return


    # ========================================================
    # DMs
    # ========================================================

    if isinstance(
        message.channel,
        discord.DMChannel
    ):

        user = message.author


        # ----------------------------------------------------
        # Check if user already has a ticket
        # ----------------------------------------------------

        for guild in bot.guilds:

            member = guild.get_member(
                user.id
            )

            if not member:
                continue


            ticket = await get_user_ticket(
                guild.id,
                user.id
            )


            if not ticket:
                continue


            channel = guild.get_channel(
                ticket["channel_id"]
            )


            if not channel:

                await remove_ticket(
                    ticket["channel_id"]
                )

                continue


            # ------------------------------------------------
            # Forward message
            # ------------------------------------------------

            embed = discord.Embed(

                title="📨 User Message",

                description=(
                    message.content
                    if message.content
                    else "*No text message*"
                ),

                color=discord.Color.blue()
            )


            embed.set_author(
                name=str(user),
                icon_url=user.display_avatar.url
            )


            if message.attachments:

                attachment_text = []

                for attachment in message.attachments:

                    attachment_text.append(
                        f"[{attachment.filename}]"
                        f"({attachment.url})"
                    )


                embed.add_field(

                    name="📎 Attachments",

                    value="\n".join(
                        attachment_text
                    ),

                    inline=False
                )


            await channel.send(
                embed=embed
            )


            return


        # ----------------------------------------------------
        # Find servers the user shares with bot
        # ----------------------------------------------------

        available_servers = []


        for guild in bot.guilds:

            settings = await get_settings(
                guild.id
            )

            if not settings:
                continue


            member = guild.get_member(
                user.id
            )

            if member:

                available_servers.append(
                    guild
                )


        if not available_servers:

            await user.send(
                "❌ I couldn't find a server you share "
                "with me that has Modmail configured."
            )

            return


        # ----------------------------------------------------
        # One server
        # ----------------------------------------------------

        if len(available_servers) == 1:

            guild = available_servers[0]

            settings = await get_settings(
                guild.id
            )


            category = guild.get_channel(
                settings["category_id"]
            )


            if not isinstance(
                category,
                discord.CategoryChannel
            ):

                await user.send(
                    "❌ That server's ticket category "
                    "is invalid."
                )

                return


            staff_role = None

            if settings["staff_role_id"]:

                staff_role = guild.get_role(
                    settings["staff_role_id"]
                )


            channel = await create_ticket(

                user,

                guild,

                category,

                staff_role
            )


            try:

                await channel.send(
                    f"📨 **New message from {user}:**\n\n"
                    f"{message.content or '*No text message*'}"
                )

            except:

                pass


            await user.send(
                f"✅ Your ticket has been opened in "
                f"**{guild.name}**."
            )

            return


        # ----------------------------------------------------
        # Multiple servers
        # ----------------------------------------------------

        embed = discord.Embed(

            title="📩 Modmail",

            description=(
                "You share multiple servers with me.\n\n"
                "Select the server you want to contact:"
            ),

            color=discord.Color.blurple()
        )


        await user.send(

            embed=embed,

            view=ServerSelectView(
                available_servers,
                user
            )
        )


        return


    # ========================================================
    # Server messages / commands
    # ========================================================

    await bot.process_commands(
        message
    )


# ============================================================
# !REPLY
# ============================================================

@bot.command(
    name="reply"
)
@commands.guild_only()
async def reply(
    ctx,
    *,
    text=None
):

    if not text:

        await ctx.send(
            "❌ Usage: `!reply <message>`"
        )

        return


    ticket = await get_ticket(
        ctx.channel.id
    )


    if not ticket:

        await ctx.send(
            "❌ This isn't a Modmail ticket."
        )

        return


    user = bot.get_user(
        ticket["user_id"]
    )


    if not user:

        try:

            user = await bot.fetch_user(
                ticket["user_id"]
            )

        except:

            await ctx.send(
                "❌ I couldn't find the user."
            )

            return


    try:

        embed = discord.Embed(

            title="📩 Staff Reply",

            description=text,

            color=discord.Color.green()
        )


        embed.set_author(
            name=ctx.author.display_name,
            icon_url=ctx.author.display_avatar.url
        )


        await user.send(
            embed=embed
        )


        await ctx.send(
            f"✅ Reply sent to **{user}**."
        )


    except discord.Forbidden:

        await ctx.send(
            "❌ I couldn't DM the user."
        )


# ============================================================
# !CLAIM
# ============================================================

@bot.command(
    name="claim"
)
@commands.guild_only()
async def claim(ctx):

    ticket = await get_ticket(
        ctx.channel.id
    )


    if not ticket:

        await ctx.send(
            "❌ This isn't a Modmail ticket."
        )

        return


    if ticket["claimed_by"]:

        await ctx.send(
            f"⚠️ This ticket is already claimed "
            f"by <@{ticket['claimed_by']}>."
        )

        return


    async with bot.db.acquire() as conn:

        await conn.execute(

            """
            UPDATE tickets

            SET claimed_by = $2

            WHERE channel_id = $1
            """,

            ctx.channel.id,

            ctx.author.id
        )


    await ctx.send(
        f"🔒 **{ctx.author.mention} claimed this ticket.**"
    )


    try:

        user = bot.get_user(
            ticket["user_id"]
        )

        if user:

            await user.send(
                f"🔒 Your ticket in **{ctx.guild.name}** "
                f"has been claimed by staff."
            )

    except discord.Forbidden:

        pass


# ============================================================
# !UNCLAIM
# ============================================================

@bot.command(
    name="unclaim"
)
@commands.guild_only()
async def unclaim(ctx):

    ticket = await get_ticket(
        ctx.channel.id
    )


    if not ticket:

        await ctx.send(
            "❌ This isn't a Modmail ticket."
        )

        return


    if not ticket["claimed_by"]:

        await ctx.send(
            "⚠️ This ticket isn't claimed."
        )

        return


    async with bot.db.acquire() as conn:

        await conn.execute(

            """
            UPDATE tickets

            SET claimed_by = NULL

            WHERE channel_id = $1
            """,

            ctx.channel.id
        )


    await ctx.send(
        f"🔓 **{ctx.author.mention} unclaimed this ticket.**"
    )


    try:

        user = bot.get_user(
            ticket["user_id"]
        )

        if user:

            await user.send(
                f"🔓 Your ticket in **{ctx.guild.name}** "
                f"is no longer claimed."
            )

    except discord.Forbidden:

        pass


# ============================================================
# !CLOSE
# ============================================================

@bot.command(
    name="close"
)
@commands.guild_only()
async def close_ticket(ctx):

    ticket = await get_ticket(
        ctx.channel.id
    )


    if not ticket:

        await ctx.send(
            "❌ This isn't a Modmail ticket."
        )

        return


    user = bot.get_user(
        ticket["user_id"]
    )


    # Tell user ticket is closed
    if user:

        try:

            await user.send(

                f"🔒 Your Modmail ticket in "
                f"**{ctx.guild.name}** has been closed.\n\n"

                f"If you need help again, simply DM me "
                f"to open a new ticket."
            )

        except discord.Forbidden:

            pass


    await remove_ticket(
        ctx.channel.id
    )


    await ctx.channel.delete(
        reason=f"Ticket closed by {ctx.author}"
    )


# ============================================================
# READY
# ============================================================

@bot.event
async def on_ready():

    print(
        f"✅ Logged in as {bot.user}"
    )

    print(
        f"🌐 Connected to {len(bot.guilds)} servers"
    )


# ============================================================
# RUN
# ============================================================

bot.run(TOKEN)
