import discord
from discord import app_commands
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont, ImageOps
import io
import os
import aiohttp 
import asyncio
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
import traceback

# --- MONGODB DRIVER ---
import motor.motor_asyncio

# --- KEEP ALIVE ---
try:
    from keep_alive import keep_alive
    keep_alive()
except ImportError:
    pass

# --- 1. CẤU HÌNH & KẾT NỐI DB ---
load_dotenv()
TOKEN = os.getenv('DISCORD_TOKEN')
MONGO_URI = os.getenv('MONGO_URI')

if not MONGO_URI:
    print("❌ Lỗi: Chưa có MONGO_URI trong file .env")

# Kết nối MongoDB
cluster = motor.motor_asyncio.AsyncIOMotorClient(MONGO_URI)
db = cluster["DiscordBotDB"]
users_col = db["users"]
wars_col = db["wars"]
config_col = db["config"]

ADMIN_USER_ID = 626404653139099648
VN_TZ = timezone(timedelta(hours=7))
active_ping_tasks = {}

# --- CACHE (BỘ NHỚ ĐỆM) ---
# Dùng để lưu War đang chạy giúp Autocomplete hiện ngay lập tức
active_wars_cache = {} 

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# --- 2. CONFIG ROLES ---
RANK_ADMIN_ROLES = []
WAR_ADMIN_ROLES = []

DEFAULT_RANK_ROLES = [
    1457773603339898910, 1457773886450962493, 1457773982895046829, 
    1457774045037727745, 1457773412872359997
]
DEFAULT_WAR_ROLES = [
    1453756074439086164, 
    1457777246524932236
]

async def update_role_config(type_role, role_id):
    global RANK_ADMIN_ROLES, WAR_ADMIN_ROLES
    if type_role == "rank":
        if role_id not in RANK_ADMIN_ROLES:
            RANK_ADMIN_ROLES.append(role_id)
            await config_col.update_one(
                {"_id": "main_config"}, 
                {"$set": {"rank_roles": RANK_ADMIN_ROLES}}, 
                upsert=True
            )
            return True
    elif type_role == "war":
        if role_id not in WAR_ADMIN_ROLES:
            WAR_ADMIN_ROLES.append(role_id)
            await config_col.update_one(
                {"_id": "main_config"}, 
                {"$set": {"war_roles": WAR_ADMIN_ROLES}}, 
                upsert=True
            )
            return True
    return False

# --- 3. COLORS & STATS ---
RANK_COLORS = {
    "D": "#808080", "C": "#FFA500", "F": "#FFFFFF", "B": "#DC143C",
    "A": "#00008B", "S": "#87CEEB", "SS": "#FF4500", "SSS": "#000000", "SSS+": "#000000",
    "SR": "#800080", "SR+": "#9932CC",
    "SSR": "#FFD700", "SSR+": "#DAA520",
    "UR": "#FF0000", "UR+": "#8B0000",
    "LR": "#00FFFF", "LR+": "#00CED1",
    "MR": "#FF00FF", "MR+": "#C71585",
    "X": "#000000", "XX": "#000000", "XXX": "#000000",
    "EX": "#000000", "DX": "#000000",
    "UNMEASURABLE": "#000000", "UNDETECTABLE": "#000000"
}

LIST_STATS = [
    "Counter Dash", "Rush", "Passive", "M1 Trade", "M1 Catch", "Tech",
    "Block", "Reflex", "Combat IQ", "Creativity"
]

# --- 4. ROBLOX API ---
async def get_roblox_avatar(username):
    async with aiohttp.ClientSession() as session:
        try:
            payload = {"usernames": [username], "excludeBannedUsers": True}
            async with session.post("https://users.roblox.com/v1/usernames/users", json=payload) as resp:
                data = await resp.json()
                if not data['data']: return None
                user_id = data['data'][0]['id']
            thumb_url = f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={user_id}&size=420x420&format=Png&isCircular=false"
            async with session.get(thumb_url) as resp:
                data = await resp.json()
                image_url = data['data'][0]['imageUrl']
            async with session.get(image_url) as resp: return await resp.read()
        except: return None

# --- 5. HÀM VẼ ẢNH ---
def draw_text_with_shadow(draw, pos, text, font, text_color, shadow_color, offset=(2,2), align="left", anchor=None):
    x, y = pos
    draw.text((x + offset[0], y + offset[1]), text, font=font, fill=shadow_color, align=align, anchor=anchor)
    draw.text((x, y), text, font=font, fill=text_color, align=align, anchor=anchor)

