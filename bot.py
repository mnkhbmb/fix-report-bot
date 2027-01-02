"""
bot.py — Засварын бүртгэлийн Discord Bot v3

Команд:
  /shipment  — Салбараас засварт явуулах багц бүртгэх  → SHP-XXXX
  /received  — Засварын газар хүлээж авсан тэмдэглэх
  /fix       — Тухайн REP засварлаж дуусгах           → Fixed tab руу шилжинэ
  /status    — SHP эсвэл REP статус шалгах
"""

import io

import discord
from discord import app_commands, ui
import os
import re
import time
from dotenv import load_dotenv
from sheets import SheetsClient, db, AGU_CATS, parse_hours, round_hours
import vision
import asyncio
import calendar
from datetime import datetime, timedelta, timezone, time as dtime
from discord.ext import tasks
import vtms
import v3

# Локал дээр .env-ийг автоматаар олж уншина; Railway дээр жинхэнэ env var ашиглана.
load_dotenv()

DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
CHANNEL_NAME  = os.environ.get("REPAIR_CHANNEL_NAME", "repairs")

# Засварын командууд (/shipment /received /fix /return) ажиллах салбарын сувгууд.
# .env-д REPAIR_CHANNELS-ээр өөрчилнө. Хоосон бол ямар ч сувагт ажиллана.
_DEFAULT_REPAIR_CHANNELS = (
    "түмэн,2-спортын-төв-ордон,3-peace,4-муис,4-ps,5-paradise,8-19,9-суис,10-цирк"
)
REPAIR_CHANNELS = {
    c.strip().lower()
    for c in os.environ.get("REPAIR_CHANNELS", _DEFAULT_REPAIR_CHANNELS).split(",")
    if c.strip()
}


async def _branch_ac(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=b, value=b) for b in sorted(REPAIR_CHANNELS) if current.lower() in b][:25]

# Зөвхөн эдгээр салбарын сувгуудад л "/haalt ашигла" гэж сануулна (allow-list).
# .env-д HAALT_CHANNELS-ээр өөрчилж болно (таслалаар). Хоосон бол доорх default.
_DEFAULT_HAALT_CHANNELS = "түмэн,4-муис,3-peace,4-ps,5-paradise,9-суис,10-цирк"
HAALT_CHANNELS = {
    c.strip().lower()
    for c in os.environ.get("HAALT_CHANNELS", _DEFAULT_HAALT_CHANNELS).split(",")
    if c.strip()
}
REMIND_COOLDOWN = 60  # секунд — нэг channel-д хэт олон сануулахаас сэргийлнэ
_last_remind: dict[int, float] = {}


def _int_env(name: str):
    v = os.environ.get(name, "").strip()
    return int(v) if v.isdigit() else None


# Нэг серверийн дотор 2 category (суваг бүлэг) — ижил нэртэй суваг давхцахаас сэргийлнэ.
# Category ID тохируулсан бол түүгээр, үгүй бол сувгийн нэрээр шийднэ.
HAALT_CATEGORY_ID  = _int_env("HAALT_CATEGORY_ID")   # Тооцооны бүлэг
REPAIR_CATEGORY_ID = _int_env("REPAIR_CATEGORY_ID")  # Засварын бүлэг


def _is_haalt_here(channel) -> bool:
    """Энэ суваг тооцооны бүлэгт (category) хамаарах уу."""
    if HAALT_CATEGORY_ID is not None:
        return getattr(channel, "category_id", None) == HAALT_CATEGORY_ID
    chan = (getattr(channel, "name", "") or "").lower()
    return chan in HAALT_CHANNELS


def _is_repair_here(channel) -> bool:
    """Энэ суваг засварын бүлэгт (category) хамаарах уу."""
    if REPAIR_CATEGORY_ID is not None:
        return getattr(channel, "category_id", None) == REPAIR_CATEGORY_ID
    chan = (getattr(channel, "name", "") or "").lower()
    return chan in REPAIR_CHANNELS

intents = discord.Intents.default()
intents.message_content = True


class RepairBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.sheets = SheetsClient()

    async def setup_hook(self):
        from web import start_web
        await start_web(self.sheets, bot=self)
        daily_report.start()
        tootsoo_auto.start()
        irts_remind.start()
        claude_log.start()
        if v3.enabled() and TULGALT_CHANNEL_ID:
            v3_shift_watch.start()


client = RepairBot()


def check_channel(interaction: discord.Interaction) -> bool:
    """Засварын командыг зөвхөн засварын бүлгийн салбарын сувгуудад зөвшөөрнө."""
    # Юу ч тохируулаагүй бол бүх сувагт зөвшөөрнө
    if REPAIR_CATEGORY_ID is None and not REPAIR_CHANNELS:
        return True
    return _is_repair_here(interaction.channel)


def _parse_items(raw: str) -> list[dict]:
    """'1 mouse, 2 keyboard, 10 чихэвч' → [{"qty":1,"item":"mouse"}, ...]"""
    results = []
    for part in raw.split(","):
        m = re.match(r"^\s*(\d+)\s+(.+?)\s*$", part.strip())
        if m:
            results.append({"qty": int(m.group(1)), "item": m.group(2)})
    return results


# ═══════════════════════════════════════════════════════════════════════════════
#  /shipment  — Салбараас багц явуулах
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="shipment", description="Засварт явуулах зүйлсийн багц бүртгэх")
@app_commands.describe(
    items="Жагсаалт: 1 mouse, 2 keyboard, 10 чихэвч",
    notes="Нэмэлт тайлбар (заавал биш)"
)
async def shipment_cmd(interaction: discord.Interaction, items: str, notes: str = ""):
    if not check_channel(interaction):
        return await interaction.response.send_message(
            "❌ Энэ командыг **салбарын суваг** дотор ашиглана уу.", ephemeral=True)

    await interaction.response.defer()

    # Салбарыг сувгийн нэрнээс автоматаар авна
    branch = interaction.channel.name
    parsed = _parse_items(items)
    if not parsed:
        return await interaction.followup.send(
            "❌ Формат буруу. Жишээ: `1 mouse, 2 keyboard, 10 чихэвч`", ephemeral=True)

    shp_id, rep_rows = await db(client.sheets.create_shipment,
        branch=branch, items=parsed,
        reported_by=str(interaction.user), notes=notes
    )

    embed = discord.Embed(title="📦 Засварын багц бүртгэгдлээ", color=0x2ECC71)
    embed.add_field(name="🆔 Илгээлтийн ID", value=f"`{shp_id}`", inline=True)
    embed.add_field(name="🏢 Салбар", value=branch, inline=True)
    embed.add_field(name="👤 Бүртгэсэн", value=str(interaction.user), inline=True)
    if notes:
        embed.add_field(name="📝 Тайлбар", value=notes, inline=False)

    rep_lines = "\n".join(f"`{r['rep_id']}` — {r['qty']}ш {r['item']}" for r in rep_rows)
    embed.add_field(name=f"🔧 Засварын зүйлс ({len(rep_rows)} төрөл)", value=rep_lines, inline=False)
    embed.set_footer(text=f"Засварын газарт мэдэгдэнэ үү → /received {shp_id}")
    await interaction.followup.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
#  /received  — Засварын газар хүлээж авсан
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="received", description="Засварт ирсэн багцыг хүлээж авсан тэмдэглэх")
@app_commands.describe(shp_id="Илгээлтийн ID (жш: SHP-0001)")
async def received_cmd(interaction: discord.Interaction, shp_id: str):
    if not check_channel(interaction):
        return await interaction.response.send_message(
            "❌ Энэ командыг **салбарын суваг** дотор ашиглана уу.", ephemeral=True)

    await interaction.response.defer()

    result = await db(client.sheets.mark_received, shp_id.upper(), received_by=str(interaction.user))
    if result is None:
        return await interaction.followup.send(f"❌ **{shp_id}** ID олдсонгүй.", ephemeral=True)

    embed = discord.Embed(title="📥 Багц хүлээж авлаа", color=0x3498DB)
    embed.add_field(name="🆔 Илгээлт", value=f"`{shp_id.upper()}`", inline=True)
    embed.add_field(name="🏢 Салбар", value=result["branch"], inline=True)
    embed.add_field(name="👤 Хүлээж авсан", value=str(interaction.user), inline=True)

    rep_lines = "\n".join(
        f"`{r['rep_id']}` — {r['qty']}ш {r['item']}" for r in result["reps"])
    embed.add_field(name=f"🔧 Засварт хүлээн авсан ({len(result['reps'])} төрөл)",
                    value=rep_lines, inline=False)
    embed.set_footer(text="Тус бүрийг засварлаад /fix [REP-ID] бичнэ үү")
    await interaction.followup.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
#  /fix  — REP засварлаж дуусгах → Fixed tab руу шилжинэ
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="fix", description="Тухайн засварыг дуусгах (Fixed tab руу шилжинэ)")
@app_commands.describe(
    rep_id="Засварын ID (жш: REP-0003)",
    notes="Засварын тайлбар (заавал биш)"
)
async def fix_cmd(interaction: discord.Interaction, rep_id: str, notes: str = ""):
    if not check_channel(interaction):
        return await interaction.response.send_message(
            "❌ Энэ командыг **салбарын суваг** дотор ашиглана уу.", ephemeral=True)

    await interaction.response.defer()

    result = await db(client.sheets.mark_fixed,
        rep_id=rep_id.upper(), fixed_by=str(interaction.user), notes=notes)

    if result is None:
        return await interaction.followup.send(
            f"❌ **{rep_id}** ID олдсонгүй эсвэл аль хэдийн дууссан байна.", ephemeral=True)

    embed = discord.Embed(title="✅ Засвар дууслаа → Fixed tab-д бүртгэгдлээ", color=0x9B59B6)
    embed.add_field(name="🆔 REP ID", value=f"`{rep_id.upper()}`", inline=True)
    embed.add_field(name="📦 Зүйл", value=f"{result['qty']}ш {result['item']}", inline=True)
    embed.add_field(name="🏢 Салбар", value=result["branch"], inline=True)
    embed.add_field(name="📦 Илгээлт", value=f"`{result['shp_id']}`", inline=True)
    if notes:
        embed.add_field(name="📋 Засварын тайлбар", value=notes, inline=False)

    # SHP бүрэн дууссан эсэх
    shp_status = result.get("shp_status")
    if shp_status == "done":
        embed.add_field(
            name="🎉 Илгээлт бүрэн дууслаа!",
            value=f"`{result['shp_id']}` доторх бүх засвар дуусч **Дууссан** болов.",
            inline=False
        )
    elif shp_status == "partial":
        remaining = result.get("remaining", 0)
        embed.add_field(
            name="⏳ Илгээлтийн явц",
            value=f"`{result['shp_id']}` — {remaining} засвар үлдсэн байна",
            inline=False
        )

    await interaction.followup.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
