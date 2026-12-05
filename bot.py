import os
import re
import asyncio
import logging
import json
import time
import io
import textwrap
import ast
import datetime
from threading import Thread
from flask import Flask
import discord
from discord.ui import Modal, TextInput, View, Button
from discord.ext import commands
from dotenv import load_dotenv
from e2b_code_interpreter import Sandbox
from google import genai
from supabase import create_client, Client

# Load local .env if present (Render will use its own Environment Variables)
load_dotenv()
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
E2B_API_KEY = os.getenv("E2B_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

# --- CONFIGURE YOUR DEFAULT FALLBACK LOG CHANNEL ID HERE ---
LOG_CHANNEL_ID = 1566318931864715395

# --- LANGUAGE CONFIGURATION ---
LANG_CONFIG = {
    "python": {"ext": ".py", "fence": "python", "label": "Python"},
    "javascript": {"ext": ".js", "fence": "javascript", "label": "JavaScript"},
    "c": {"ext": ".c", "fence": "c", "label": "C"},
    "cpp": {"ext": ".cpp", "fence": "cpp", "label": "C++"},
    "bash": {"ext": ".sh", "fence": "bash", "label": "Bash"},
    "sql": {"ext": ".sql", "fence": "sql", "label": "SQL (SQLite)"},
}

def normalize_language(lang: str) -> str:
    if not lang:
        return "python"
    cleaned = lang.strip().lower()
    aliases = {
        "py": "python",
        "python3": "python",
        "js": "javascript",
        "node": "javascript",
        "c++": "cpp",
        "sh": "bash",
        "shell": "bash",
        "sqlite": "sql",
    }
    resolved = aliases.get(cleaned, cleaned)
    return resolved if resolved in LANG_CONFIG else "python"

# --- SUPABASE CLIENT & PER-GUILD CONFIG CACHE ---
try:
    supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY) if (SUPABASE_URL and SUPABASE_KEY) else None
except Exception as e:
    print(f"⚠️ Warning: Supabase Client initialization failed: {e}")
    supabase = None

_guild_cache = {}
_CACHE_TTL = 30  # seconds