def draw_aura_text(draw, pos, text, font):
    x, y = pos
    for off_x in range(-4, 5, 2):
        for off_y in range(-4, 5, 2):
            draw.text((x + off_x, y + off_y), text, font=font, fill="#696969") 
    draw.text((x, y), text, font=font, fill="black")
    draw.text((x, y), text, font=font, fill=None, stroke_width=1, stroke_fill="white")

def generate_stats_card(username, display_name, guild_name, stats_dict, avatar_bytes, war_info):
    try:
        bg_path = "assets/bg.png"
        font_path = "assets/font.ttf"
        
        if not os.path.exists(bg_path): return None, "❌ Thiếu file: assets/bg.png"
        if not os.path.exists(font_path): return None, "❌ Thiếu file: assets/font.ttf"

        base_img = Image.open(bg_path).convert("RGBA").resize((1920, 1080))
        draw = ImageDraw.Draw(base_img)
        
        try:
            font_name = ImageFont.truetype(font_path, 55)
            font_label_small = ImageFont.truetype(font_path, 35) 
            font_rank_small = ImageFont.truetype(font_path, 38)
            font_feat = ImageFont.truetype(font_path, 35) 
            font_label = ImageFont.truetype(font_path, 40) 
        except Exception as e:
            return None, f"❌ Lỗi Font: {e}"

        avatar_x = 320
        avatar_y = 70
        avatar_size = (350, 285) 

        if avatar_bytes:
            try:
                avatar_img = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
                avatar_img = avatar_img.resize(avatar_size) 
                base_img.paste(avatar_img, (avatar_x, avatar_y), avatar_img)
            except: pass
        else:
            draw_text_with_shadow(draw, (avatar_x + 50, avatar_y + 100), "(No Avatar)", font_label, "gray", "black")

        draw_text_with_shadow(draw, (1000, 120), username, font_name, "white", "black")
        draw_text_with_shadow(draw, (1000, 200), display_name, font_name, "yellow", "black") 

        feat_text = stats_dict.get("feat", "")
        if feat_text:
            draw_text_with_shadow(draw, (200, 460), feat_text, font_feat, "orange", "black")

        start_x_small = 930 
        start_y_small = 460 
        row_gap_small = 55 
        
        for i, label in enumerate(LIST_STATS):
            current_y = start_y_small + (i * row_gap_small)
            raw_rank = stats_dict.get(label, "F")
            clean_rank = raw_rank.replace("Rank ", "").strip()
            
            draw_text_with_shadow(draw, (start_x_small, current_y), f"{label}:", font_label_small, "white", "black")
            
            rank_img_x_small = 1190 
            rank_text_x_small = 1500 
            vertical_offset_small = 5

            rank_img_path = f"assets/Rank{clean_rank}.png"
            if os.path.exists(rank_img_path):
                rank_img = Image.open(rank_img_path).convert("RGBA")
                r_w, r_h = rank_img.size
                target_h = 30
                ratio = target_h / r_h
                rank_img = rank_img.resize((int(r_w * ratio), target_h))
                base_img.paste(rank_img, (rank_img_x_small, current_y + vertical_offset_small), rank_img)
            else:
                draw_text_with_shadow(draw, (rank_img_x_small, current_y), "(No Img)", font_label_small, "gray", "black")

            if clean_rank in ["SSS+", "X", "XX", "XXX", "EX", "DX", "UNMEASURABLE", "UNDETECTABLE"]:
                draw_aura_text(draw, (rank_text_x_small, current_y + vertical_offset_small), raw_rank, font_rank_small)
            else:
                draw_text_with_shadow(draw, (rank_text_x_small, current_y + vertical_offset_small), raw_rank, font_rank_small, RANK_COLORS.get(clean_rank, "white"), "black")

        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            return image_binary.read(), None
            
    except Exception as e:
        traceback.print_exc()
        return None, f"❌ Lỗi Code: {e}"