#  /return  — Зассан зүйлийг салбарт буцаах
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="return", description="Зассан зүйлийг салбарт буцаасныг тэмдэглэх")
@app_commands.describe(rep_id="REP ID (жш: REP-0003)")
async def return_cmd(interaction: discord.Interaction, rep_id: str):
    if not check_channel(interaction):
        return await interaction.response.send_message(
            "❌ Энэ командыг **салбарын суваг** дотор ашиглана уу.", ephemeral=True)

    await interaction.response.defer()
    result = await db(client.sheets.mark_returned, rep_id.upper(), returned_by=str(interaction.user))

    if result is None:
        return await interaction.followup.send(
            f"❌ **{rep_id}** Fixed tab-аас олдсонгүй. Эхлээд `/fix` хийсэн эсэхийг шалгана уу.",
            ephemeral=True)

    if result.get("already_returned"):
        return await interaction.followup.send(
            f"⚠️ **{rep_id.upper()}** аль хэдийн буцаасан байна.\n"
            f"Буцаасан: **{result['ret_by']}** · {result['ret_date']}",
            ephemeral=True)

    embed = discord.Embed(
        title="📤 Салбарт буцаалаа",
        description=f"`{rep_id.upper()}` зассан зүйл салбарт буцаагдлаа.",
        color=0x1ABC9C
    )
    embed.add_field(name="📦 Зүйл", value=f"{result['qty']}ш {result['item']}", inline=True)
    embed.add_field(name="🏢 Салбар", value=result["branch"], inline=True)
    embed.add_field(name="📦 Илгээлт", value=f"`{result['shp_id']}`", inline=True)
    embed.add_field(name="🔧 Зассан", value=f"{result['fix_by']} · {result['fix_date']}", inline=False)
    embed.add_field(name="📤 Буцаасан", value=f"{result['ret_by']} · {result['ret_date']}", inline=False)
    await interaction.followup.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
#  /status  — SHP эсвэл REP статус шалгах
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="status", description="Илгээлт (SHP) эсвэл засвар (REP) статус шалгах")
@app_commands.describe(id="SHP-XXXX эсвэл REP-XXXX")
async def status_cmd(interaction: discord.Interaction, id: str):
    await interaction.response.defer(ephemeral=True)
    id_upper = id.strip().upper()

    if id_upper.startswith("SHP-"):
        result = await db(client.sheets.get_shipment_status, id_upper)
        if result is None:
            return await interaction.followup.send(f"❌ **{id_upper}** олдсонгүй.", ephemeral=True)

        emoji_map = {"Илгээсэн": "📤", "Хүлээж авсан": "📥", "Дууссан": "✅"}
        emoji = emoji_map.get(result["status"], "❓")
        color = 0x2ECC71 if result["status"] == "Дууссан" else 0xF39C12

        embed = discord.Embed(title=f"{emoji} Илгээлтийн статус — {id_upper}", color=color)
        embed.add_field(name="🏢 Салбар", value=result["branch"], inline=True)
        embed.add_field(name="📊 Статус", value=result["status"], inline=True)
        embed.add_field(name="📅 Огноо", value=result["created_date"], inline=True)

        done   = [r for r in result["reps"] if r["location"] == "fixed"]
        active = [r for r in result["reps"] if r["location"] == "repair"]

        if active:
            lines = "\n".join(f"`{r['rep_id']}` — {r['qty']}ш {r['item']} [{r['status']}]" for r in active)
            embed.add_field(name="⏳ Засварлаж байна", value=lines, inline=False)
        if done:
            lines = "\n".join(f"`{r['rep_id']}` — {r['qty']}ш {r['item']} ✅" for r in done)
            embed.add_field(name="✅ Дууссан", value=lines, inline=False)

    elif id_upper.startswith("REP-"):
        result = await db(client.sheets.get_repair_status, id_upper)
        if result is None:
            return await interaction.followup.send(f"❌ **{id_upper}** олдсонгүй.", ephemeral=True)

        loc = result["location"]
        loc_label = {
            "repair":   "Repairs tab (засварлаж байна)",
            "fixed":    "Fixed tab (дууссан)",
            "returned": "Fixed tab (салбарт буцаасан)"
        }.get(loc, loc)
        loc_emoji = {"repair": "⏳", "fixed": "✅", "returned": "📤"}.get(loc, "❓")
        loc_color = {"repair": 0xF39C12, "fixed": 0x2ECC71, "returned": 0x1ABC9C}.get(loc, 0x95A5A6)

        embed = discord.Embed(
            title=f"{loc_emoji} Засварын статус — {id_upper}",
            color=loc_color
        )
        embed.add_field(name="📦 Зүйл", value=f"{result['qty']}ш {result['item']}", inline=True)
        embed.add_field(name="🏢 Салбар", value=result["branch"], inline=True)
        embed.add_field(name="📊 Байршил", value=loc_label, inline=True)
        embed.add_field(name="📦 Илгээлт", value=f"`{result['shp_id']}`", inline=True)
        embed.add_field(name="📊 Статус", value=result["status"], inline=True)
        if result.get("notes"):
            embed.add_field(name="📋 Тэмдэглэл", value=result["notes"], inline=False)
        if loc == "returned":
            embed.add_field(name="📤 Буцаасан",
                            value=f"{result['ret_by']} · {result['ret_date']}", inline=False)
    else:
        return await interaction.followup.send(
            "❌ SHP-XXXX эсвэл REP-XXXX форматаар оруулна уу.", ephemeral=True)

    await interaction.followup.send(embed=embed, ephemeral=True)


# ═══════════════════════════════════════════════════════════════════════════════
#  /aguulakh, /stock_add, /swap  — Салбарын агуулах
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="aguulakh", description="Энэ салбарын агуулах дахь зүйлсийн жагсаалт")
async def aguulakh_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    branch = interaction.channel.name
    items = await db(client.sheets.get_aguulakh, branch)

    embed = discord.Embed(
        title=f"📦 Агуулах — {branch}",
        color=0x3498DB
    )
    if not items:
        embed.description = "_Хоосон. `/stock_add` командаар зүйл нэмнэ үү._"
    else:
        lines = "\n".join(
            f"• **{it['item']}** — `{it['qty']}ш`"
            + (f"  _({it['notes']})_" if it["notes"] else "")
            for it in items
        )
        embed.description = lines
        embed.set_footer(text=f"Нийт {len(items)} төрөл")
    await interaction.followup.send(embed=embed, ephemeral=True)


@client.tree.command(name="stock_add", description="Агуулахад зүйл нэмэх (эсвэл хасах)")
@app_commands.describe(
    item="Зүйлийн нэр (жш: mouse, keyboard, чихэвч)",
    qty="Тоо (хасах бол сөрөг тоо)",
    notes="Тэмдэглэл (заавал биш)",
    angilal="Ангилал (шинэ зүйлд)",
    salbar="Салбар (хоосон бол энэ суваг; тооллогын сувагт заавал)"
)
@app_commands.choices(angilal=[app_commands.Choice(name=c, value=c) for c in AGU_CATS])
@app_commands.autocomplete(salbar=_branch_ac)
async def stock_add_cmd(interaction: discord.Interaction, item: str, qty: int, notes: str = "",
                        angilal: app_commands.Choice[str] | None = None, salbar: str = ""):
    branch = (salbar.strip() or interaction.channel.name).lower()
    if not _branch_ok(branch):
        return await interaction.response.send_message("❌ `salbar`-аас салбараа сонгоно уу.", ephemeral=True)
    await interaction.response.defer()
    result = await db(client.sheets.adjust_stock, branch, item, qty, notes, angilal.value if angilal else "")

    action = "нэмэгдэв" if qty >= 0 else "хасагдав"
    embed = discord.Embed(
        title=f"📦 Агуулах шинэчлэгдэв — {branch}",
        description=(
            f"**{item}** {abs(qty)}ш {action}.\n"
            f"Өмнө: `{result['old_qty']}ш` → Одоо: `{result['new_qty']}ш`"
            + ("\n_✨ Шинэ зүйл үүсгэв_" if result["created"] else "")
        ),
        color=0x2ECC71 if qty >= 0 else 0xE67E22
    )
    if notes:
        embed.add_field(name="📋 Тэмдэглэл", value=notes, inline=False)
    embed.set_footer(text=f"Бүртгэсэн: {interaction.user}")
    await interaction.followup.send(embed=embed)


@client.tree.command(name="swap", description="Эвдэрсэн зүйлийг агуулахаас солих")
@app_commands.describe(
    item="Зүйлийн нэр",
    qty="Хэдэн ширхэг солих",
    reason="Шалтгаан (жш: эвдэрсэн, ажиллахгүй)"
)
async def swap_cmd(interaction: discord.Interaction, item: str, qty: int, reason: str = "эвдэрсэн"):
    await interaction.response.defer()
    if qty <= 0:
        return await interaction.followup.send("❌ Тоо эерэг байх ёстой.", ephemeral=True)

    branch = interaction.channel.name
    result = await db(client.sheets.record_swap, branch, item, qty, reason, str(interaction.user))

    embed = discord.Embed(
        title="🔄 Зүйл солилоо",
        description=f"**{branch}** салбарын **{item}** ({qty}ш) солигдов.",
        color=0xE74C3C
    )
    embed.add_field(name="📋 Шалтгаан", value=reason, inline=True)
    embed.add_field(name="📦 Агуулахад үлдэгдэл", value=f"`{result['remaining']}ш`", inline=True)
    embed.set_footer(text=f"Бүртгэсэн: {interaction.user} · {result['date']}")
    await interaction.followup.send(embed=embed)


# ═══════════════════════════════════════════════════════════════════════════════
#  /haalt  — Ээлжийн хаалт / тооцоо (Modal form)
# ═══════════════════════════════════════════════════════════════════════════════
SHIFT_EMOJI = {
    "Өглөө": "🌅",
    "Орой": "🌙",
    "Бүтэн гараа": "🌗",
}


def _parse_int(raw: str) -> int:
    """'1,500,000' эсвэл '-80 000' → 1500000 / -80000 (зөвхөн тоо + хасах тэмдэг)."""
    if not raw:
        return 0
    raw = raw.strip()
    neg = raw.startswith("-")
    cleaned = re.sub(r"[^\d]", "", raw)
    if not cleaned:
        return 0
    return -int(cleaned) if neg else int(cleaned)