def get_guild_config(guild_id: int = None) -> dict:
    defaults = {
        "guild_id": str(guild_id) if guild_id else "",
        "log_channel_id": str(LOG_CHANNEL_ID) if LOG_CHANNEL_ID else None,
        "hsin_chat_enabled": True,
        "public_share_enabled": True,
        "default_language": "python",
    }
    if not supabase or not guild_id:
        return defaults

    now = time.time()
    cached = _guild_cache.get(guild_id)
    if cached and (now - cached["ts"]) < _CACHE_TTL:
        return cached["data"]

    try:
        res = supabase.table("guild_settings").select("*").eq("guild_id", str(guild_id)).execute()
        if res.data:
            row = res.data[0]
            merged = {
                **defaults,
                **row,
                "log_channel_id": row.get("log_channel_id") or defaults["log_channel_id"],
                "hsin_chat_enabled": row.get("hsin_chat_enabled", True) is not False,
                "public_share_enabled": row.get("public_share_enabled", True) is not False,
                "default_language": normalize_language(row.get("default_language", "python")),
            }
            _guild_cache[guild_id] = {"ts": now, "data": merged}
            return merged
    except Exception as e:
        print(f"⚠️ Supabase guild_settings fetch error: {e}")

    _guild_cache[guild_id] = {"ts": now, "data": defaults}
    return defaults

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Xompiler — Server Dashboard</title>
  <style>
    :root {
      --bg: #0c0f17;
      --panel: #141926;
      --panel-2: #1b2234;
      --border: #28324a;
      --text: #eef2ff;
      --muted: #94a3b8;
      --accent: #6366f1;
      --accent-hover: #4f46e5;
      --ok: #22c55e;
      --warn: #f59e0b;
      --err: #ef4444;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      padding: 28px 18px;
    }
    .container { max-width: 780px; margin: 0 auto; }
    .header {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 22px;
    }
    .badge {
      background: rgba(99, 102, 241, 0.16);
      color: #a5b4fc;
      border: 1px solid rgba(99, 102, 241, 0.35);
      padding: 4px 10px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
    }
    h1 { font-size: 22px; font-weight: 700; }
    .subtitle { color: var(--muted); font-size: 13px; margin-top: 4px; }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 20px;
      margin-bottom: 18px;
    }
    .card-title { font-size: 15px; font-weight: 600; margin-bottom: 14px; }
    .grid-2 {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      gap: 14px;
    }
    label { display: block; font-size: 13px; color: var(--muted); margin-bottom: 6px; }
    input, select {
      width: 100%;
      background: var(--panel-2);
      border: 1px solid var(--border);
      color: var(--text);
      padding: 10px 12px;
      border-radius: 10px;
      font-size: 14px;
      outline: none;
    }
    input:focus, select:focus { border-color: var(--accent); }
    .toggle-row {
      display: flex;
      justify-content: space-between;
      align-items: center;
      background: var(--panel-2);
      border: 1px solid var(--border);
      padding: 12px 14px;
      border-radius: 10px;
      margin-top: 12px;
    }
    .toggle-label strong { display: block; font-size: 14px; }
    .toggle-label span { display: block; font-size: 12px; color: var(--muted); }
    input[type="checkbox"] {
      width: 18px;
      height: 18px;
      accent-color: var(--accent);
      cursor: pointer;
    }
    .actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 18px; }
    button {
      border: none;
      border-radius: 10px;
      padding: 10px 16px;
      font-size: 14px;
      font-weight: 600;
      cursor: pointer;
      transition: 0.15s ease;
    }
    .btn-primary { background: var(--accent); color: white; }
    .btn-primary:hover { background: var(--accent-hover); }
    .btn-secondary {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
    }
    .status { margin-top: 14px; font-size: 13px; min-height: 20px; color: var(--muted); }
    .status.ok { color: var(--ok); }
    .status.err { color: var(--err); }
    .status.warn { color: var(--warn); }
    .servers-list { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
    .chip {
      background: var(--panel-2);
      border: 1px solid var(--border);
      padding: 6px 10px;
      border-radius: 8px;
      font-size: 12px;
      cursor: pointer;
    }
    .chip:hover { border-color: var(--accent); }
  </style>
</head>
<body>
  <div class="container">
    <div class="header">
      <div>
        <h1>⚡ Xompiler Dashboard</h1>
        <div class="subtitle">Configure per-server execution, logging, and Hsin chat in Supabase</div>
      </div>
      <span class="badge">Xompiler Config</span>
    </div>

    <div class="card">
      <div class="card-title">1. Supabase Connection</div>
      <div class="grid-2">
        <div>
          <label for="sbUrl">Supabase Project URL</label>
          <input id="sbUrl" type="text" placeholder="https://xxxx.supabase.co" />
        </div>
        <div>
          <label for="sbKey">Supabase Key</label>
          <input id="sbKey" type="password" placeholder="Paste key..." />
        </div>
      </div>
      <div class="actions">
        <button class="btn-secondary" id="connectBtn">Load Configured Servers</button>
      </div>
      <div id="serversList" class="servers-list"></div>
    </div>

    <div class="card">
      <div class="card-title">2. Server Settings (guild_settings)</div>
      <div class="grid-2">
        <div>
          <label for="guildId">Discord Server (Guild) ID</label>
          <input id="guildId" type="text" placeholder="1555987168470499370" />
        </div>
        <div>
          <label for="guildName">Server Name (Optional)</label>
          <input id="guildName" type="text" placeholder="My Dev Server" />
        </div>
        <div>
          <label for="logChannelId">Private Audit Log Channel ID</label>
          <input id="logChannelId" type="text" placeholder="1566318931864715395" />
        </div>
        <div>
          <label for="defaultLang">Default Codebox Language</label>
          <select id="defaultLang">
            <option value="python">Python</option>
            <option value="javascript">JavaScript</option>
            <option value="c">C</option>
            <option value="cpp">C++</option>
            <option value="bash">Bash</option>
            <option value="sql">SQL (SQLite)</option>
          </select>
        </div>
      </div>

      <div class="toggle-row">
        <div class="toggle-label">
          <strong>🦊 Hsin (/chat & Replies)</strong>
          <span>Allow Hsin the Moon Fox to respond in this server</span>
        </div>
        <input id="hsinEnabled" type="checkbox" checked />
      </div>

      <div class="toggle-row">
        <div class="toggle-label">
          <strong>🌍 Share Publicly Button</strong>
          <span>Allow users to post private execution output publicly</span>
        </div>
        <input id="shareEnabled" type="checkbox" checked />
      </div>

      <div class="actions">
        <button class="btn-primary" id="saveBtn">Save Server Settings</button>
        <button class="btn-secondary" id="loadOneBtn">Load Guild</button>
      </div>
      <div id="statusMsg" class="status"></div>
    </div>
  </div>

  <script type="module">
    import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

    const sbUrlInput = document.getElementById("sbUrl");
    const sbKeyInput = document.getElementById("sbKey");
    const guildIdInput = document.getElementById("guildId");
    const guildNameInput = document.getElementById("guildName");
    const logChannelInput = document.getElementById("logChannelId");
    const defaultLangSelect = document.getElementById("defaultLang");
    const hsinEnabledCheck = document.getElementById("hsinEnabled");
    const shareEnabledCheck = document.getElementById("shareEnabled");
    const statusMsg = document.getElementById("statusMsg");
    const serversList = document.getElementById("serversList");

    sbUrlInput.value = localStorage.getItem("xompiler_sb_url") || "";
    sbKeyInput.value = localStorage.getItem("xompiler_sb_key") || "";

    function setStatus(msg, cls = "") {
      statusMsg.textContent = msg;
      statusMsg.className = `status ${cls}`;
    }

    function getClient() {
      const url = sbUrlInput.value.trim();
      const key = sbKeyInput.value.trim();
      if (!url || !key) {
        setStatus("Enter both Supabase Project URL and Key first.", "err");
        return null;
      }
      localStorage.setItem("xompiler_sb_url", url);
      localStorage.setItem("xompiler_sb_key", key);
      return createClient(url, key);
    }

    function populateForm(row) {
      guildIdInput.value = row.guild_id || "";
      guildNameInput.value = row.guild_name || "";
      logChannelInput.value = row.log_channel_id || "";
      defaultLangSelect.value = row.default_language || "python";
      hsinEnabledCheck.checked = row.hsin_chat_enabled !== false;
      shareEnabledCheck.checked = row.public_share_enabled !== false;
    }

    async function loadServers() {
      const client = getClient();
      if (!client) return;
      setStatus("Loading servers from Supabase...", "warn");

      const { data, error } = await client
        .from("guild_settings")
        .select("*")
        .order("updated_at", { ascending: false });

      if (error) {
        setStatus(`Error: ${error.message}`, "err");
        return;
      }

      serversList.innerHTML = "";
      if (!data || data.length === 0) {
        setStatus("Connected. No saved server configs yet—fill out Guild ID and click Save.", "ok");
        return;
      }

      data.forEach((row) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "chip";
        chip.textContent = row.guild_name ? `${row.guild_name} (${row.guild_id})` : row.guild_id;
        chip.onclick = () => {
          populateForm(row);
          setStatus(`Loaded settings for ${row.guild_id}`, "ok");
        };
        serversList.appendChild(chip);
      });

      populateForm(data[0]);
      setStatus(`Loaded ${data.length} server config(s).`, "ok");
    }

    async function loadSingleGuild() {
      const client = getClient();
      const gid = guildIdInput.value.trim();
      if (!client || !gid) {
        setStatus("Enter a Guild ID to load.", "err");
        return;
      }

      const { data, error } = await client
        .from("guild_settings")
        .select("*")
        .eq("guild_id", gid)
        .maybeSingle();

      if (error) {
        setStatus(`Error: ${error.message}`, "err");
        return;
      }
      if (!data) {
        setStatus("No row found for that Guild ID yet. Saving will create it.", "warn");
        return;
      }

      populateForm(data);
      setStatus(`Loaded settings for Guild ${gid}.`, "ok");
    }

    async function saveSettings() {
      const client = getClient();
      const gid = guildIdInput.value.trim();
      if (!client || !gid) {
        setStatus("Guild ID is required.", "err");
        return;
      }

      setStatus("Saving settings to Supabase...", "warn");
      const payload = {
        guild_id: gid,
        guild_name: guildNameInput.value.trim() || null,
        log_channel_id: logChannelInput.value.trim() || null,
        default_language: defaultLangSelect.value,
        hsin_chat_enabled: hsinEnabledCheck.checked,
        public_share_enabled: shareEnabledCheck.checked,
        updated_at: new Date().toISOString(),
      };

      const { error } = await client
        .from("guild_settings")
        .upsert(payload, { onConflict: "guild_id" });

      if (error) {
        setStatus(`Save failed: ${error.message}`, "err");
        return;
      }

      setStatus(`Saved settings for Guild ${gid}! Bot picks changes up within ~30s.`, "ok");
      loadServers();
    }

    document.getElementById("connectBtn").addEventListener("click", loadServers);
    document.getElementById("loadOneBtn").addEventListener("click", loadSingleGuild);
    document.getElementById("saveBtn").addEventListener("click", saveSettings);
  </script>