def generate_war_card(guild_name, guild_icon_bytes, enemy_name, enemy_icon_bytes, time_str):
    try:
        bg_path = "assets/warbg.png" 
        font_path = "assets/font.ttf"

        if not os.path.exists(bg_path): return None, "❌ Thiếu file: assets/warbg.png"
        
        base_img = Image.open(bg_path).convert("RGBA").resize((1920, 1080))
        draw = ImageDraw.Draw(base_img)

        try:
            font_big = ImageFont.truetype(font_path, 40) 
            font_time = ImageFont.truetype(font_path, 90) 
        except:
            font_big = font_time = ImageFont.load_default()

        draw_text_with_shadow(draw, (480, 200), guild_name, font_big, "white", "black", anchor="mm")
        if guild_icon_bytes:
            try:
                icon_img = Image.open(io.BytesIO(guild_icon_bytes)).convert("RGBA")
                icon_img = icon_img.resize((400, 400))
                base_img.paste(icon_img, (280, 350), icon_img)
            except: pass

        draw_text_with_shadow(draw, (1440, 200), enemy_name, font_big, "white", "black", anchor="mm")
        if enemy_icon_bytes:
            try:
                enemy_img = Image.open(io.BytesIO(enemy_icon_bytes)).convert("RGBA")
                enemy_img = enemy_img.resize((400, 400))
                base_img.paste(enemy_img, (1240, 350), enemy_img)
            except: pass

        draw_text_with_shadow(draw, (960, 540), time_str, font_time, "yellow", "black", anchor="mm")

        with io.BytesIO() as image_binary:
            base_img.save(image_binary, 'PNG')
            image_binary.seek(0)
            return image_binary.read(), None

    except Exception as e:
        traceback.print_exc()
        return None, f"❌ Lỗi War Image: {e}"

# --- 6. PING TASK (DB & CACHE UPDATE) ---
async def schedule_war_ping(channel, delay_seconds, mentions, war_time_str, server_id):
    try:
        if delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
            
        ping_msg = f"📢 **WAR STARTED!** ({war_time_str})\nGet ready fighters!\n{mentions}"
        try:
            await channel.send(ping_msg)
        except: pass
        
        if server_id in active_ping_tasks:
            del active_ping_tasks[server_id]
            
        # Xóa khỏi Cache
        if server_id in active_wars_cache:
            del active_wars_cache[server_id]

        # Xóa khỏi DB
        await wars_col.delete_one({"_id": str(server_id)})
            
    except asyncio.CancelledError:
        pass
    except Exception as e:
        print(f"Ping error: {e}")

def calculate_war_datetime(day_choice: str, time_str: str):
    now = datetime.now(VN_TZ)
    target_date = now.date()
    d = day_choice.lower()
    
    if d == "tomorrow" or d == "tmrw":
        target_date += timedelta(days=1)
    elif d == "next week":
        target_date += timedelta(days=7)
    elif d in ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]:
        weekdays = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        target_weekday_index = weekdays.index(d)
        current_weekday_index = now.weekday()
        days_ahead = target_weekday_index - current_weekday_index
        if days_ahead <= 0: days_ahead += 7
        target_date += timedelta(days=days_ahead)
    
    try:
        t_struct = datetime.strptime(time_str, "%H:%M").time()
        final_dt = datetime.combine(target_date, t_struct).replace(tzinfo=VN_TZ)
        if d == "today" and final_dt < now:
             final_dt += timedelta(days=1)
        return final_dt
    except ValueError:
        return None

# --- 7. BOT EVENTS (LOAD CONFIG & WAR CACHE) ---

@bot.event
async def on_ready():
    global RANK_ADMIN_ROLES, WAR_ADMIN_ROLES, active_wars_cache
    print(f'Bot Online: {bot.user}')
    
    # 1. Load Config Role
    config = await config_col.find_one({"_id": "main_config"})
    if config:
        RANK_ADMIN_ROLES = config.get("rank_roles", DEFAULT_RANK_ROLES)
        WAR_ADMIN_ROLES = config.get("war_roles", DEFAULT_WAR_ROLES)
        print(f"✅ Config loaded.")
    else:
        await config_col.insert_one({
            "_id": "main_config",
            "rank_roles": DEFAULT_RANK_ROLES,
            "war_roles": DEFAULT_WAR_ROLES
        })
        RANK_ADMIN_ROLES = DEFAULT_RANK_ROLES
        WAR_ADMIN_ROLES = DEFAULT_WAR_ROLES
        print(f"⚠️ Created default config.")

    # 2. LOAD WAR CACHE (FIX AUTOCOMPLETE DELAY)
    active_wars_cache = {} # Reset cache
    print("⏳ Loading Active Wars into Cache...")
    async for war in wars_col.find({}):
        active_wars_cache[war["_id"]] = war
    print(f"✅ Cache Loaded: {len(active_wars_cache)} active wars.")

    # 3. Sync Command
    print('⏳ Syncing commands...')
    try:
        await bot.tree.sync()
        print('✅ Commands synced successfully!')
    except Exception as e:
        print(f'❌ Failed to sync commands: {e}')