class HaaltModal(ui.Modal, title="🧮 Ээлжийн хаалт"):
    def __init__(self, branch: str, shift: str, worker: str):
        super().__init__()
        self.branch = branch
        self.shift  = shift
        self.worker = worker

    cash = ui.TextInput(
        label="Бэлэн мөнгө (₮)", required=True, max_length=15
    )
    kart = ui.TextInput(
        label="Карт данс (₮)", required=True, max_length=15
    )
    zardal = ui.TextInput(
        label="Зардал (₮)", required=False, max_length=15, default="0"
    )
    qpay = ui.TextInput(
        label="Mobile qpay (₮)", required=False, max_length=15, default="0"
    )
    notes = ui.TextInput(
        label="Зардлын задаргаа (заавал биш)",
        required=False, style=discord.TextStyle.paragraph, max_length=500
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer()

        await save_haalt(interaction, dict(
            branch=self.branch, shift=self.shift, worker=self.worker.strip(),
            cash=_parse_int(self.cash.value), kart=_parse_int(self.kart.value),
            zardal=_parse_int(self.zardal.value), qpay=_parse_int(self.qpay.value),
            notes=(self.notes.value or "").strip(), reported_by=str(interaction.user), now=datetime.now()))


HAALT_FIELDS = (("cash", "Бэлэн мөнгө"), ("kart", "Карт данс"), ("qpay", "Mobile qpay"), ("zardal", "Зардал"))


def haalt_changes(r: dict) -> list[str]:
    """Засварын өөрчлөгдсөн зүйлс: "Бэлэн мөнгө 40,500₮ → 27,000₮"."""
    o = r["old"]
    out = [f"{name} {o[k]:,}₮ → {r[k]:,}₮" for k, name in HAALT_FIELDS if o[k] != r[k]]
    if o["worker"] != r["worker"]:
        out.append(f"Ажилтан {o['worker']} → {r['worker']}")
    if o["notes"] != r["notes"]:
        out.append("Зардлын задаргаа өөрчлөгдсөн")
    return out


def haalt_embed(r: dict, user, reason: str = "") -> discord.Embed:
    o = r["old"]
    embed = discord.Embed(title=("✏️ ЗАСВАР · " if o else "") + f"{SHIFT_EMOJI.get(r['shift'], '🕘')} {r['date']} — {r['shift']}",
                          description=f"**{r['branch']}** · " + (f"~~{o['worker']}~~ → " if o and o["worker"] != r["worker"] else "")
                                      + r["worker"], color=0xE67E22 if o else 0x2ECC71)

    def money(name, new, old):
        return f"**{name}** — " + (f"~~{old:,}₮~~ → " if old is not None and old != new else "") + f"`{new:,}₮`"
    lines = [money(name, r[k], o and o[k]) for k, name in HAALT_FIELDS if k in ("cash", "kart") or r[k] or (o and o[k])]
    lines += ["━━━━━━━━━━━━━━━━━", money("🧮 Нийт орлого", r["net_total"], o and o["cash"] + o["kart"])]
    embed.add_field(name="💰 Дүн", value="\n".join(lines), inline=False)
    if r["notes"]:
        embed.add_field(name="📝 Зардлын задаргаа" + (" (өөрчлөгдсөн)" if o and o["notes"] != r["notes"] else ""),
                        value=r["notes"], inline=False)
    if o:
        embed.add_field(name="❓ Засварын шалтгаан", value=reason, inline=False)
    embed.set_footer(text=f"{'Зассан' if o else 'Бүртгэсэн'}: {user}" + (f" · {datetime.now():%m/%d %H:%M}" if o else "")
                          + (f" (анх {o['stamp'][5:].replace('-', '/')})" if o and o["stamp"] else ""))
    return embed


def haalt_exists_embed(r: dict) -> discord.Embed:
    o = r["old"]
    return discord.Embed(
        title=f"⚠️ ХАДГАЛАГДААГҮЙ — {r['date']} {r['shift']} хаалт аль хэдийн байна", color=0xF1C40F,
        description=f"**Бүртгэлтэй:** {o['worker']} · " + " · ".join(f"{n} `{o[k]:,}₮`" for k, n in HAALT_FIELDS if o[k] or k == "cash")
                    + "\n**Өөрчлөгдөх нь:** " + " · ".join(haalt_changes(r))
                    + "\n\nЗасаж байгаа бол **✏️ Засвар** дарж шалтгаанаа бичнэ үү. Өдөр, ээлжээ андуурсан бол **Болих**.")


class FixReasonModal(ui.Modal, title="✏️ Хаалт засах"):
    reason = ui.TextInput(label="Яагаад засаж байна вэ?", min_length=3, max_length=300,
                          placeholder="жш: бэлэн мөнгийг буруу тоолсон")

    def __init__(self, view):
        super().__init__()
        self.v = view

    async def on_submit(self, interaction: discord.Interaction):
        await self.v.finish(interaction, "fix", self.reason.value.strip())


class HaaltExistsView(ui.View):
    """Тухайн өдөр, ээлжид хаалт байхад: засвар (шалтгаантай) / тусдаа хаалт (өөр хүн) / болих."""
    def __init__(self, data: dict, old: dict, user_id: int):
        super().__init__(timeout=840)   # webhook token 15 минут хүчинтэй
        self.data, self.user_id, self.message, self.busy = data, user_id, None, False
        if old["worker"].lower() == data["worker"].lower():
            self.remove_item(self.other)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.user_id and not self.busy:
            return True
        await interaction.response.send_message("Хаалтыг илгээсэн хүн л дарна.", ephemeral=True)
        return False

    async def on_timeout(self):
        if self.message and not self.busy:
            await self.message.edit(content="⌛ Хугацаа дууссан, шинэ дүн **хадгалагдаагүй**. Засах бол `/haalt` дахин илгээнэ үү.", view=None)

    async def finish(self, interaction: discord.Interaction, mode: str, reason: str = ""):
        if self.busy:
            return await interaction.response.send_message("Аль хэдийн хадгалж байна.", ephemeral=True)
        self.busy = True
        await interaction.response.defer()
        try:
            await save_haalt(interaction, self.data, mode, reason, self.message)
        except Exception:
            self.busy = False   # дахин дарж болно
            await interaction.followup.send("⚠ Хадгалж чадсангүй, дахин оролдоно уу.", ephemeral=True)
            raise
        self.stop()

    @ui.button(label="Засвар", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(FixReasonModal(self))

    @ui.button(label="Тусдаа хаалт (өөр хүн)", emoji="➕", style=discord.ButtonStyle.secondary)
    async def other(self, interaction: discord.Interaction, _):
        await self.finish(interaction, "new")

    @ui.button(label="Болих", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, _):
        self.stop()
        await interaction.response.edit_message(content="Болиулсан, өмнөх хаалт хэвээр.", embed=None, view=None)


async def save_haalt(interaction: discord.Interaction, data: dict, mode: str = "", reason: str = "", message=None):
    """message = "аль хэдийн байна" гэсэн мессеж; хадгалсны дараа түүнийг эцсийн хаалтаар солино."""
    r = await db(client.sheets.add_haalt, **data, mode=mode, reason=reason)
    if not r["saved"]:
        if r["same"]:
            text = f"ℹ {r['date']} {r['shift']} хаалт яг ийм дүнтэй бүртгэлтэй байна, өөрчлөлт алга."
            return await (message.edit(content=text, embed=None, view=None) if message else interaction.followup.send(text))
        view = HaaltExistsView(data, r["old"], interaction.user.id)
        view.message = await interaction.followup.send(embed=haalt_exists_embed(r), view=view, wait=True)
        return
    embed = haalt_embed(r, interaction.user, reason)
    if message:
        await message.edit(content=None, embed=embed, view=None)
    else:
        await interaction.followup.send(embed=embed)
    # Тулгалтыг админд биш, удирдлагын тусдаа сувагт илгээнэ
    try:
        if r["old"]:
            await to_mgmt(f"✏️ **Хаалт засвар** — {r['branch']} · {r['date']} {r['shift']} · {r['worker']}\n"
                          + "\n".join(f"• {x}" for x in haalt_changes(r)) + f"\n**Шалтгаан:** {reason} · {interaction.user}")
        if r["old"] and not _fresh(r["old"]["stamp"]):   # хожуу засвар: одоогийн ээлжийн дүнг хуучин мөрөнд бичихгүй
            y, m, _ = r["date"].split(".")
            await db(client.sheets.haalt_month, r["branch"], f"{y}-{int(m):02d}")
        else:
            await send_tulgalt(r["branch"], r["shift"], r, interaction.user)
    except Exception as e:
        print("tulgalt error:", e)


def _fresh(stamp: str) -> bool:
    """Анхны хаалт 3 цагийн дотор уу (vtms.WINDOW_HOURS-аас бага — ээлж нь олдоно)."""
    return bool(stamp) and datetime.now() - datetime.strptime(stamp, "%Y-%m-%d %H:%M") < timedelta(hours=3)


TOOLLOGO_CHANNEL_ID = _int_env("TOOLLOGO_CHANNEL_ID")   # тооллого зөвхөн энэ сувагт (хоосон бол салбарын сувагт)
TULGALT_CHANNEL_ID = _int_env("TULGALT_CHANNEL_ID")   # удирдлагын суваг; хоосон бол тулгалт хийхгүй
TULGALT_TOLERANCE = 1000   # ₮ — үүнээс бага зөрүүг таарсан гэж үзнэ


# Удирдлагын орлогын мессежүүдийн нэг загвар: гарчиг → 🕘 цаг → "Нэр — `дүн₮`" хэсгүүд → 💰 Нийт орлого; хэсэг бүрийн дунд LINE
LINE = "━━━━━━━━━━━━━━━━━"


def _won(name: str, n: int, note: str = "") -> str:
    return f"{name} — `{n:,}₮`" + (f" · {note}" if note else "")


def _money_title(kind: str, branch: str, date: str, shift: str, who: str) -> str:
    """date: '2027.1.1' эсвэл '2027-01-01'. Haalt-ын "Өглөө" = v3-ийн "Өдөр" → нэг нэрээр."""
    _, m, d = date.replace("-", ".").split(".")
    return f"{SHIFT_EMOJI.get(shift, '🌅')} {branch} · {int(m):02d}/{int(d):02d} {'Өдөр' if shift == 'Өглөө' else shift} · {who} — {kind}"


def _tul_text(got: int, want: int) -> str:
    d = got - want
    return "✅ Таарсан" if abs(d) < TULGALT_TOLERANCE else (f"⬆ {d:,}₮ илүү" if d > 0 else f"⚠ {-d:,}₮ дутуу")


def tulgalt_embed(branch: str, shift: str, h: dict, r, hours: int, footer: str):
    """Хуучин VTMS ↔ haalt."""
    got = h["cash"] + h["kart"] + h["qpay"]
    admin = [f"**👤 {_won('Админ тушаасан', got)}**",
             f"Бэлэн `{h['cash']:,}` · Карт `{h['kart']:,}` · QPay `{h['qpay']:,}` · Зардал `{h['zardal']:,}` (тусдаа)"]
    if r is None:
        color = 0xE67E22
        lines = [f"⚠ VTMS-д сүүлийн {hours} цагт ээлж хаагдаагүй — админ VTMS дээр ээлж солиогүй байж магадгүй", LINE, *admin]
    else:
        net = r["total"] - r["expense"]   # haalt-ын бэлэн/карт нь зарлага хассаны дараах мөнгө
        color = 0x2ECC71 if abs(got - net) < TULGALT_TOLERANCE else 0xE74C3C
        lines = ["🕘 " + " → ".join(x[5:16].replace("-", "/") for x in (r["startedAt"], r["createdAt"])), LINE,
                 f"**🖥 {_won('Тушаах ёстой (VTMS)', net)}**",
                 f"Орлого `{r['total']:,}` − зарлага `{r['expense']:,}`", LINE, *admin,
                 f"VTMS-д бөглөсөн: Бэлэн `{r['admin_cash']:,}` · Карт `{r['admin_card']:,}` · QPay `{r['admin_qpay']:,}`"]
        d = r.get("deposits") or {}
        if d:
            names = {"qpay": "QPay", "transfer": "Шилжүүлэг", "card": "Карт", "cash": "Бэлэн"}
            lines += [LINE, f"**💳 {_won('Гишүүд данс цэнэглэсэн', sum(d.values()))}**",
                      " · ".join(f"{names.get(k, k)} `{v:,}`" for k, v in sorted(d.items(), key=lambda kv: kv[0] != "qpay"))]
        lines += [LINE, f"**Тулгалт: {_tul_text(got, net)}**", f"**💰 {_won('Нийт орлого', r['total'])}**"]
    embed = discord.Embed(title=_money_title("хаалтын тулгалт", branch, h["date"], shift, h["worker"]),
                          description="\n".join(lines), color=color)
    embed.set_footer(text=footer)
    return embed


async def send_tulgalt(branch: str, shift: str, h: dict, user):
    s = await asyncio.to_thread(v3.shift_for_haalt, branch, vtms.WINDOW_HOURS)
    r = await asyncio.to_thread(vtms.find_report, branch) if branch.lower() in vtms.BRANCH_MAP else None
    report = s["till"] if s else (r["total"] if r else None)   # v3: админаар дамжих; VTMS: нийт
    try:
        if report is not None:
            await db(client.sheets.set_haalt_report, branch, shift, h["date"], report, s["direct"] if s else None)
        y, m, _ = h["date"].split(".")
        await db(client.sheets.haalt_month, branch, f"{y}-{int(m):02d}")   # Excel хэлбэрийн сарын таб
    except Exception as e:
        print("haalt report/month error:", e)
    channel = client.get_channel(TULGALT_CHANNEL_ID) if TULGALT_CHANNEL_ID else None
    if channel is None:
        return print("tulgalt: TULGALT_CHANNEL_ID хоосон эсвэл суваг олдсонгүй")
    if branch.lower() not in vtms.BRANCH_MAP:
        if s:   # хуучин VTMS-гүй, зөвхөн v3-тай салбар
            return await channel.send(embed=v3_haalt_embed(branch, shift, h, s, f"Бүртгэсэн: {user}"))
        if branch.lower() != "түмэн":   # ponytail: VTMS-гүй салбар; өөр нэмэгдвэл энд
            await channel.send(f"⚠ `{branch}` суваг HAALT_BRANCH_MAP-д алга (байгаа: {', '.join(vtms.BRANCH_MAP) or 'хоосон'}) — тулгалт алгаслаа")
        return
    embed = tulgalt_embed(branch, shift, h, r, vtms.WINDOW_HOURS, f"Бүртгэсэн: {user}")
    if s:
        embed.add_field(name="Шинэ систем (v3)", value=v3_haalt_text(h, s), inline=False)
    await channel.send(embed=embed)


# ── v3: ээлж солигдмогц орлого, ажилласан цаг ─────────────────────────────────
def _hm(hours: float) -> str:
    m = round(hours * 60)
    return f"{m // 60}ц {m % 60:02d}м"


def _v3_time(s: dict) -> str:
    return (f"🕘 {s['start']:%m/%d %H:%M} → " + ("одоо (⚠ ээлж хаагаагүй)" if s["active"] else f"{s['end']:%m/%d %H:%M}")
            + f" · **{_hm(s['hours'])}**" + (" ⚠ хэт урт" if s["hours"] > v3.MAX_HOURS else ""))


def _v3_got(h: dict) -> int:
    return h["cash"] + h["kart"] + h["qpay"] + h["zardal"]


def v3_haalt_text(h: dict, s: dict) -> str:
    """Админаар дамжсаныг (v3 ↔ haalt) тулгана; шууд дансанд орсныг (kiosk QR, POS, цэнэглэлт) зүгээр харуулна."""
    got, direct = _v3_got(h), sum(v for k, v in s["direct"].items() if k != "member")
    return "\n".join([
        _v3_time(s), LINE,
        f"**🖥 {_won('Админ авсан байх ёстой (систем)', s['till'])}**",
        f"**👤 {_won('Админ тушаасан', got)}**",
        f"Бэлэн `{h['cash']:,}` · Карт `{h['kart']:,}` · QPay `{h['qpay']:,}` · Зардал `{h['zardal']:,}`", LINE,
        f"**🏦 {_won('Шууд дансанд орсон', direct)}**",
        "Kiosk-ын QR, карт (админаар дамжаагүй)",
        LINE, f"**Тулгалт: {_tul_text(got, s['till'])}**", f"**💰 {_won('Нийт орлого', s['till'] + direct)}**"])


def v3_haalt_embed(branch: str, shift: str, h: dict, s: dict, footer: str) -> discord.Embed:
    embed = discord.Embed(title=_money_title("хаалтын тулгалт", branch, h["date"], shift, h["worker"]), description=v3_haalt_text(h, s),
                          color=0x2ECC71 if abs(_v3_got(h) - s["till"]) < TULGALT_TOLERANCE else 0xE74C3C)
    embed.set_footer(text=footer)
    return embed


def v3_shift_embed(s: dict, irts: str) -> discord.Embed:
    lines = [_v3_time(s), LINE,
             f"**🏦 {_won('Шууд дансанд орсон', s['money'] - s['till'])}**",
             _won("Kiosk дээр QR-аар цаг авсан", s["qr"]),
             _won("Kiosk дээр картаар цаг авсан", s["pos"]),
             _won("Гишүүн QR-аар данс цэнэглэсэн", s["top_qr"]),
             _won("Гишүүн картаар данс цэнэглэсэн", s["top_pos"])]
    if s["buffet_qpay"]:
        lines.append(_won("Буфет, QR-аар", s["buffet_qpay"]))
    lines += [LINE, f"**👤 {_won('Админ гараараа авсан', s['till'])}**",
              _won("Админ цаг нээж өгсөн (бэлэн, карт)", s["manual"])]
    if s["cash"]:
        lines.append(_won("4+1 багц, бэлнээр", s["cash"]))
    if s["buffet"] - s["buffet_qpay"]:
        lines.append(_won("Буфет, бэлэн ба карт", s["buffet"] - s["buffet_qpay"]))
    lines += [LINE, f"**💰 {_won('Нийт орлого', s['money'])}**", LINE,
              "ℹ " + _won("Гишүүд данснаасаа тоглосон", s["member"], "цэнэглэхдээ төлсөн тул нийтэд нэмээгүй")]
    if s["g41"]:
        lines.append("ℹ " + _won(f"4+1 багц {s['g41']} удаа", s["g41_sum"], f"дээрх дүнд орсон, {s['g41']} PC үнэгүй"))
    lines.append(irts)
    embed = discord.Embed(title=_money_title("ээлж хаагдлаа", s["branch"], s["date"], s["shift"], s["admin"]),
                          description="\n".join(lines), color=0xE67E22 if s["hours"] > v3.MAX_HOURS else 0x2ECC71)
    embed.set_footer(text=f"v3:{s['id']}")   # restart хийхэд аль ээлжийг мэдээлснээ эндээс уншина
    return embed


async def v3_irts(s: dict) -> str:
    """Бодит цагийг Ирц табд бичээд, мессежид гаргах нэг мөр буцаана."""
    if s["hours"] > v3.MAX_HOURS:
        return f"⚠ Ирцэд бичээгүй: {v3.MAX_HOURS} цагаас урт — ээлжээ хаагаагүй байж магадгүй"
    name = v3.STAFF_MAP.get(s["admin"].lower())
    if not name:
        return f"⚠ Ирцэд бичээгүй: `{s['admin']}` V3_STAFF_MAP-д алга"
    r = await db(client.sheets.irts_shift, name, s["branch"], s["date"], s["shift"], s["hours"], s["id"])
    t = f"{name} {_hm(s['hours'])} → {round_hours(s['hours'])}ц"
    return {"added": f"📋 Ирц: {t}", "exists": f"📋 Ирц: {t}",
            "replaced": f"📋 Ирц: {t} (гараар бичсэнийг бодит цагаар сольсон)",
            "no_staff": f"⚠ Ирцэд бичээгүй: `{name}` Ажилчид табын {s['branch']} салбарт алга"}[r]


_v3_seen = None   # мэдээлсэн ээлжийн id; None = сувгийн түүхээс уншаагүй


@tasks.loop(minutes=1)
async def v3_shift_watch():
    global _v3_seen
    await client.wait_until_ready()
    channel = client.get_channel(TULGALT_CHANNEL_ID)
    if channel is None:
        return
    try:
        if _v3_seen is None:
            after = datetime.now(timezone.utc) - timedelta(hours=v3.LOOKBACK_HOURS + 1)
            _v3_seen = {e.footer.text[3:] async for m in channel.history(after=after, limit=None)
                        if m.author == client.user for e in m.embeds if (e.footer.text or "").startswith("v3:")}
        for s in await asyncio.to_thread(v3.ended_shifts, _v3_seen):
            if v3.is_real(s):
                await channel.send(embed=v3_shift_embed(s, await v3_irts(s)))
            _v3_seen.add(s["id"])   # илгээсний дараа л; алдаа гарвал дараагийн минутад дахина
    except Exception as e:   # loop зогсохгүй
        print("v3_shift_watch error:", e)


UB = timezone(timedelta(hours=8))


DAILY_AT = dtime(10, 30, tzinfo=UB)   # зарим салбар шөнийн ээлжээ 09:00-өөс хойш хаадаг


@tasks.loop(time=DAILY_AT)
async def daily_report():
    """Өдөр бүр DAILY_AT: өчигдрийн мөн цагаас хойш ХААГДСАН ээлжүүдийн орлого, салбар бүрээр (VTMS + v3)."""
    await client.wait_until_ready()
    channel = client.get_channel(TULGALT_CHANNEL_ID) if TULGALT_CHANNEL_ID else None
    if channel is None:
        return
    until = datetime.now(UB).replace(tzinfo=None, hour=DAILY_AT.hour, minute=DAILY_AT.minute, second=0, microsecond=0)
    since = until - timedelta(days=1)
    f = "%Y-%m-%d %H:%M:%S"
    old, new = await asyncio.gather(asyncio.to_thread(vtms.daily_totals, since.strftime(f), until.strftime(f)),
                                    asyncio.to_thread(v3.daily_totals, since, until))
    failed = [n for n, r in (("хуучин VTMS", old), ("v3", new)) if r is None]
    await channel.send(embed=daily_embed((old or []) + (new or []), since, until, failed))


def daily_embed(rows: list, since: datetime, until: datetime, failed: list = ()) -> discord.Embed:
    lines = [f"🕘 {since:%m/%d %H:%M} → {until:%m/%d %H:%M}", LINE]
    for r in rows:
        lines.append(_won(f"**{r['name']}**", r["total"], f"{r['shifts']} ээлж" if r["shifts"] else "⚠ ээлж хаагаагүй")
                     + (f" · зарлага `{r['expense']:,}₮`" if r["expense"] else ""))
    lines += [LINE, f"**💰 {_won('Нийт орлого', sum(r['total'] for r in rows))}**",
              _won("Үүнээс зарлага", sum(r["expense"] for r in rows))]
    if failed:
        lines += [LINE, f"⚠ {', '.join(failed)}-ээс уншиж чадсангүй — нийт дүн дутуу"]
    return discord.Embed(title=f"📊 Салбарууд · {since:%m/%d} — өдрийн орлого", description="\n".join(lines),
                         color=0xE67E22 if failed else 0x3498DB)


async def _salbar_ac(interaction: discord.Interaction, current: str):
    # HAALT_BRANCH_MAP-аас жагсаалт — env-д нэмэхэд л гарч ирнэ
    return [app_commands.Choice(name=s, value=s) for s in vtms.BRANCH_MAP if current.lower() in s][:25]


@client.tree.command(name="tulgalt", description="Өнөөдрийн haalt-ыг VTMS-ийн ээлжтэй дахин тулгах (удирдлагын суваг)")
@app_commands.describe(salbar="Сувгийн нэр (жш 4-муис)", eelj="Ээлж",
                       tsag="VTMS-ийн ээлжийг хэдэн цагийн дотроос хайх (default 24)")
@app_commands.choices(eelj=[
    app_commands.Choice(name="🌅 Өглөө", value="Өглөө"),
    app_commands.Choice(name="🌙 Орой", value="Орой"),
    app_commands.Choice(name="🌗 Бүтэн гараа", value="Бүтэн гараа"),
])
@app_commands.autocomplete(salbar=_salbar_ac)
async def tulgalt_cmd(interaction: discord.Interaction, salbar: str,
                      eelj: app_commands.Choice[str], tsag: int = 24):
    if not TULGALT_CHANNEL_ID or interaction.channel_id != TULGALT_CHANNEL_ID:
        return await interaction.response.send_message(
            "❌ `/tulgalt`-ыг зөвхөн удирдлагын тулгалтын сувагт ашиглана.", ephemeral=True)
    salbar = salbar.strip().lower()
    if salbar not in vtms.BRANCH_MAP:
        return await interaction.response.send_message(
            f"❌ `{salbar}` VTMS-тэй холбогдоогүй. Боломжтой: {', '.join(vtms.BRANCH_MAP)}", ephemeral=True)
    await interaction.response.defer()
    # ponytail: өнөөдөр, олдохгүй бол өчигдөр (шөнийн ээлж өдрийн заагаар гарна)
    days = [datetime.now() - timedelta(days=d) for d in (0, 1)]
    dates = [f"{d.year}.{d.month}.{d.day}" for d in days]
    h = None
    for ds in dates:
        h = await db(client.sheets.get_haalt, salbar, eelj.value, ds)
        if h:
            break
    if h is None:
        return await interaction.followup.send(
            f"⚠ `Тооцоо-{salbar}` tab-д {eelj.value} ээлжийн {' / '.join(dates)} мөр хоосон эсвэл олдсонгүй.")
    r = await asyncio.to_thread(vtms.find_report, salbar, None, tsag)
    await interaction.followup.send(embed=tulgalt_embed(salbar, eelj.value, h, r, tsag, f"Гараар шалгасан: {interaction.user}"))


def grants_text(branch: str, date: str, shift: str, shifts: list) -> str:
    out = []
    for g in shifts:
        ok = [l for l in g["logs"] if l.get("flag") != "stopped"]   # шууд зогсоосныг харуулна, дүнд оруулахгүй
        out.append(f"{branch} · {date} {shift} · {g['admin']} · {g['start']:%m/%d %H:%M} → {g['end']:%m/%d %H:%M}")
        out += [f"  {l['at']:%m/%d %H:%M}  {l['pc']:<8} {_hm(l['min'] / 60):>8}  {l['amount']:>8,}₮"
                + ("  (сунгасан)" if l["kind"] == "extend" else "")
                + {"stopped": "  (шууд зогсоосон, тооцоогүй)", "dup": "  (QR-аар бас төлсөн, шалгах)"}.get(l.get("flag"), "")
                for l in g["logs"]]
        out.append(f"  НИЙТ: {len(ok)} удаа · {_hm(sum(l['min'] for l in ok) / 60)} · {sum(l['amount'] for l in ok):,}₮\n")
    return "\n".join(out)


@client.tree.command(name="zadargaa", description="v3: ээлжийн 'админ өгсөн цаг'-ийн задаргаа (удирдлагын суваг)")
@app_commands.describe(salbar="v3 салбар (жш 9-суис)", ognoo="Ээлж ЭХЭЛСЭН өдөр, жш 2026-12-26",
                       eelj="Ээлж")
@app_commands.choices(eelj=[app_commands.Choice(name="🌅 Өдөр", value="Өдөр"),
                            app_commands.Choice(name="🌙 Орой", value="Орой")])
async def zadargaa_cmd(interaction: discord.Interaction, salbar: str, ognoo: str, eelj: app_commands.Choice[str]):
    if not TULGALT_CHANNEL_ID or interaction.channel_id != TULGALT_CHANNEL_ID:
        return await interaction.response.send_message("❌ Зөвхөн удирдлагын сувагт.", ephemeral=True)
    await interaction.response.defer()
    try:
        shifts = await asyncio.to_thread(v3.grants, salbar.strip(), ognoo.strip(), eelj.value)
    except Exception as e:
        return await interaction.followup.send(f"⚠ Уншиж чадсангүй: `{e!r}`"[:1900])
    if not shifts:
        return await interaction.followup.send(f"⚠ `{salbar}` {ognoo} {eelj.value} — v3 ээлж олдсонгүй (эсвэл v3-тай холбоогүй салбар)")
    text = grants_text(salbar, ognoo, eelj.value, shifts)
    if len(text) < 1900:
        return await interaction.followup.send(f"```\n{text}\n```")
    await interaction.followup.send("Задаргаа:", file=discord.File(io.BytesIO(text.encode("utf-8")), f"zadargaa-{salbar}-{ognoo}.txt"))


@client.tree.command(name="tulgalt_nohoh", description="v3: ehleh өдрөөс хойшх бүх haalt-ын системийн дүнг дахин бодож бичих (удирдлагын суваг)")
@app_commands.describe(ehleh="Эхлэх өдөр, жш 2026-12-01")
async def tulgalt_nohoh_cmd(interaction: discord.Interaction, ehleh: str):
    if not TULGALT_CHANNEL_ID or interaction.channel_id != TULGALT_CHANNEL_ID:
        return await interaction.response.send_message("❌ Зөвхөн удирдлагын сувагт.", ephemeral=True)
    await interaction.response.defer()
    lines = []
    for br in v3.BRANCH_MAP:
        try:
            shifts = await asyncio.to_thread(v3.ended_since, br, datetime.strptime(ehleh.strip(), "%Y-%m-%d"))
            acc = {}   # нэг haalt мөрөнд хэд хэдэн v3 ээлж (хуваагдсан) → нийлүүлнэ
            for x in shifts:
                a = acc.setdefault(v3.haalt_key(x["date"], x["shift"]), [0, {}])
                a[0] += x["till"]
                for k, v in x["direct"].items():
                    a[1][k] = a[1].get(k, 0) + v
            missing = await db(client.sheets.set_haalt_reports, br, [(sh, ds, t, d) for (sh, ds), (t, d) in acc.items()])
            for mo in sorted({f"{ds.split('.')[0]}-{int(ds.split('.')[1]):02d}" for _, ds in acc}):
                await db(client.sheets.haalt_month, br, mo)
            lines.append(f"**{br}** — {len(acc) - len(missing)} haalt шинэчилсэн"
                         + (f" · haalt-гүй {len(missing)}: " + ", ".join(f"{ds} {sh}" for sh, ds in missing) if missing else ""))
        except Exception as e:
            lines.append(f"**{br}** — ⚠ `{e!r}`"[:400])
    await interaction.followup.send("🔁 Тулгалт нөхлөө\n" + "\n".join(lines)[:1900])


@client.tree.command(name="haalt", description="Ээлжийн хаалт / тооцоо бүртгэх (form гарч ирнэ)")
@app_commands.describe(eelj="Ээлж сонгоно уу", ajiltan="Ажилтны нэр")
@app_commands.choices(eelj=[
    app_commands.Choice(name="🌅 Өглөө", value="Өглөө"),
    app_commands.Choice(name="🌙 Орой", value="Орой"),
    app_commands.Choice(name="🌗 Бүтэн гараа", value="Бүтэн гараа"),
])
async def haalt_cmd(interaction: discord.Interaction,
                    eelj: app_commands.Choice[str], ajiltan: str):
    # Зөвхөн тооцооны бүлгийн (category) сувгуудад зөвшөөрнө
    if HAALT_CATEGORY_ID is not None and not _is_haalt_here(interaction.channel):
        return await interaction.response.send_message(
            "❌ `/haalt` командыг зөвхөн **тооцооны бүлгийн суваг**т ашиглана.", ephemeral=True)

    # Channel нэрийг салбар болгоно
    branch = interaction.channel.name
    modal = HaaltModal(branch=branch, shift=eelj.value, worker=ajiltan)
    await interaction.response.send_modal(modal)


# ═══════════════════════════════════════════════════════════════════════════════
#  Менежерийн ажил: /irts  /tootsoo  /toollogo  /checklist
# ═══════════════════════════════════════════════════════════════════════════════
async def to_mgmt(content: str):
    """Удирдлагын сувагт (TULGALT_CHANNEL_ID) мэдэгдэнэ; тохируулаагүй бол чимээгүй."""
    ch = client.get_channel(TULGALT_CHANNEL_ID) if TULGALT_CHANNEL_ID else None
    if ch:
        await ch.send(content)


ROLES = {"Админ": "👤", "Тогооч": "🍳", "Үйлчлэгч": "👩", "Заал": "🎮"}   # Ирцэд харагдах дараалал


def _role_rank(role: str) -> int:
    return list(ROLES).index(role) if role in ROLES else len(ROLES)


def irts_text(added: list) -> str:
    """[(үүрэг, мөр)] → үүргээр бүлэглэж, бүлэг хооронд зураас."""
    groups = {}
    for role, line in sorted(added, key=lambda x: _role_rank(x[0])):
        groups.setdefault(role, []).append(f"✅ {line}")
    return "\n━━━━━━━━━━━━━━━\n".join(f"{ROLES.get(role, '▫')} **{role or 'Бусад'}**\n" + "\n".join(lines)
                                       for role, lines in groups.items())


class HoursModal(ui.Modal, title="🕒 Өөр цаг"):
    """Сонгосон хүн бүр нэг мөр: "Нэр: 8" → өөрчилнө ("12" эсвэл "9-21")."""
    def __init__(self, view):
        super().__init__()
        self.v = view
        self.lines = ui.TextInput(label="Цагийг өөрчилнө: 12 эсвэл 9-21", style=discord.TextStyle.paragraph,
                                  default="\n".join(f"{p['name']}: {view.hours_text(p)}" for p in view.picked), max_length=2000)
        self.add_item(self.lines)

    async def on_submit(self, interaction: discord.Interaction):
        bad = self.v.set_hours(self.lines.value)
        await interaction.response.edit_message(content=self.v.text(bad), view=self.v)


class IrtsView(ui.View):
    """Админ өнөөдөр ажилласан хүмүүсээ сонгоно; өдөр+орой хоёулаа гардаг хүнд ээлжийг асууна."""
    def __init__(self, branch: str, staff: list):
        super().__init__(timeout=900)
        staff = sorted(staff, key=lambda p: _role_rank(p["role"]))   # сонгох жагсаалт ч үүргээрээ
        self.branch, self.staff, self.picked, self.shift = branch, staff, [], "Өдөр"
        sel = ui.Select(placeholder="Өнөөдөр ажилласан хүмүүс", min_values=1, max_values=len(staff),
                        options=[discord.SelectOption(
                            label=p["name"][:100], emoji=ROLES.get(p["role"]),
                            description=f"{p['role']} · " + " / ".join(
                                f"{k} {v:g}ц" for k, v in (("Өдөр", p["day"]), ("Орой", p["night"])) if v),
                            value=str(i)) for i, p in enumerate(staff)])
        sel.callback = self.on_pick
        self.sel = sel
        self.add_item(sel)
        if any(p["day"] and p["night"] for p in staff):
            sh = ui.Select(placeholder="Өдөр/орой гардаг хүний ээлж: 🌅 Өдөр", row=1, options=[
                discord.SelectOption(label="Өдөр", emoji="🌅", value="Өдөр", default=True),
                discord.SelectOption(label="Орой", emoji="🌙", value="Орой")])
            sh.callback = self.on_shift
            self.sh = sh
            self.add_item(sh)

    def shift_of(self, p: dict) -> str:
        # ponytail: нэг л ээлжтэй хүнд тэр ээлж нь; хоёулаа бол сонгосон ээлж
        return self.shift if p["day"] and p["night"] else ("Өдөр" if p["day"] else "Орой")

    def hours_text(self, p: dict) -> str:
        return p["custom"][1] if p.get("custom") else f"{p['night'] if self.shift_of(p) == 'Орой' else p['day']:g}"

    def set_hours(self, text: str) -> list[str]:
        """Мөрүүдийг уншина; ойлгоогүй мөрүүдийг буцаана (тэр хүний цаг өөрчлөгдөхгүй)."""
        left, bad = list(self.picked), []
        for line in filter(None, (x.strip() for x in text.splitlines())):
            name, _, raw = line.partition(":")
            p = next((p for p in left if p["name"].lower() == name.strip().lower()), None)
            h, raw = parse_hours(raw), raw.strip()
            if not p or h is None:
                bad.append(line); continue
            left.remove(p)
            fixed = p["night"] if self.shift_of(p) == "Орой" else p["day"]
            p["custom"] = (h, raw) if raw != f"{fixed:g}" else None   # "9-17" = 8ц ч гэсэн бичсэнээр нь (буцааж засахад)
        return bad

    def text(self, bad: list = ()) -> str:
        out = "**Сонгосон:**\n" + "\n".join(
            f"• {p['name']} — {self.shift_of(p)}, " + (f"**{p['custom'][0]:g}ц** 🕒" if p.get("custom") else f"{self.hours_text(p)}ц")
            for p in self.picked)
        if bad:
            out += "\n⚠ Ойлгосонгүй (цаг нь өөрчлөгдөөгүй): " + " · ".join(f"`{x[:60]}`" for x in bad[:5]) + "\nЖишээ: `Нэр: 12` эсвэл `Нэр: 9-21`"
        return out + "\n\nЗөв бол **Бүртгэх** дарна уу."

    async def on_pick(self, interaction: discord.Interaction):
        self.picked = [self.staff[int(i)] for i in self.sel.values]
        for p in self.staff:
            if p not in self.picked:
                p["custom"] = None
        await interaction.response.defer()

    async def on_shift(self, interaction: discord.Interaction):
        self.shift = self.sh.values[0]
        await interaction.response.defer()

    @ui.button(label="Өөр цаг", emoji="🕒", style=discord.ButtonStyle.secondary, row=2)
    async def custom(self, interaction: discord.Interaction, _):
        if not self.picked:
            return await interaction.response.send_message("Эхлээд хүмүүсээ сонгоно уу.", ephemeral=True)
        await interaction.response.send_modal(HoursModal(self))

    @ui.button(label="Бүртгэх", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def save(self, interaction: discord.Interaction, _):
        if not self.picked:
            return await interaction.response.send_message("Эхлээд хүмүүсээ сонгоно уу.", ephemeral=True)
        picks = [(p, self.shift_of(p)) for p in self.picked]
        await interaction.response.edit_message(content="⏳ Бүртгэж байна…", view=None)
        r = await db(client.sheets.irts_add, self.branch, picks, interaction.user.display_name)
        msg = f"📋 **Ирц — {self.branch}** · {interaction.user.display_name}"
        if r["added"]:
            msg += "\n" + irts_text(r["added"])
        if r["changed"]:
            msg += "\n🕒 Цаг засагдсан:\n" + "\n".join(f"• {x}" for x in r["changed"])
        if r["skipped"]:
            msg += "\nℹ Өнөөдөр аль хэдийн бүртгэгдсэн:\n" + "\n".join(f"• {x}" for x in r["skipped"])
        await interaction.followup.send(msg)


# Нэг байранд байдаг салбарууд: суваг → [(нөгөө салбар, үүрэг)]
IRTS_SHARED = {"4-ps": [("4-муис", "Үйлчлэгч")]}


@tasks.loop(time=dtime(23, 15, tzinfo=UB))   # ponytail: Claude-ын sheet ~23:00-д бөглөгдөнө
async def claude_log():
    """"Claude ajliin tailan" sheet-ийн өнөөдрийн мөрүүд → Тайлан (давхардуулахгүй)."""
    try:
        n = await db(client.sheets.import_claude_log, datetime.now(UB).strftime("%Y-%m-%d"))
        print(f"claude_log: {n} мөр нэмсэн")
    except Exception as e:
        print("claude_log error:", e)


@tasks.loop(time=[dtime(11, 0, tzinfo=UB), dtime(21, 0, tzinfo=UB)])
async def irts_remind():
    """11:00 (Өдөр), 21:00 (Орой) — тэр ээлжийн Ирцээ бүртгээгүй салбарын сувагт /irts сануулга."""
    await client.wait_until_ready()
    try:
        now = datetime.now(UB)
        done = await db(client.sheets.irts_done, now.strftime("%Y-%m-%d"), "Өдөр" if now.hour < 16 else "Орой")
        branches = {p["branch"] for p in await db(client.sheets.get_staff)} - done
    except Exception as e:
        return print("irts_remind error:", e)
    for ch in client.get_all_channels():
        if isinstance(ch, discord.TextChannel) and ch.name.lower() in branches:
            try:
                await ch.send("⏰ Ирцээ бүртгүүлээрэй — `/irts`")
            except discord.HTTPException as e:
                print("irts_remind send error:", ch.name, e)


@client.tree.command(name="irts", description="Ирц: өнөөдөр ажилласан хүмүүсийг нэрээр нь бүртгэх")
async def irts_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    branch = interaction.channel.name
    staff = await db(client.sheets.get_staff, branch)
    for other, role in IRTS_SHARED.get(branch.lower(), []):   # нэг байранд: нөгөө салбарын үйлчлэгчийг ч бүртгэнэ
        staff += [p for p in await db(client.sheets.get_staff, other) if p["role"] == role]
    staff = staff[:25]   # ponytail: Discord select 25 хүртэл
    if not staff:
        return await interaction.followup.send(
            f"❌ `{branch}` салбарт ажилтан алга. Ирц Sheet-ийн `Ажилчид` табд нэмнэ үү.", ephemeral=True)
    await interaction.followup.send("Өнөөдөр ажилласан хүмүүсээ сонгоод **Бүртгэх** дарна уу. Тогтмол цагаасаа өөр ажилласан бол эхлээд **🕒 Өөр цаг**:",
                                    view=IrtsView(branch, staff), ephemeral=True)


def _branch_ok(name: str) -> bool:
    return not REPAIR_CHANNELS or name.lower() in REPAIR_CHANNELS


@client.tree.command(name="ajiltan_nemeh", description="Ирц: энэ салбарт шинэ ажилтан нэмэх")
@app_commands.describe(ner="Нэр", uureg="Үүрэг", eelj="Ээлж", tsag="Нэг ээлжийн цаг (жишээ нь 10)",
                       unelgee="Цагийн үнэлгээ ₮ (хоосон бол салбарынх)")
@app_commands.choices(uureg=[app_commands.Choice(name=x, value=x) for x in ("Админ", "Заал", "Үйлчлэгч", "Тогооч")],
                      eelj=[app_commands.Choice(name=x, value=x) for x in ("Өдөр", "Орой")])
async def ajiltan_nemeh_cmd(interaction: discord.Interaction, ner: str, uureg: app_commands.Choice[str],
                            eelj: app_commands.Choice[str], tsag: app_commands.Range[float, 1.0, 24.0],
                            unelgee: app_commands.Range[int, 0, 100000] = 0):
    # ponytail: өдөр+орой хоёулаа гардаг хүний нөгөө цагийг Sheet-д гараар
    branch, ner = interaction.channel.name, ner.strip()
    udur_tsag, oroi_tsag = (tsag, 0) if eelj.value == "Өдөр" else (0, tsag)
    if not _branch_ok(branch):
        return await interaction.response.send_message("❌ Салбарын сувагт бичнэ үү.", ephemeral=True)
    if not ner:
        return await interaction.response.send_message("❌ Нэрээ бичнэ үү.", ephemeral=True)
    await interaction.response.defer()
    r = await db(client.sheets.add_staff, branch, ner, uureg.value, udur_tsag, oroi_tsag, unelgee)
    hrs = " / ".join(f"{k} {v:g}ц" for k, v in (("Өдөр", udur_tsag), ("Орой", oroi_tsag)) if v)
    msg = {"added": f"✅ **{ner}** ({uureg.value} · {hrs}) `{branch}`-д нэмэгдлээ.",
           "back": f"✅ **{ner}** буцаж ирлээ ({uureg.value} · {hrs}) `{branch}`.",
           "exists": f"ℹ **{ner}** `{branch}`-д аль хэдийн байна."}[r]
    if r != "exists":
        msg += "\nБанк, дансыг Ирц Sheet-ийн `Ажилчид` табд нэмээрэй."
    await interaction.followup.send(msg)


class LeaveView(ui.View):
    def __init__(self, branch: str, staff: list):
        super().__init__(timeout=900)
        self.branch = branch
        sel = ui.Select(placeholder="Гарсан хүн(үүд)", min_values=1, max_values=len(staff),
                        options=[discord.SelectOption(label=p["name"][:100], description=p["role"] or None,
                                                      value=p["name"][:100]) for p in staff])
        sel.callback = self.on_pick
        self.sel = sel
        self.add_item(sel)

    async def on_pick(self, interaction: discord.Interaction):
        await interaction.response.edit_message(content="⏳ …", view=None)
        names = await db(client.sheets.staff_leave, self.branch, list(self.sel.values))
        msg = f"👋 **Гарсан** `{self.branch}` · {interaction.user.display_name}\n" + "\n".join(f"• {n}" for n in names)
        await interaction.followup.send(msg)
        await to_mgmt(msg)


@client.tree.command(name="ajiltan_garsan", description="Ирц: гарсан ажилтныг тэмдэглэх (жагсаалтаас хасна)")
async def ajiltan_garsan_cmd(interaction: discord.Interaction):
    branch = interaction.channel.name
    if not _branch_ok(branch):
        return await interaction.response.send_message("❌ Салбарын сувагт бичнэ үү.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    staff = (await db(client.sheets.get_staff, branch))[:25]
    if not staff:
        return await interaction.followup.send(f"❌ `{branch}` салбарт ажилтан алга.", ephemeral=True)
    await interaction.followup.send("Гарсан хүнээ сонгоно уу (буцаж ирвэл `/ajiltan_nemeh`):",
                                    view=LeaveView(branch, staff), ephemeral=True)


class ExtraView(ui.View):
    """Нэмэлт цаг: хүмүүсээ сонгоход шууд бүртгэнэ."""
    def __init__(self, staff: list, hours: float, where: str):
        super().__init__(timeout=900)
        self.staff, self.hours, self.where = staff, hours, where
        sel = ui.Select(placeholder=f"Хэн {hours:g} цаг нэмэлт хийсэн бэ?", min_values=1, max_values=len(staff),
                        options=[discord.SelectOption(label=p["name"][:100], description=f"{p['role']} · {p['branch']}",
                                                      value=str(i)) for i, p in enumerate(staff)])
        sel.callback = self.on_pick
        self.sel = sel
        self.add_item(sel)

    async def on_pick(self, interaction: discord.Interaction):
        people = [self.staff[int(i)] for i in self.sel.values]
        await interaction.response.edit_message(content="⏳ Бүртгэж байна…", view=None)
        names = await db(client.sheets.irts_extra, people, self.hours, self.where, interaction.user.display_name)
        await interaction.followup.send(f"⏱ **Нэмэлт цаг +{self.hours:g}ц** · {self.where} · {interaction.user.display_name}\n"
                                        + "\n".join(f"• {n}" for n in names))


@client.tree.command(name="nemelt", description="Ирц: нэмэлт цаг (илүү цаг, өөр газар ажилласан)")
@app_commands.describe(tsag="Хэдэн цаг", salbar="Өөр салбарын хүн бол тэр салбар (хоосон бол энэ суваг)",
                       tailbar="Юу хийсэн / хаана (заавал биш)")
@app_commands.autocomplete(salbar=_branch_ac)
async def nemelt_cmd(interaction: discord.Interaction, tsag: app_commands.Range[float, 0.5, 24.0],
                     salbar: str = "", tailbar: str = ""):
    here = interaction.channel.name
    if not _branch_ok(here):
        return await interaction.response.send_message("❌ Салбарын сувагт бичнэ үү.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    staff = await db(client.sheets.get_staff, salbar or here)
    if not salbar:
        for other, role in IRTS_SHARED.get(here.lower(), []):
            staff += [p for p in await db(client.sheets.get_staff, other) if p["role"] == role]
    if not staff:
        return await interaction.followup.send(f"❌ `{salbar or here}` салбарт ажилтан алга.", ephemeral=True)
    where = here + (f" · {tailbar.strip()}" if tailbar.strip() else "")
    await interaction.followup.send("Нэмэлт цаг хийсэн хүмүүсээ сонгоно уу:",
                                    view=ExtraView(staff[:25], tsag, where), ephemeral=True)


def _tootsoo_embed(sar: str, d0: int, d1: int, res: dict) -> discord.Embed:
    embed = discord.Embed(title=f"📋 Цалингийн тооцоо — {sar} ({d0}-{d1})", color=0x3498DB)
    for tab, totals in list(res.items())[:25]:
        lines = [f"• {t['name']} — {t['days']} өдөр · `{t['hours']:g}ц` · `{t['pay']:,.0f}₮`" for t in totals]
        embed.add_field(name=f"🏢 {tab}", value="\n".join(lines)[:1024] or "—", inline=False)
    embed.set_footer(text="Дэлгэрэнгүй нь Ирц Sheet-ийн салбар бүрийн табд")
    return embed


def _auto_range(today) -> tuple | None:
    """16-нд → энэ сарын 1-15, 1-нд → өмнөх сарын 16-эцэс; бусад өдөр None."""
    if today.day == 16:
        return today.strftime("%Y-%m"), 1, 15
    if today.day == 1:
        return (today - timedelta(days=1)).strftime("%Y-%m"), 16, 31
    return None


@tasks.loop(time=dtime(10, 0, tzinfo=UB))   # ponytail: 10:00 — шөнийн ээлж (v3) хаагдаж Ирцэд орсны дараа
async def tootsoo_auto():
    await client.wait_until_ready()
    ch = client.get_channel(TULGALT_CHANNEL_ID) if TULGALT_CHANNEL_ID else None
    rng = _auto_range(datetime.now(UB))
    if ch is None or rng is None:
        return
    try:
        res = await db(client.sheets.tootsoo, *rng)
    except Exception as e:
        return await ch.send(f"⚠ Цалингийн тооцоо гаргаж чадсангүй: `{e!r}`"[:1900])
    if res:
        await ch.send(embed=_tootsoo_embed(*rng, res))


@client.tree.command(name="tootsoo", description="Цалингийн тооцоо: хагас сар эсвэл дурын өдрүүд (удирдлагын суваг)")
@app_commands.describe(hagas="Аль хагас", ehleh="Эхлэх өдөр (жш 1)", duusah="Дуусах өдөр (жш 14)",
                       sar="Сар YYYY-MM (хоосон бол энэ сар)")
@app_commands.choices(hagas=[
    app_commands.Choice(name="1-15", value=1),
    app_commands.Choice(name="16-сарын эцэс", value=2),
])
async def tootsoo_cmd(interaction: discord.Interaction, hagas: app_commands.Choice[int] | None = None,
                      ehleh: app_commands.Range[int, 1, 31] = 0, duusah: app_commands.Range[int, 1, 31] = 0,
                      sar: str = ""):
    if TULGALT_CHANNEL_ID and interaction.channel_id != TULGALT_CHANNEL_ID:
        return await interaction.response.send_message("❌ Зөвхөн удирдлагын сувагт.", ephemeral=True)
    sar = sar.strip() or datetime.now(UB).strftime("%Y-%m")
    if not re.fullmatch(r"\d{4}-\d{2}", sar):
        return await interaction.response.send_message("❌ Сар `2026-12` хэлбэрээр.", ephemeral=True)
    if ehleh or duusah:
        d0, d1 = ehleh or 1, duusah or 31
    elif hagas:
        d0, d1 = (1, 15) if hagas.value == 1 else (16, 31)
    else:
        return await interaction.response.send_message("❌ `hagas` эсвэл `ehleh`/`duusah`-аа сонгоно уу.",
                                                       ephemeral=True)
    if d0 > d1:
        return await interaction.response.send_message("❌ Эхлэх өдөр дуусахаас хойш байна.", ephemeral=True)
    await interaction.response.defer()
    res = await db(client.sheets.tootsoo, sar, d0, d1)
    if not res:
        return await interaction.followup.send("📋 Ажилчид болон ирцийн бүртгэл алга.")
    y, m = map(int, sar.split("-"))
    await interaction.followup.send(embed=_tootsoo_embed(sar, d0, min(d1, calendar.monthrange(y, m)[1]), res))


class CountModal(ui.Modal):
    def __init__(self, view: "CountView"):
        super().__init__(title=f"📦 Тооллого {view.pos + 1}-{min(view.pos + 5, len(view.items))}/{len(view.items)}")
        self.v = view
        self.fields = []
        for it in view.items[view.pos:view.pos + 5]:
            pre = view.prefill.get(it["item"])   # зурагнаас таньсан тоо (засаж болно)
            f = ui.TextInput(label=it["item"][:45], placeholder=f"Бүртгэлд: {it['qty']}", max_length=6,
                             default=None if pre is None else str(pre))
            self.add_item(f)
            self.fields.append((it["item"], f))

    async def on_submit(self, interaction: discord.Interaction):
        try:
            nums = {item: int(f.value.strip()) for item, f in self.fields}
        except ValueError:
            return await interaction.response.send_message("❌ Зөвхөн тоо оруулна уу. Дахин дарна уу.", ephemeral=True)
        if any(n < 0 for n in nums.values()):
            return await interaction.response.send_message("❌ Сөрөг тоо болохгүй.", ephemeral=True)
        v = self.v
        v.counts.update(nums)
        v.pos += 5
        if v.pos < len(v.items):
            return await interaction.response.edit_message(content=v.label(), view=v)
        await interaction.response.edit_message(content="⏳ Хадгалж байна…", view=None)
        res = await db(client.sheets.toollogo, v.branch, v.counts, str(interaction.user))
        diff = [r for r in res if r["diff"]]
        lines = [f"• **{r['item']}**: {r['was']} → {r['now']} (`{r['diff']:+d}`)" for r in diff]
        head = f"📦 **Тооллого — {v.branch}** · {interaction.user.display_name} · {len(res)} зүйл"
        body = "\n".join(lines) if lines else "✅ Бүгд бүртгэлтэй таарлаа."
        photo = [discord.File(io.BytesIO(v.photo[0]), filename=v.photo[1])] if v.photo else []
        await interaction.followup.send(f"{head}\n{body}", files=photo)
        if diff:
            await to_mgmt(f"{head}\n⚠ Зөрүү:\n{body}")


class CountView(ui.View):
    def __init__(self, branch: str, items: list, prefill: dict | None = None, photo: tuple | None = None):
        super().__init__(timeout=1800)
        self.branch, self.items, self.pos, self.counts = branch, items, 0, {}
        self.prefill, self.photo = prefill or {}, photo   # photo = (bytes, filename) — хадгалахад хавсаргана

    def label(self) -> str:
        return (f"📦 **{self.branch}** тооллого: {len(self.items)} зүйл. "
                f"Дараагийн {self.pos + 1}-{min(self.pos + 5, len(self.items))}-г тоолоод оруулна уу.")

    @ui.button(label="Тоолох", emoji="✏️", style=discord.ButtonStyle.primary)
    async def go(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(CountModal(self))


def _new_lines(new: list) -> str:
    return "\n".join(f"{n} | {c} | {cat}" for n, c, cat in new)


class NewEditModal(ui.Modal, title="🆕 Шинэ зүйлс (нэр | тоо | ангилал)"):
    def __init__(self, view: "NewItemsView"):
        super().__init__()
        self.v = view
        self.box = ui.TextInput(label="Мөр бүр: нэр | тоо | ангилал. Хэрэггүйг устга",
                                style=discord.TextStyle.paragraph, default=_new_lines(view.new)[:4000],
                                max_length=4000)
        self.add_item(self.box)

    async def on_submit(self, interaction: discord.Interaction):
        new = []
        for line in self.box.value.splitlines():
            parts = [x.strip() for x in line.split("|")]
            if not parts[0]:
                continue
            try:
                qty = int(parts[1]) if len(parts) > 1 and parts[1] else 0
            except ValueError:
                return await interaction.response.send_message(f"❌ Тоо буруу: `{line}`", ephemeral=True)
            cat = parts[2] if len(parts) > 2 else "Бусад"
            new.append((parts[0], qty, next((c for c in AGU_CATS if c.lower() == cat.lower()), "Бусад")))
        self.v.new = new
        await self.v.save(interaction)


class NewItemsView(ui.View):
    """Зурагнаас олдсон шинэ зүйлсийг нэг товчоор агуулахад нэмэх."""
    def __init__(self, branch: str, new: list):
        super().__init__(timeout=1800)
        self.branch, self.new = branch, new

    def text(self) -> str:
        return (f"🆕 **Бүртгэлд алга** ({len(self.new)}) — шалгаад нэмнэ үү:\n"
                + "\n".join(f"• {n} — {c} · {cat}" for n, c, cat in self.new))[:1900]

    async def save(self, interaction: discord.Interaction):
        await interaction.response.edit_message(content="⏳ Нэмж байна…", view=None)
        added = await db(client.sheets.add_stock_new, self.branch, self.new, f"зурагнаас · {interaction.user}")
        msg = (f"🆕 **{self.branch}** агуулахад нэмэгдлээ · {interaction.user.display_name}\n"
               + "\n".join(f"• {n} — {c} · {cat}" for n, c, cat in self.new if n in added))
        await interaction.followup.send(msg[:1900] if added else "ℹ Шинэ зүйл нэмэгдсэнгүй (бүгд байсан).")

    @ui.button(label="Бүгдийг нэмэх", emoji="✅", style=discord.ButtonStyle.success)
    async def add_all(self, interaction: discord.Interaction, _):
        await self.save(interaction)

    @ui.button(label="Засах", emoji="✏️", style=discord.ButtonStyle.secondary)
    async def fix(self, interaction: discord.Interaction, _):
        await interaction.response.send_modal(NewEditModal(self))


@client.tree.command(name="toollogo", description="Агуулахын тооллого: зүйл бүрийн бодит тоог оруулах")
@app_commands.describe(salbar="Аль салбарын агуулах", angilal="Зөвхөн энэ ангиллыг тоолох (хоосон бол бүгд)",
                       zurag="Агуулахын зураг — тоог нь таньж бөглөнө (та шалгаад засна)")
@app_commands.choices(angilal=[app_commands.Choice(name=c, value=c) for c in AGU_CATS])
@app_commands.autocomplete(salbar=_branch_ac)
async def toollogo_cmd(interaction: discord.Interaction, salbar: str,
                       angilal: app_commands.Choice[str] | None = None, zurag: discord.Attachment | None = None):
    if TOOLLOGO_CHANNEL_ID and interaction.channel_id != TOOLLOGO_CHANNEL_ID:
        return await interaction.response.send_message(f"❌ Тооллогыг <#{TOOLLOGO_CHANNEL_ID}> сувагт хийнэ.",
                                                       ephemeral=True)
    branch = salbar.strip().lower()
    if not _branch_ok(branch):
        return await interaction.response.send_message(f"❌ `{salbar}` салбар алга. Жагсаалтаас сонгоно уу.",
                                                       ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    items = await db(client.sheets.get_aguulakh, branch, angilal.value if angilal else "")
    if not items and not zurag:
        return await interaction.followup.send(
            f"📦 {'`' + angilal.value + '` ангилалд' if angilal else 'Агуулахад'} зүйл алга. "
            "Зураг хавсаргах эсвэл `/stock_add`-аар нэмнэ үү.", ephemeral=True)
    prefill, note, new, photo = {}, "", [], None
    if zurag:
        if not (zurag.content_type or "").startswith("image/") or zurag.size > vision.MAX_BYTES:
            return await interaction.followup.send("❌ 5MB хүртэлх зураг (jpg/png) явуулна уу.", ephemeral=True)
        if not vision.enabled():
            return await interaction.followup.send("❌ Зураг таних тохируулаагүй (ANTHROPIC_API_KEY).", ephemeral=True)
        img = await zurag.read()
        photo = (img, zurag.filename)
        try:
            prefill, new = await vision.count_photo(img, zurag.content_type.split(";")[0],
                                                    [it["item"] for it in items], AGU_CATS)
        except Exception as e:   # ponytail: таних алдвал гараар тоолно
            print(f"toollogo zurag: {e!r}")
            prefill, new = {}, []
            note = "\n⚠ Зургийг таньж чадсангүй — гараар тоолно уу."
        if prefill:
            note += "\n📸 Зурагнаас: " + ", ".join(f"{k} {n}" for k, n in prefill.items()) + " — шалгаад засна уу."
    if items:
        v = CountView(branch, items, prefill, photo)
        await interaction.followup.send(v.label() + note, view=v, ephemeral=True)
    elif not new:
        await interaction.followup.send("📦 Зурагнаас зүйл олдсонгүй." + note, ephemeral=True)
    if new:
        nv = NewItemsView(branch, new)
        await interaction.followup.send(nv.text(), view=nv, ephemeral=True)


class CheckView(ui.View):
    def __init__(self, branch: str, items: list):
        super().__init__(timeout=1800)
        self.branch, self.items, self.done = branch, items, []
        sel = ui.Select(placeholder="Хийсэн ажлаа сонгоно уу", min_values=0, max_values=len(items),
                        options=[discord.SelectOption(label=t[:100], value=str(i)) for i, t in enumerate(items)])
        sel.callback = self.picked
        self.sel = sel
        self.add_item(sel)

    async def picked(self, interaction: discord.Interaction):
        self.done = [self.items[int(i)] for i in self.sel.values]
        await interaction.response.defer()

    @ui.button(label="Илгээх", emoji="📨", style=discord.ButtonStyle.success, row=1)
    async def send(self, interaction: discord.Interaction, _):
        missed = [t for t in self.items if t not in self.done]
        await interaction.response.edit_message(content="⏳ Хадгалж байна…", view=None)
        await db(client.sheets.add_checklist, self.branch, str(interaction.user), self.done, missed)
        who = interaction.user.display_name
        head = f"📝 **Checklist — {self.branch}** · {who} · {len(self.done)}/{len(self.items)}"
        body = ("\n❌ Хийгээгүй: " + ", ".join(missed)) if missed else " ✅"
        await interaction.followup.send(head + body)
        if missed:
            await to_mgmt(head + body)


@client.tree.command(name="checklist", description="Өдөр тутмын ажлын checklist бөглөх")
async def checklist_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    branch = interaction.channel.name
    items = (await db(client.sheets.get_checklist, branch))[:25]   # ponytail: Discord select 25 хүртэл
    if not items:
        return await interaction.followup.send(
            "📝 Checklist хоосон. Sheet-ийн `Checklist` табд ажлуудаа бичнэ үү.", ephemeral=True)
    await interaction.followup.send("Өнөөдөр хийсэн ажлаа сонгоод **Илгээх** дарна уу:",
                                    view=CheckView(branch, items), ephemeral=True)


# ═══════════════════════════════════════════════════════════════════════════════
#  /help  — Командуудын жагсаалт
# ═══════════════════════════════════════════════════════════════════════════════
@client.tree.command(name="help", description="Засварын бүртгэлийн бүх командын жагсаалт")
async def help_cmd(interaction: discord.Interaction):
    embed = discord.Embed(
        title="📋 Засварын бүртгэлийн командууд",
        description="Доорх командуудыг тухайн **салбарын суваг** дотор ашиглана уу.",
        color=0x5865F2
    )

    embed.add_field(
        name="📦 `/shipment`  —  Засварт явуулах багц бүртгэх",
        value=(
            "`items` — Жагсаалт: `1 mouse, 2 keyboard, 10 чихэвч`\n"
            "`notes` — Нэмэлт тайлбар _(заавал биш)_\n"
            "→ Салбар нь **сувгийн нэрнээс** автоматаар тодорхойлогдоно\n"
            "→ **SHP-XXXX** болон тус бүрт **REP-XXXX** үүснэ"
        ),
        inline=False
    )

    embed.add_field(
        name="📥 `/received`  —  Засварын газар хүлээж авсан тэмдэглэх",
        value=(
            "`shp_id` — Илгээлтийн ID, жш: `SHP-0001`\n"
            "→ SHP болон холбоотой бүх REP **Хүлээж авсан** болно"
        ),
        inline=False
    )

    embed.add_field(
        name="✅ `/fix`  —  Засвар дуусгах",
        value=(
            "`rep_id` — Засварын ID, жш: `REP-0003`\n"
            "`notes` — Засварын тайлбар _(заавал биш)_\n"
            "→ REP **Fixed** tab руу шилжинэ; бүх REP дуусвал SHP **Дууссан** болно"
        ),
        inline=False
    )

    embed.add_field(
        name="📤 `/return`  —  Зассан зүйлийг салбарт буцаах",
        value=(
            "`rep_id` — Зассан REP ID\n"
            "→ Fixed tab-д **Буцаасан** хүн/огноо бичигдэнэ"
        ),
        inline=False
    )

    embed.add_field(
        name="🔍 `/status`  —  Статус шалгах",
        value=(
            "`id` — `SHP-XXXX` эсвэл `REP-XXXX`\n"
            "→ Илгээлт эсвэл засварын дэлгэрэнгүй мэдээлэл харуулна"
        ),
        inline=False
    )

    embed.add_field(
        name="🧮 `/haalt`  —  Ээлжийн хаалт / тооцоо бүртгэх",
        value=(
            "`eelj` — 🌅 Өглөө / 🌙 Орой / 🌗 Бүтэн гараа\n"
            "`ajiltan` — Ажилтны нэр\n"
            "→ Form: Бэлэн мөнгө, Карт данс, Зардал, Mobile qpay, Зардлын задаргаа\n"
            "→ **Нийт орлого** = Бэлэн мөнгө + Карт данс автоматаар бодогдоно\n"
            "→ Салбар бүрт тусдаа sheet tab үүснэ"
        ),
        inline=False
    )

    embed.add_field(
        name="📦 Агуулах командууд",
        value=(
            "`/aguulakh` — Энэ салбарын агуулах харах\n"
            "`/stock_add item:mouse qty:10` — Нэмэх (сөрөг тоо хасна)\n"
            "`/swap item:mouse qty:1 reason:эвдэрсэн` — Солих + лог"
        ),
        inline=False
    )

    embed.add_field(
        name="👷 Ажилтны командууд",
        value=(
            "`/irts` — Өнөөдөр ажилласан хүмүүсийг нэрээр нь бүртгэх\n"
            "`/nemelt` — Нэмэлт цаг (илүү цаг, өөр газар ажилласан)\n"
            "`/ajiltan_nemeh` — Шинэ ажилтан нэмэх (банк, дансыг Sheet-д)\n"
            "`/ajiltan_garsan` — Гарсан ажилтныг жагсаалтаас хасах\n"
            "`/toollogo salbar:` — Агуулахын тооллого (тооллогын сувагт, зураг явуулж болно)\n"
            "`/checklist` — Өдрийн ажлын жагсаалт бөглөх\n"
            "`/tootsoo hagas:16-сарын эцэс` — Хагас сарын ирцийн тооцоо (удирдлагын суваг)"
        ),
        inline=False
    )

    embed.add_field(
        name="📌 Workflow",
        value=(
            "**Засвар:** `/shipment` → `/received` → `/fix` → `/return`\n"
            "**Тооцоо:** ээлж бүрийн төгсгөлд `/haalt`\n"
            "**Агуулах:** `/swap` — эвдэрсэн зүйл солих + автомат хасна"
        ),
        inline=False
    )

    await interaction.response.send_message(embed=embed, ephemeral=True)


# ── Events ────────────────────────────────────────────────────────────────────
@client.event
async def on_message(message: discord.Message):
    """Салбарын суваг дотор энгийн текст бичихэд зөв командыг ашиглахыг сануулна."""
    if message.author.bot or message.guild is None:
        return

    # Аль бүлгийн суваг вэ — тэр контекстэд тохирох командыг сануулна
    if _is_haalt_here(message.channel):
        reminder = (
            "📌 Энэ суваг **ээлжийн хаалт**-д зориулагдсан.\n"
            "Тооцоогоо бүртгэхдээ **`/haalt`** командыг ашиглаарай 🙏"
        )
    elif _is_repair_here(message.channel):
        reminder = (
            "📌 Энэ суваг **засварын бүртгэл**-д зориулагдсан.\n"
            "Засварт явуулахдаа **`/shipment`** командыг ашиглаарай 🙏"
        )
    else:
        return

    now = time.time()
    if now - _last_remind.get(message.channel.id, 0) < REMIND_COOLDOWN:
        return
    _last_remind[message.channel.id] = now

    try:
        await message.reply(reminder, delete_after=20, mention_author=False)
    except discord.HTTPException:
        pass


async def _sync_guild(guild: discord.Guild):
    """Global командуудыг тухайн серверт хуулж шууд sync хийнэ (1 цаг хүлээхгүй)."""
    client.tree.copy_global_to(guild=guild)
    await client.tree.sync(guild=guild)


@client.event
async def on_guild_join(guild: discord.Guild):
    """Бот шинэ серверт нэгдэхэд тэр даруй slash командуудыг sync хийнэ."""
    await _sync_guild(guild)
    print(f"✅  Шинэ серверт sync → {guild.name}")


@client.event
async def on_ready():
    print(f"✅  Bot нэвтэрлээ: {client.user}")
    for guild in client.guilds:
        await _sync_guild(guild)
        print(f"✅  Slash командууд sync → {guild.name}")


client.run(DISCORD_TOKEN)