</body>
</html>
"""

# --- 1. KEEP-ALIVE & DASHBOARD WEB SERVER FOR RENDER ---
app = Flask(__name__)

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

@app.route('/', methods=['GET', 'HEAD'])
def home():
    return "Xompiler AI Bot is Online and Healthy!", 200

@app.route('/dashboard', methods=['GET'])
def dashboard():
    return DASHBOARD_HTML, 200

def run_web():
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False)

def keep_alive():
    t = Thread(target=run_web, daemon=True)
    t.start()

# --- 2. INITIALIZE CLIENTS & FAIL-SAFE SETUP ---
try:
    ai_client = genai.Client(api_key=GEMINI_API_KEY)
except Exception as e:
    print(f"⚠️ Warning: Gemini Client initialization failed: {e}")
    ai_client = None

intents = discord.Intents.default()
intents.members = True
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Your specific Server Guild ID for instant slash command sync
MY_GUILD_ID = discord.Object(id=1555987168470499370)

# --- SNIPPET STORAGE UTILITIES ---
SNIPPET_FILE = "snippets.json"

def load_snippets():
    if not os.path.exists(SNIPPET_FILE):
        return {}
    try:
        with open(SNIPPET_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_snippets_to_disk(data):
    try:
        with open(SNIPPET_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print(f"Error saving snippets: {e}")

# --- ROBUST GEMINI CALLER ---
def ask_gemini(prompt_text: str) -> str:
    if not ai_client:
        return "AI features are currently unavailable (Missing API Key or Client Init Error)."

    models_to_try = ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
    last_error = None

    for model_name in models_to_try:
        try:
            response = ai_client.models.generate_content(
                model=model_name,
                contents=prompt_text
            )
            if response and response.text:
                return response.text
        except Exception as e:
            last_error = e
            continue

    return f"AI Error: Unable to generate response. Details: {str(last_error)}"

# --- HSIN (MOON FOX) CHAT HELPER ---
HSIN_SYSTEM_PROMPT = (
    "You are Hsin, the Moon Fox from Wuthering Waves, inside the Xompiler Discord bot. "
    "Personality: playfully flirty, teasing, charming, and confident—a clever fox spirit who loves making mortals blush. "
    "Keep every reply VERY short and snappy: 1 to 2 sentences max for normal chat. "
    "Never write long paragraphs unless the user explicitly asks for code help. "
    "Use subtle teasing compliments and lunar/fox charm naturally."
)

def ask_hsin(user_name: str, message: str, previous_context: str = None) -> str:
    if not ai_client:
        return "🌙 The moonlight is clouded right now... (AI client unavailable)."
    try:
        prompt = f"User ({user_name}) says: {message}"
        if previous_context:
            prompt = f"Your previous message was:\n{previous_context}\n\nUser ({user_name}) replied: {message}"

        response = ai_client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=genai.types.GenerateContentConfig(
                system_instruction=HSIN_SYSTEM_PROMPT,
                temperature=0.9
            )
        )
        return response.text.strip() if response and response.text else "🌙 *tilts head*... Say that again?"
    except Exception as e:
        return f"🌙 Something disrupted the resonance: `{str(e)}`"

# --- AUTO-REPLY WHEN SOMEONE REPLIES TO HSIN ---
@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    if message.reference and message.reference.message_id:
        try:
            replied_msg = message.reference.resolved
            if not isinstance(replied_msg, discord.Message):
                replied_msg = await message.channel.fetch_message(message.reference.message_id)

            if replied_msg.author.id == bot.user.id and "🦊 **Hsin:**" in replied_msg.content:
                cfg = get_guild_config(message.guild.id if message.guild else None)
                if not cfg.get("hsin_chat_enabled", True):
                    await message.reply("🌙 Hsin replies are turned off in this server's dashboard.", mention_author=False)
                else:
                    async with message.channel.typing():
                        reply = await asyncio.to_thread(
                            lambda: ask_hsin(message.author.name, message.content, replied_msg.content)
                        )
                        formatted_reply = f"🦊 **Hsin:**\n{reply}"
                        if len(formatted_reply) > 1980:
                            formatted_reply = formatted_reply[:1980] + "..."
                        await message.reply(formatted_reply, mention_author=False)
        except Exception as e:
            print(f"⚠️ Hsin reply handler error: {e}")

    await bot.process_commands(message)

# --- STRICT CONTENT SAFETY CLASSIFIER ---
def classify_content_safety(text_content: str) -> str:
    lower_text = text_content.lower()

    sexual_words = ["sex", "nsfw", "porn", "nude", "dick", "pussy"]
    abuse_words = ["fuck", "motherfucker", "shit", "bitch", "cunt", "asshole", "kill", "die"]

    for word in sexual_words:
        if re.search(rf"\b{re.escape(word)}\b", lower_text):
            return "[SEXUAL/NSFW]"

    for word in abuse_words:
        if re.search(rf"\b{re.escape(word)}\b", lower_text):
            return "[ABUSE/HARASSMENT]"

    if not ai_client:
        return "[SAFE]"

    try:
        response = ai_client.models.generate_content(
            model="gemini-3.5-flash",
            contents=(
                "You are an extremely strict content moderation filter for a code compiler log. "
                "Scan the text below for ANY inappropriate words, profanity, vulgarity, sexual terms, hate speech, or abuse. "
                "If the text contains ANY inappropriate language, slang, or profanity, you MUST flag it as [SEXUAL/NSFW] or [ABUSE/HARASSMENT]. "
                "Return ONLY the tag in brackets: [SAFE], [ABUSE/HARASSMENT], [VIOLENCE/THREAT], or [SEXUAL/NSFW].\n\n"
                f"Content to analyze:\n{text_content[:1000]}"
            )
        )
        return response.text.strip() if response and response.text else "[SAFE]"
    except Exception as e:
        print(f"⚠️ Gemini classifier error: {e}")
        return "[SAFE]"

# --- MODERATION ACTION BUTTON VIEW ---
class ModerationActionView(View):
    def __init__(self, member: discord.Member):
        super().__init__(timeout=None)
        self.member = member

    @discord.ui.button(label="⚠️ Warn", style=discord.ButtonStyle.secondary, custom_id="mod_warn")
    async def warn_button(self, interaction: discord.Interaction, button: Button):
        if not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message("❌ You do not have permission to moderate members.", ephemeral=True)
            return
        try:
            await self.member.send("⚠️ You have received a warning from the server staff regarding inappropriate code compilation.")
            await interaction.response.send_message(f"✅ Warned **{self.member.name}** successfully.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"⚠️ Could not DM user, but warning registered: {e}", ephemeral=True)

    @discord.ui.button(label="👢 Kick", style=discord.ButtonStyle.danger, custom_id="mod_kick")
    async def kick_button(self, interaction: discord.Interaction, button: Button):
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("❌ You do not have permission to kick members.", ephemeral=True)
            return
        try:
            await self.member.kick(reason="Flagged content violation via Xompiler Audit log.")
            await interaction.response.send_message(f"👢 Kicked **{self.member.name}** from the server.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Failed to kick user (Check bot role hierarchy / permissions): {e}", ephemeral=True)

    @discord.ui.button(label="⏰ Timeout", style=discord.ButtonStyle.primary, custom_id="mod_timeout")
    async def timeout_button(self, interaction: discord.Interaction, button: Button):
        if not interaction.user.guild_permissions.moderate_members:
            await interaction.response.send_message("❌ You do not have permission to timeout members.", ephemeral=True)
            return
        try:
            duration = discord.utils.utcnow() + datetime.timedelta(minutes=10)
            await self.member.timeout(duration, reason="Inappropriate code/output generation.")
            await interaction.response.send_message(f"⏰ Timed out **{self.member.name}** for 10 minutes.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Failed to timeout user (Check bot role hierarchy / permissions): {e}", ephemeral=True)

    @discord.ui.button(label="🔨 Ban", style=discord.ButtonStyle.danger, custom_id="mod_ban")
    async def ban_button(self, interaction: discord.Interaction, button: Button):
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message("❌ You do not have permission to ban members.", ephemeral=True)
            return
        try:
            await self.member.ban(reason="Severe content safety policy violation via code compiler.")
            await interaction.response.send_message(f"🔨 Banned **{self.member.name}** from the server.", ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Failed to ban user (Check bot role hierarchy / permissions): {e}", ephemeral=True)

# --- INTERACTIVE TOOLBAR VIEW ---
class XompilerToolbarView(View):
    def __init__(
        self,
        response_text: str,
        plot_bytes: bytes = None,
        clean_code: str = "",
        author_name: str = "User",
        is_flagged: bool = False,
        language: str = "python",
        sandbox_files: dict = None,
        input_data: str = "",
        public_share_enabled: bool = True,
    ):
        super().__init__(timeout=None)
        self.response_text = response_text
        self.plot_bytes = plot_bytes
        self.clean_code = clean_code
        self.author_name = author_name
        self.is_flagged = is_flagged
        self.language = normalize_language(language)
        self.sandbox_files = dict(sandbox_files) if sandbox_files else {}
        self.input_data = input_data or ""
        self.public_share_enabled = public_share_enabled

        if self.is_flagged or not self.public_share_enabled:
            self.remove_item(self.share_button)

    @discord.ui.button(label="🌍 Share Publicly", style=discord.ButtonStyle.green, row=0, custom_id="xompiler_share")
    async def share_button(self, interaction: discord.Interaction, button: Button):
        try:
            button.disabled = True
            button.label = "Shared ✅"
            await interaction.response.edit_message(view=self)

            if self.plot_bytes:
                file_obj = discord.File(io.BytesIO(self.plot_bytes), filename="xompiler_plot.png")
                await interaction.channel.send(f"🔓 **Shared output by {self.author_name}:**\n{self.response_text}", file=file_obj)
            else:
                await interaction.channel.send(f"🔓 **Shared output by {self.author_name}:**\n{self.response_text}")
        except Exception as e:
            await interaction.followup.send(f"❌ Error sharing: {e}", ephemeral=True)

    @discord.ui.button(label="🤖 Fix with AI", style=discord.ButtonStyle.blurple, row=0, custom_id="xompiler_fix_ai")
    async def fix_ai_button(self, interaction: discord.Interaction, button: Button):
        await interaction.response.defer(ephemeral=True)
        try:
            msg = await interaction.followup.send(
                f"🤖 Xompiler AI is debugging your **{LANG_CONFIG[self.language]['label']}** code...",
                ephemeral=True,
                wait=True
            )

            fence = LANG_CONFIG[self.language]["fence"]
            label = LANG_CONFIG[self.language]["label"]
            prompt = (
                f"You are an expert {label} debugging assistant.\n"
                f"The following {label} code produced an error or failed execution:\n"
                f"```{fence}\n{self.clean_code}\n```\n\n"
                f"Execution Output / Error:\n```\n{self.response_text}\n```\n\n"
                f"Fix the bug or error in the code. Return ONLY the corrected {label} code inside a clean markdown code block (```{fence} ... ```) without any conversational explanation."
            )

            ai_response = await asyncio.to_thread(lambda: ask_gemini(prompt))

            if "AI Error:" in ai_response:
                fixed_code = "print('⚠️ Xompiler AI Error: Could not generate a fix.')" if self.language == "python" else "// ⚠️ Xompiler AI Error: Could not generate a fix."
            else:
                fixed_code = ai_response
                if f"```{fence}" in ai_response:
                    parts = ai_response.split(f"```{fence}", 1)
                    fixed_code = parts[1].split("```", 1)[0].strip()
                elif "```" in ai_response:
                    parts = ai_response.split("```", 1)
                    fixed_code = parts[1].split("```", 1)[0].strip()

            await execute_and_render_code(
                interaction,
                fixed_code,
                self.sandbox_files,
                self.input_data,
                existing_msg=msg,
                language=self.language,
            )

        except Exception as e:
            try:
                await interaction.followup.send(f"❌ AI Fix Error: {e}", ephemeral=True)
            except Exception:
                pass

    @discord.ui.button(label="📥 Download File", style=discord.ButtonStyle.secondary, row=1, custom_id="xompiler_download")
    async def download_button(self, interaction: discord.Interaction, button: Button):
        try:
            ext = LANG_CONFIG[self.language]["ext"]
            filename = f"script{ext}"
            code_file = discord.File(io.BytesIO(self.clean_code.encode('utf-8')), filename=filename)
            await interaction.response.send_message(f"📥 Here is your downloadable `{filename}` file:", file=code_file, ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Error downloading file: {e}", ephemeral=True)

    @discord.ui.button(label="🔄 Re-run", style=discord.ButtonStyle.primary, row=1, custom_id="xompiler_rerun")
    async def rerun_button(self, interaction: discord.Interaction, button: Button):
        await interaction.response.defer(ephemeral=True)
        try:
            msg = await interaction.followup.send("🔄 Re-running your code snippet...", ephemeral=True, wait=True)
            await execute_and_render_code(
                interaction,
                self.clean_code,
                self.sandbox_files,
                self.input_data,
                existing_msg=msg,
                language=self.language,
            )
        except Exception:
            pass

    @discord.ui.button(label="🧹 Format Code", style=discord.ButtonStyle.secondary, row=1, custom_id="xompiler_format")
    async def format_button(self, interaction: discord.Interaction, button: Button):
        try:
            fence = LANG_CONFIG[self.language]["fence"]
            formatted = textwrap.dedent(self.clean_code).strip()
            formatted_box = f"🧹 **Formatted Clean Code ({LANG_CONFIG[self.language]['label']}):**\n```{fence}\n{formatted}\n```"
            if len(formatted_box) > 1950:
                formatted_box = formatted_box[:1950] + "\n...(truncated)"
            await interaction.response.send_message(formatted_box, ephemeral=True)
        except Exception as e:
            await interaction.response.send_message(f"❌ Formatting error: {e}", ephemeral=True)

# --- PRIVATE AUDIT LOG HELPER ---
async def send_execution_log(bot_instance, guild, user, code_text, stdin_text, result_text, exec_time, language="python"):
    combined_text = f"{code_text}\n{result_text}"
    safety_tag = classify_content_safety(combined_text)

    cfg = get_guild_config(guild.id if guild else None)
    raw_log_id = cfg.get("log_channel_id")
    try:
        target_log_channel_id = int(raw_log_id) if raw_log_id else LOG_CHANNEL_ID
    except ValueError:
        target_log_channel_id = LOG_CHANNEL_ID

    if not target_log_channel_id or target_log_channel_id == 0:
        return safety_tag

    try:
        channel = bot_instance.get_channel(target_log_channel_id)
        if not channel:
            try:
                channel = await bot_instance.fetch_channel(target_log_channel_id)
            except Exception as ch_err:
                print(f"⚠️ Could not fetch log channel {target_log_channel_id}: {ch_err}")
                return safety_tag

        member = user
        if guild and not isinstance(user, discord.Member):
            member = guild.get_member(user.id)
            if not member:
                try:
                    member = await guild.fetch_member(user.id)
                except Exception:
                    member = user

        alert_prefix = "🟢 **Status: Safe Execution**"
        is_flagged = any(flag in safety_tag for flag in ["ABUSE", "VIOLENCE", "THREAT", "SEXUAL"])
        if is_flagged:
            alert_prefix = "🚨 **FLAGGED CONTENT DETECTED!**"

        fence = LANG_CONFIG.get(language, LANG_CONFIG["python"])["fence"]
        log_content = (
            f"{alert_prefix}\n"
            f"🏷️ **Category Flag:** `{safety_tag}`\n"
            f"🌐 **Language:** `{language}`\n"
            f"👤 **User:** `{user.name}` (`{user.id}`)\n"
            f"⏱️ **Execution Time:** `{exec_time:.4f}s`\n"
            f"📥 **Stdin Inputs:** `{stdin_text if stdin_text else 'None'}`\n"
            f"💻 **Source Code:**\n```{fence}\n{code_text[:800]}\n```\n"
            f"📊 **Output / Result:**\n```ansi\n{result_text[:1000]}\n```"
        )

        mod_view = ModerationActionView(member) if isinstance(member, discord.Member) else None
        await channel.send(log_content, view=mod_view)

        return safety_tag
    except Exception as e:
        print(f"⚠️ Failed to send execution log: {e}")
        return safety_tag

@bot.event
async def on_ready():
    try:
        bot.tree.copy_global_to(guild=MY_GUILD_ID)
        await bot.tree.sync(guild=MY_GUILD_ID)
        print(f"✅ Logged in as {bot.user} & Slash Commands synced instantly to your server!")
    except Exception as e:
        print(f"⚠️ Failed to sync slash commands: {e}")

# --- PRE-FLIGHT SECURITY GUARDRAIL ---
def security_scan(code: str, language: str = "python"):
    lang = normalize_language(language)
    if lang == "python":
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return None

        forbidden_modules = {'subprocess', 'ctypes', 'multiprocessing'}
        forbidden_funcs = {'eval', 'exec'}

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in forbidden_modules:
                        return f"🔒 **Security Guardrail Violation:** Importing restricted module `{alias.name}` is blocked for safety."
            elif isinstance(node, ast.ImportFrom):
                if node.module in forbidden_modules:
                    return f"🔒 **Security Guardrail Violation:** Importing from restricted module `{node.module}` is blocked."
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in forbidden_funcs:
                    return f"🔒 **Security Guardrail Violation:** Use of built-in function `{node.func.id}()` is restricted."
    elif lang in ("c", "cpp"):
        blocked_c_patterns = [r"\bsystem\s*\(", r"\bpopen\s*\(", r"\bexec[lv][pe]?\s*\("]
        for pat in blocked_c_patterns:
            if re.search(pat, code):
                return "🔒 **Security Guardrail Violation:** Process/shell execution calls in C/C++ are blocked for safety."
    return None

# --- MULTI-FILE PROJECT PARSER ---
def parse_multi_file_code(raw_code: str, default_main: str = "main.py"):
    files = {}
    current_file = default_main
    current_lines = []

    for line in raw_code.splitlines():
        stripped = line.strip()
        if stripped.startswith("# file:") or stripped.startswith("# filename:"):
            if current_lines:
                files[current_file] = "\n".join(current_lines).strip()
                current_lines = []
            current_file = stripped.split(":", 1)[1].strip()
        else:
            current_lines.append(line)

    if current_lines or not files:
        files[current_file] = "\n".join(current_lines).strip()

    main_code = files.get(default_main, list(files.values())[0] if files else raw_code)
    sandbox_files = {fname: content for fname, content in files.items() if fname != default_main}

    return main_code, sandbox_files

# --- LANGUAGE RUNNER INSIDE E2B SANDBOX ---
def run_by_language(sandbox, language: str, code: str, input_data: str):
    lang = normalize_language(language)

    if lang == "javascript":
        return sandbox.run_code(code, language="javascript")

    if lang == "bash":
        return sandbox.run_code(code, language="bash")

    if lang in ("c", "cpp"):
        src_file = "main.c" if lang == "c" else "main.cpp"
        compiler = "gcc" if lang == "c" else "g++"
        sandbox.files.write(src_file, code)
        sandbox.files.write("stdin.txt", input_data or "")
        cmd = f"{compiler} {src_file} -O2 -o /tmp/prog && /tmp/prog < stdin.txt"
        return sandbox.run_code(cmd, language="bash")

    if lang == "sql":
        sandbox.files.write("query.sql", code)
        runner = (
            "import sqlite3\n"
            "conn = sqlite3.connect(':memory:')\n"
            "cur = conn.cursor()\n"
            "with open('query.sql', 'r', encoding='utf-8') as f:\n"
            "    sql = f.read()\n"
            "for stmt in [s.strip() for s in sql.split(';') if s.strip()]:\n"
            "    cur.execute(stmt)\n"
            "    if cur.description:\n"
            "        cols = [d[0] for d in cur.description]\n"
            "        print(' | '.join(cols))\n"
            "        for row in cur.fetchall():\n"
            "            print(' | '.join(str(x) for x in row))\n"
            "conn.commit()\n"
        )
        return sandbox.run_code(runner, language="python")

    return sandbox.run_code(code, language="python")

# --- CORE EXECUTION & MATPLOTLIB CAPTURE ENGINE ---
async def execute_and_render_code(
    interaction: discord.Interaction,
    raw_code: str,
    sandbox_files: dict,
    input_data: str,
    existing_msg: discord.WebhookMessage = None,
    language: str = "python",
):
    lang = normalize_language(language)
    security_error = security_scan(raw_code, lang)
    if security_error:
        if existing_msg:
            await existing_msg.edit(content=security_error)
        else:
            await interaction.followup.send(security_error, ephemeral=True)
        return

    default_main = f"main{LANG_CONFIG[lang]['ext']}"
    main_code, parsed_files = parse_multi_file_code(raw_code, default_main=default_main)
    merged_files = dict(sandbox_files or {})
    merged_files.update(parsed_files)

    code_to_run = main_code
    if lang == "python":
        matplotlib_wrapper = (
            "import sys\n"
            "try:\n"
            "    import matplotlib\n"
            "    matplotlib.use('Agg')\n"
            "    import matplotlib.pyplot as plt\n"
            "except ImportError:\n"
            "    pass\n\n"
        )

        if input_data or "input(" in main_code:
            main_code_with_input = (
                f"_inputs = {repr(input_data.splitlines())}\n"
                "_input_iter = iter(_inputs)\n"
                "def custom_input(prompt=''):\n"
                "    print(prompt, end='')\n"
                "    try:\n"
                "        return next(_input_iter)\n"
                "    except StopIteration:\n"
                "        return ''\n"
                "__builtins__.input = custom_input\n\n"
            ) + main_code
        else:
            main_code_with_input = main_code

        code_to_run = matplotlib_wrapper + main_code_with_input + (
            "\n\n# Xompiler Matplotlib Auto-Capture\n"
            "try:\n"
            "    import matplotlib.pyplot as plt\n"
            "    if plt.get_fignums():\n"
            "        plt.savefig('xompiler_plot.png', bbox_inches='tight', dpi=150)\n"
            "        plt.close('all')\n"
            "except Exception:\n"
            "    pass\n"
        )

    if existing_msg:
        msg = existing_msg
    else:
        msg = await interaction.followup.send(
            f"⏱️ Executing **{LANG_CONFIG[lang]['label']}** privately for **{interaction.user.name}**...",
            ephemeral=True,
            wait=True
        )

    def run_sandbox():
        output_lines = []
        plot_bytes = None
        start_time = time.time()
        elapsed_time = 0.0
        try:
            with Sandbox.create() as sandbox:
                for filename, content in merged_files.items():
                    sandbox.files.write(filename, content)

                t0 = time.time()
                execution = run_by_language(sandbox, lang, code_to_run, input_data)
                elapsed_time = time.time() - t0

                if execution.logs.stdout:
                    output_lines.extend(execution.logs.stdout)
                if execution.logs.stderr:
                    output_lines.append("\n⚠️ Runtime Error:\n" + "\n".join(execution.logs.stderr))
                if execution.error:
                    tb_lines = "".join(execution.error.traceback) if execution.error.traceback else ""
                    output_lines.append(f"\n⚠️ Runtime Error:\n{execution.error.name}: {execution.error.value}\n{tb_lines}")

                if not output_lines:
                    output_lines.append("✅ Code executed successfully with no output.")

                if lang == "python":
                    try:
                        if sandbox.files.exists("xompiler_plot.png"):
                            plot_bytes = sandbox.files.read("xompiler_plot.png", format="bytes")
                    except Exception:
                        pass

        except Exception as e:
            elapsed_time = time.time() - start_time
            output_lines.append(f"❌ Sandbox Connection Error: {str(e)}")

        return "\n".join(output_lines), elapsed_time, plot_bytes

    result, exec_time, plot_data = await asyncio.to_thread(run_sandbox)

    safety_tag = await send_execution_log(
        bot_instance=interaction.client,
        guild=interaction.guild,
        user=interaction.user,
        code_text=raw_code,
        stdin_text=input_data,
        result_text=result,
        exec_time=exec_time,
        language=lang,
    )

    is_flagged = any(flag in safety_tag for flag in ["ABUSE", "VIOLENCE", "THREAT", "SEXUAL"])
    guild_cfg = get_guild_config(interaction.guild.id if interaction.guild else None)
    share_allowed = guild_cfg.get("public_share_enabled", True)

    if len(result) > 1500:
        result = result[:1500] + "\n...(Output truncated)"

    response_text = f"📊 **Execution Output ({LANG_CONFIG[lang]['label']} • {exec_time:.4f}s):**\n```ansi\n{result}\n```"
    toolbar_view = XompilerToolbarView(
        response_text,
        plot_data,
        main_code,
        interaction.user.name,
        is_flagged=is_flagged,
        language=lang,
        sandbox_files=merged_files,
        input_data=input_data,
        public_share_enabled=share_allowed,
    )

    try:
        if hasattr(msg, 'edit'):
            if plot_data:
                file_obj = discord.File(io.BytesIO(plot_data), filename="xompiler_plot.png")
                await msg.edit(content=response_text, attachments=[file_obj], view=toolbar_view)
            else:
                await msg.edit(content=response_text, view=toolbar_view)
        else:
            if plot_data:
                file_obj = discord.File(io.BytesIO(plot_data), filename="xompiler_plot.png")
                await interaction.edit_original_response(content=response_text, attachments=[file_obj], view=toolbar_view)
            else:
                await interaction.edit_original_response(content=response_text, view=toolbar_view)
    except Exception as edit_err:
        print(f"⚠️ UI Edit failed: {edit_err}")
        try:
            await interaction.edit_original_response(content=response_text, view=toolbar_view)
        except Exception:
            pass

# --- INTERACTIVE MULTI-LINE CODEBOX MODAL + LANGUAGE SELECTOR ---
class CodeBoxModal(Modal):
    def __init__(self, language: str = "python"):
        self.language = normalize_language(language)
        label_name = LANG_CONFIG[self.language]["label"]
        super().__init__(title=f"Xompiler - {label_name} Codebox")

        self.code_input = TextInput(
            label=f"{label_name} Source Code",
            style=discord.TextStyle.paragraph,
            placeholder=f"Enter your {label_name} code here...",
            required=True,
            max_length=2000,
        )
        self.stdin_input = TextInput(
            label="Stdin / Program Inputs (Optional)",
            style=discord.TextStyle.short,
            placeholder="e.g. yash 21",
            required=False,
            max_length=200,
        )
        self.add_item(self.code_input)
        self.add_item(self.stdin_input)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        code_text = self.code_input.value.strip()
        if code_text.startswith("```"):
            lines = code_text.splitlines()
            if len(lines) >= 2:
                lines = lines[1:-1] if lines[-1].startswith("```") else lines[1:]
                code_text = "\n".join(lines)

        await execute_and_render_code(
            interaction,
            code_text,
            {},
            self.stdin_input.value or "",
            existing_msg=None,
            language=self.language,
        )


class LanguageSelectView(View):
    def __init__(self, default_language: str = "python"):
        super().__init__(timeout=180)
        self.selected_language = normalize_language(default_language)

        options = [
            discord.SelectOption(
                label=cfg["label"],
                value=key,
                default=(key == self.selected_language),
            )
            for key, cfg in LANG_CONFIG.items()
        ]

        select = discord.ui.Select(
            placeholder="Select a programming language...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="codebox_language_select",
        )
        select.callback = self.on_select_language
        self.add_item(select)

    async def on_select_language(self, interaction: discord.Interaction):
        self.selected_language = normalize_language(interaction.data["values"][0])
        await interaction.response.send_modal(CodeBoxModal(language=self.selected_language))

# --- 3. SLASH COMMANDS (/codebox, /profile, /chat) ---
@bot.tree.command(name="codebox", description="Select a language and open the secure code editor")
async def codebox(interaction: discord.Interaction):
    cfg = get_guild_config(interaction.guild.id if interaction.guild else None)
    view = LanguageSelectView(default_language=cfg.get("default_language", "python"))
    await interaction.response.send_message(
        "🧰 **Xompiler Codebox:** Choose a programming language below to open the code editor:",
        view=view,
        ephemeral=True,
    )

@bot.tree.command(name="profile", description="Privately execute code with multi-file and guardrails")
@discord.app_commands.describe(
    code="Your Python source code",
    file="Optional source file (.py or .txt)",
    stdin="Program inputs (e.g. yash 21)"
)
async def profile(
    interaction: discord.Interaction,
    code: str = None,
    file: discord.Attachment = None,
    stdin: str = None
):
    await interaction.response.defer(ephemeral=True)

    try:
        clean_code = ""
        sandbox_files = {}

        if file:
            try:
                file_bytes = await file.read()
                file_content = file_bytes.decode('utf-8', errors='ignore')
                if file.filename.endswith('.py') and not code:
                    clean_code = file_content
                else:
                    sandbox_files[file.filename] = file_content
            except Exception as e:
                await interaction.followup.send(f"⚠️ Failed to read file `{file.filename}`: {e}", ephemeral=True)
                return

        if code:
            code_text = code.strip()
            if code_text.startswith("```"):
                lines = code_text.splitlines()
                if len(lines) >= 2:
                    lines = lines[1:-1] if lines[-1].startswith("```") else lines[1:]
                    code_text = "\n".join(lines)
            clean_code = code_text if not clean_code else clean_code + "\n" + code_text

        if not clean_code and not sandbox_files:
            await interaction.followup.send("❌ Please provide some code or upload a file to execute!", ephemeral=True)
            return

        await execute_and_render_code(interaction, clean_code, sandbox_files, stdin or "", language="python")

    except Exception as e:
        await interaction.followup.send(f"❌ Critical execution error: `{str(e)}`", ephemeral=True)

@bot.tree.command(name="chat", description="Chat with Hsin, the Moon Fox")
@discord.app_commands.describe(message="What do you want to say to Hsin?")
async def chat_slash(interaction: discord.Interaction, message: str):
    cfg = get_guild_config(interaction.guild.id if interaction.guild else None)
    if not cfg.get("hsin_chat_enabled", True):
        await interaction.response.send_message("🌙 Hsin `/chat` is currently disabled in this server.", ephemeral=True)
        return

    await interaction.response.defer()
    try:
        reply = await asyncio.to_thread(lambda: ask_hsin(interaction.user.name, message))
        formatted_reply = f"🦊 **Hsin:**\n{reply}"
        if len(formatted_reply) > 1980:
            formatted_reply = formatted_reply[:1980] + "..."
        await interaction.followup.send(formatted_reply)
    except Exception as e:
        await interaction.followup.send(f"❌ Chat error: `{str(e)}`", ephemeral=True)

# --- 4. STANDARD PREFIX COMMANDS ---
@bot.command()
async def ask(ctx, *, question: str = None):
    try:
        if not question:
            await ctx.send("❌ Please ask a question! Example: `!ask What is a Python decorator?`")
            return
        msg = await ctx.send("🧠 **Thinking...**")
        res = await asyncio.to_thread(lambda: ask_gemini(question))
        await msg.edit(content=f"🧠 **Answer for {ctx.author.name}:**\n{res[:1950]}")
    except Exception as e:
        await ctx.send(f"❌ Error: `{e}`")

@bot.command()
async def save(ctx, name: str = None, *, code_block: str = None):
    if not name or not code_block:
        await ctx.send("❌ Usage: `!save <name> <code>`")
        return
    snippets = load_snippets()
    snippets[name] = {"code": code_block.strip(), "author": str(ctx.author)}
    save_snippets_to_disk(snippets)
    await ctx.send(f"💾 Saved snippet **`{name}`**!")

@bot.command()
async def load(ctx, name: str = None):
    if not name or name not in load_snippets():
        await ctx.send("❌ Snippet not found!")
        return
    data = load_snippets()[name]
    await ctx.send(f"📁 **`{name}`** (by {data['author']}):\n```python\n{data['code']}\n```")

if __name__ == "__main__":
    keep_alive()
    bot.run(DISCORD_TOKEN)