@bot.command()
async def sync(ctx):
    if ctx.author.id != ADMIN_USER_ID: return
    await ctx.send("⏳ Syncing...")
    try:
        await bot.tree.sync()
        await ctx.send("✅ Global Sync Done!")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command()
async def clear_slash(ctx):
    if ctx.author.id != ADMIN_USER_ID: return
    bot.tree.clear_commands(guild=ctx.guild)
    await bot.tree.sync(guild=ctx.guild)
    await ctx.send("🗑️ Cleared.")

# --- 8. LỆNH QUẢN LÝ QUYỀN ---

@bot.tree.command(name="add_war_manager", description="Add a role that can use War commands")
@app_commands.describe(role="Select the role")
async def add_war_manager(interaction: discord.Interaction, role: discord.Role):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ Only Administrators can use this command.", ephemeral=True)

    success = await update_role_config("war", role.id)
    if success:
        await interaction.response.send_message(f"✅ Added {role.mention} to **War Managers**.")
    else:
        await interaction.response.send_message(f"ℹ️ {role.mention} is already a War Manager.", ephemeral=True)

@bot.tree.command(name="add_rank_manager", description="Add a role that can use Rank commands")
@app_commands.describe(role="Select the role")
async def add_rank_manager(interaction: discord.Interaction, role: discord.Role):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ Only Administrators can use this command.", ephemeral=True)

    success = await update_role_config("rank", role.id)
    if success:
        await interaction.response.send_message(f"✅ Added {role.mention} to **Rank Managers**.")
    else:
        await interaction.response.send_message(f"ℹ️ {role.mention} is already a Rank Manager.", ephemeral=True)

# --- 9. LỆNH NGƯỜI DÙNG ---

@bot.tree.command(name="mystats", description="View stats")
async def mystats(interaction: discord.Interaction, user: discord.Member = None, username: str = None):
    await interaction.response.defer()
    try:
        target = user or interaction.user
        user_id = str(target.id)
        guild_name = interaction.guild.name if interaction.guild else "DM"
        roblox_name = username if username else target.display_name
        
        avatar_bytes = await get_roblox_avatar(roblox_name)
        
        user_doc = await users_col.find_one({"_id": user_id})
        user_stats = user_doc if user_doc else {}
        
        final_stats = {stat: user_stats.get(stat, "F") for stat in LIST_STATS}
        final_stats["feat"] = user_stats.get("feat", "")
        
        server_war_info = {}

        img_data, error_msg = await bot.loop.run_in_executor(None, generate_stats_card, target.name, roblox_name, guild_name, final_stats, avatar_bytes, server_war_info)
        
        if img_data: 
            await interaction.followup.send(content=f"Stats for {target.mention} ({roblox_name})", file=discord.File(io.BytesIO(img_data), filename="stats.png"))
        else: 
            await interaction.followup.send(f"❌ {error_msg}")
    except Exception as e:
        print(f"Error in mystats: {e}")
        await interaction.followup.send(f"❌ An error occurred: {e}")

@bot.tree.command(name="setfeat", description="Set Feat")
@app_commands.describe(user="Select User", feat="Feat Text")
async def setfeat(interaction: discord.Interaction, user: discord.Member, feat: str):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    await users_col.update_one(
        {"_id": str(user.id)}, 
        {"$set": {"feat": feat}}, 
        upsert=True
    )
    
    await interaction.response.send_message(f"✅ Set feat for {user.mention}: **{feat}**")

