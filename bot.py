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

# Load local .env if present (Render will use its own Environment Variables)
load_dotenv()
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
E2B_API_KEY = os.getenv("E2B_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

# --- CONFIGURE YOUR PRIVATE LOG CHANNEL ID HERE ---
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

# --- 1. KEEP-ALIVE WEB SERVER FOR RENDER ---
app = Flask(__name__)

log = logging.getLogger('werkzeug')
log.setLevel(logging.ERROR)

@app.route('/', methods=['GET', 'HEAD'])
def home():
    return "Xompiler AI Bot is Online and Healthy!", 200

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

        if self.is_flagged:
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

    if not LOG_CHANNEL_ID or LOG_CHANNEL_ID == 0:
        return safety_tag

    try:
        channel = bot_instance.get_channel(LOG_CHANNEL_ID)
        if not channel:
            try:
                channel = await bot_instance.fetch_channel(LOG_CHANNEL_ID)
            except Exception as ch_err:
                print(f"⚠️ Could not fetch LOG_CHANNEL_ID: {ch_err}")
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

# --- INTERACTIVE MULTI-LINE CODEBOX MODAL ---
class CodeBoxModal(Modal, title="Xompiler AI - Secure Codebox"):
    language_input = TextInput(
        label="Language (python, javascript, c, cpp, bash, sql)",
        style=discord.TextStyle.short,
        default="python",
        required=False,
        max_length=20
    )
    code_input = TextInput(
        label="Source Code",
        style=discord.TextStyle.paragraph,
        placeholder="print('Hello, Xompiler!')",
        required=True,
        max_length=2000
    )
    stdin_input = TextInput(
        label="Stdin / Program Inputs (Optional)",
        style=discord.TextStyle.short,
        placeholder="e.g. yash 21",
        required=False,
        max_length=200
    )

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        lang = normalize_language(self.language_input.value)
        msg = await interaction.followup.send(
            f"⏱️ Initializing secure sandbox for **{LANG_CONFIG[lang]['label']}**...",
            ephemeral=True,
            wait=True
        )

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
            existing_msg=msg,
            language=lang,
        )

# --- 3. SLASH COMMANDS (/run, /profile, /codebox, /chat) ---
@bot.tree.command(name="run", description="Execute code quickly across multiple languages")
@discord.app_commands.describe(
    code="Your source code to execute",
    language="Programming language (defaults to Python)",
    stdin="Optional program inputs"
)
@discord.app_commands.choices(language=[
    discord.app_commands.Choice(name=v["label"], value=k)
    for k, v in LANG_CONFIG.items()
])
async def run_slash(
    interaction: discord.Interaction,
    code: str,
    language: discord.app_commands.Choice[str] = None,
    stdin: str = None,
):
    lang = normalize_language(language.value if language else "python")
    await interaction.response.send_message(
        f"⏱️ Initializing secure sandbox for **{LANG_CONFIG[lang]['label']}**...",
        ephemeral=True
    )
    msg = await interaction.original_response()
    code_text = code.strip()
    if code_text.startswith("```"):
        lines = code_text.splitlines()
        if len(lines) >= 2:
            lines = lines[1:-1] if lines[-1].startswith("```") else lines[1:]
            code_text = "\n".join(lines)
    await execute_and_render_code(
        interaction,
        code_text,
        {},
        stdin or "",
        existing_msg=msg,
        language=lang,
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

@bot.tree.command(name="codebox", description="Open a secure multi-line code editor popup window")
async def codebox(interaction: discord.Interaction):
    await interaction.response.send_modal(CodeBoxModal())

@bot.tree.command(name="chat", description="Chat with Hsin, the Moon Fox")
@discord.app_commands.describe(message="What do you want to say to Hsin?")
async def chat_slash(interaction: discord.Interaction, message: str):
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