@bot.tree.command(name="setwar", description="Set War Info with Day Selection")
@app_commands.describe(enemy_logo="Upload Enemy Clan Logo")
@app_commands.choices(day=[
    app_commands.Choice(name="Today", value="Today"),
    app_commands.Choice(name="Tomorrow", value="Tomorrow"),
    app_commands.Choice(name="Monday", value="Monday"),
    app_commands.Choice(name="Tuesday", value="Tuesday"),
    app_commands.Choice(name="Wednesday", value="Wednesday"),
    app_commands.Choice(name="Thursday", value="Thursday"),
    app_commands.Choice(name="Friday", value="Friday"),
    app_commands.Choice(name="Saturday", value="Saturday"),
    app_commands.Choice(name="Sunday", value="Sunday"),
    app_commands.Choice(name="Next Week", value="Next Week")
])
async def setwar(interaction: discord.Interaction, day: app_commands.Choice[str], time: str, enemy: str, enemy_logo: discord.Attachment, m1: discord.Member = None, m2: discord.Member = None, m3: discord.Member = None, m4: discord.Member = None, m5: discord.Member = None):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    await interaction.response.defer()

    server_id = str(interaction.guild_id)
    if server_id in active_ping_tasks:
        active_ping_tasks[server_id].cancel()

    members = [m for m in [m1, m2, m3, m4, m5] if m is not None]
    lineup_names = [m.display_name for m in members]
    lineup_ids = [m.id for m in members]
    
    mentions_str = " ".join([m.mention for m in members])

    target_dt = calculate_war_datetime(day.value, time)
    if not target_dt:
        return await interaction.followup.send("❌ Invalid time (HH:MM).")

    now = datetime.now(VN_TZ)
    delay = (target_dt - now).total_seconds()
    display_vn = target_dt.strftime("%A %H:%M")
    
    guild_name = interaction.guild.name
    guild_icon_bytes = None
    if interaction.guild.icon:
        try:
            guild_icon_bytes = await interaction.guild.icon.read()
        except: pass
    
    enemy_icon_bytes = None
    try:
        enemy_icon_bytes = await enemy_logo.read()
    except: pass

    img_data, error = await bot.loop.run_in_executor(None, generate_war_card, guild_name, guild_icon_bytes, enemy, enemy_icon_bytes, time)

    war_data = {
        "time": time, 
        "display_time": display_vn, 
        "enemy": enemy,
        "lineup_names": lineup_names,
        "lineup_ids": lineup_ids
    }
    
    # 1. Update Cache NGAY LẬP TỨC
    active_wars_cache[server_id] = war_data
    
    # 2. Update DB
    await wars_col.update_one(
        {"_id": server_id}, 
        {"$set": war_data}, 
        upsert=True
    )
    
    msg = f"✅ **WAR SET!**\n🆚 {enemy}\n🕒 {display_vn} (VN)\n📋 Lineup: {mentions_str}\n*Ping in {int(delay/60)}m*"
    
    if img_data:
        await interaction.followup.send(content=msg, file=discord.File(io.BytesIO(img_data), filename="war_card.png"))
    else:
        await interaction.followup.send(f"{msg}\n(⚠️ Image Error: {error})")

    if delay > 0:
        task = bot.loop.create_task(schedule_war_ping(interaction.channel, delay, mentions_str, display_vn, server_id))
        active_ping_tasks[server_id] = task

# --- FIX AUTOCOMPLETE (DÙNG CACHE) ---
async def results_autocomplete(interaction: discord.Interaction, current: str):
    server_id = str(interaction.guild_id)
    # Tìm trực tiếp từ Cache (Siêu nhanh)
    if server_id in active_wars_cache:
        enemy_name = active_wars_cache[server_id].get('enemy', 'Unknown')
        choice_label = f"Result vs: {enemy_name}"
        return [app_commands.Choice(name=choice_label, value=server_id)]
    return []

@bot.tree.command(name="results", description="Post Match Results & Stop War")
@app_commands.describe(score="e.g. 5-0 to FAS", mvps="Mention the MVPs", image="Match Result Screenshot")
@app_commands.autocomplete(enemy=results_autocomplete)
async def results(interaction: discord.Interaction, enemy: str, score: str, mvps: str, image: discord.Attachment = None):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    server_id = str(interaction.guild_id)
    
    # Ưu tiên lấy từ cache
    war = active_wars_cache.get(server_id)
    
    # Nếu cache không có (trường hợp hiếm), thử DB
    if not war:
        war = await wars_col.find_one({"_id": server_id})

    valid_war = False
    if enemy == server_id and war:
        valid_war = True
    elif war:
        active_enemy = war.get('enemy', '').strip().lower()
        input_enemy = enemy.strip().lower()
        if active_enemy == input_enemy:
            valid_war = True

    if not valid_war:
        if war:
             current_enemy = war.get('enemy')
             return await interaction.response.send_message(f"❌ Invalid selection. Active war is against **{current_enemy}**. Please select it from the list or type exactly **{current_enemy}**.", ephemeral=True)
        else:
             return await interaction.response.send_message("❌ No active war found in this server.", ephemeral=True)

    enemy_name = war.get("enemy", "Unknown")
    guild_name = interaction.guild.name

    if server_id in active_ping_tasks:
        active_ping_tasks[server_id].cancel()
        del active_ping_tasks[server_id]

    # Xóa Cache và DB
    if server_id in active_wars_cache:
        del active_wars_cache[server_id]
    await wars_col.delete_one({"_id": server_id})

    content = f"# {guild_name} VS {enemy_name}\n{score}\nMVP {mvps}"

    if image:
        try:
            file = await image.to_file()
            await interaction.response.send_message(content=content, file=file)
        except:
            await interaction.response.send_message(content=content + "\n*(Image upload failed)*")
    else:
        await interaction.response.send_message(content=content)

async def cancelwar_autocomplete(interaction: discord.Interaction, current: str):
    server_id = str(interaction.guild_id)
    # Dùng Cache
    if server_id in active_wars_cache:
        enemy_name = active_wars_cache[server_id].get('enemy', 'Unknown')
        return [app_commands.Choice(name=f"Cancel War: {enemy_name}", value=server_id)]
    return []

@bot.tree.command(name="cancelwar", description="Cancel active war")
@app_commands.autocomplete(confirm=cancelwar_autocomplete)
async def cancelwar(interaction: discord.Interaction, confirm: str):
    has_role = any(r.id in WAR_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator):
        return await interaction.response.send_message("❌ No permission.", ephemeral=True)

    server_id = str(interaction.guild_id)
    
    if confirm != server_id: return await interaction.response.send_message("❌ Invalid.", ephemeral=True)

    # Ưu tiên cache
    war = active_wars_cache.get(server_id)
    if not war:
        war = await wars_col.find_one({"_id": server_id})

    if war:
        enemy = war.get("enemy", "Unknown")
        
        # Clean Cache & DB
        if server_id in active_wars_cache:
            del active_wars_cache[server_id]
        await wars_col.delete_one({"_id": server_id})
        
        if server_id in active_ping_tasks:
            active_ping_tasks[server_id].cancel()
            del active_ping_tasks[server_id]
        
        await interaction.response.send_message(f"✅ Cancelled war against **{enemy}**.")
    else:
        await interaction.response.send_message("❌ No active war found.", ephemeral=True)

async def rank_autocomplete(interaction: discord.Interaction, current: str):
    ranks = list(RANK_COLORS.keys())
    return [
        app_commands.Choice(name=r, value=r)
        for r in ranks if current.lower() in r.lower()
    ][:25]

@bot.tree.command(name="setrank", description="Set Rank")
@app_commands.choices(stat=[app_commands.Choice(name=s, value=s) for s in LIST_STATS])
@app_commands.autocomplete(rank=rank_autocomplete)
async def setrank(interaction: discord.Interaction, user: discord.Member, stat: app_commands.Choice[str], rank: str):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator): return await interaction.response.send_message("❌ No.", ephemeral=True)
    
    if rank not in RANK_COLORS:
        if f"Rank {rank}" in RANK_COLORS:
             rank = f"Rank {rank}"
        elif rank.replace("Rank ", "") in RANK_COLORS:
             rank = rank.replace("Rank ", "")
        else:
             return await interaction.response.send_message(f"❌ Invalid rank.", ephemeral=True)

    await users_col.update_one(
        {"_id": str(user.id)}, 
        {"$set": {stat.value: rank}}, 
        upsert=True
    )
    await interaction.response.send_message(f"✅ Set {stat.value} -> {rank}")

@bot.tree.command(name="resetrank", description="Reset")
async def resetrank(interaction: discord.Interaction, user: discord.Member):
    has_role = any(r.id in RANK_ADMIN_ROLES for r in interaction.user.roles)
    if not (has_role or interaction.user.guild_permissions.administrator): return await interaction.response.send_message("❌ No.", ephemeral=True)
    
    result = await users_col.delete_one({"_id": str(user.id)})
    if result.deleted_count > 0:
        await interaction.response.send_message(f"✅ Reset.")
    else:
        await interaction.response.send_message("ℹ️ Clean.")

if TOKEN:
    bot.run(TOKEN)