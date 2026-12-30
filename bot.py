
import os
import shutil
import sqlite3
import zipfile
import tempfile
import subprocess
import requests
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# ================= CONFIG =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_TELEGRAM_BOT_TOKEN")
DB_PATH = "users.db"

# ================= DATABASE =================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            gh_token TEXT,
            gh_email TEXT,
            gh_username TEXT
        )
    """)
    conn.commit()
    conn.close()

def get_user(user_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT gh_token, gh_email, gh_username FROM users WHERE user_id = ?", (user_id,))
    row = c.fetchone()
    conn.close()
    return row

def save_user(user_id, token=None, email=None, username=None):
    existing = get_user(user_id)
    if existing:
        token = token if token is not None else existing[0]
        email = email if email is not None else existing[1]
        username = username if username is not None else existing[2]
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        INSERT INTO users (user_id, gh_token, gh_email, gh_username)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            gh_token=excluded.gh_token,
            gh_email=excluded.gh_email,
            gh_username=excluded.gh_username
    """, (user_id, token, email, username))
    conn.commit()
    conn.close()

def clear_user(user_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
    conn.commit()
    conn.close()

# ================= GITHUB HELPERS =================
def verify_github_token(token):
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
    r = requests.get("https://api.github.com/user", headers=headers, timeout=15)
    if r.status_code == 200:
        return r.json().get("login")
    return None

def create_or_get_repo(token, username, repo_name, is_private):
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
    check = requests.get(f"https://api.github.com/repos/{username}/{repo_name}", headers=headers, timeout=15)
    if check.status_code == 200:
        return True, check.json().get("html_url"), "Existing repository found. Pushing updates..."

    payload = {
        "name": repo_name,
        "private": is_private,
        "auto_init": False,
        "description": "Deployed via GitPush Telegram Bot"
    }
    res = requests.post("https://api.github.com/user/repos", headers=headers, json=payload, timeout=15)
    if res.status_code in (200, 201):
        return True, res.json().get("html_url"), "Repository created successfully."
    return False, None, res.json().get("message", "Failed to create repository.")

def get_recent_repos(token):
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
    r = requests.get("https://api.github.com/user/repos?sort=updated&per_page=8", headers=headers, timeout=15)
    if r.status_code == 200:
        return r.json()
    return []

# ================= UI BUILDERS =================
def main_menu_keyboard(connected: bool):
    buttons = [
        [InlineKeyboardButton("🚀 Deploy Project (.zip)", callback_data="deploy_start")],
        [
            InlineKeyboardButton("⚙️ Setup GitHub", callback_data="setup_menu"),
            InlineKeyboardButton("📂 My Repos", callback_data="my_repos"),
        ],
        [InlineKeyboardButton("❓ How to Use", callback_data="help_menu")],
    ]
    if connected:
        buttons.append([InlineKeyboardButton("🗑️ Disconnect Account", callback_data="disconnect")])
    return InlineKeyboardMarkup(buttons)

def dashboard_text(user_data):
    if user_data and user_data[0] and user_data[1]:
        status = f"🟢 **Connected**\n👤 **Account:** `{user_data[2]}`\n📧 **Email:** `{user_data[1]}`"
    else:
        status = "🔴 **Not Connected**\nTap **Setup GitHub** to link your Token and Email."

    return (
        "⚡ **GITPUSH DEPLOYER**\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"{status}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Upload any `.zip` project and push it straight to your GitHub account in seconds."
    )

# ================= HANDLERS =================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    user_data = get_user(update.effective_user.id)
    connected = bool(user_data and user_data[0] and user_data[1])
    await update.message.reply_text(
        dashboard_text(user_data),
        parse_mode="Markdown",
        reply_markup=main_menu_keyboard(connected),
    )

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    data = query.data
    user_data = get_user(user_id)
    connected = bool(user_data and user_data[0] and user_data[1])

    if data == "back_home":
        context.user_data.clear()
        await query.edit_message_text(
            dashboard_text(user_data),
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(connected),
        )

    elif data == "setup_menu":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔑 Set GitHub Token", callback_data="set_token")],
            [InlineKeyboardButton("📧 Set GitHub Email", callback_data="set_email")],
            [InlineKeyboardButton("⬅️ Back", callback_data="back_home")],
        ])
        await query.edit_message_text(
            "⚙️ **GITHUB CONFIGURATION**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "1. Add your **Personal Access Token (Classic)** with `repo` & `workflow` scopes.\n"
            "2. Add your **GitHub Email** for commit authorship.\n\n"
            "Select an option below:",
            parse_mode="Markdown",
            reply_markup=kb,
        )

    elif data == "set_token":
        context.user_data["state"] = "AWAITING_TOKEN"
        await query.edit_message_text(
            "🔑 **Send your GitHub Token**\n\n"
            "Paste your `ghp_...` token below.\n"
            "_(Your message will be deleted automatically for security.)_",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="setup_menu")]]),
        )

    elif data == "set_email":
        context.user_data["state"] = "AWAITING_EMAIL"
        await query.edit_message_text(
            "📧 **Send your GitHub Email**\n\n"
            "Example: `yourname@gmail.com`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="setup_menu")]]),
        )

    elif data == "disconnect":
        clear_user(user_id)
        context.user_data.clear()
        await query.edit_message_text(
            "🗑️ **Account Disconnected**\nYour token and email have been removed.",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(False),
        )

    elif data == "my_repos":
        if not connected:
            await query.edit_message_text(
                "⚠️ Please connect your GitHub Token and Email first.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ Setup GitHub", callback_data="setup_menu")]]),
            )
            return
        repos = get_recent_repos(user_data[0])
        if not repos:
            text = "📂 **My Repositories**\n\nNo repositories found."
        else:
            lines = ["📂 **Recent Repositories**\n━━━━━━━━━━━━━━━━━━"]
            for r in repos:
                vis = "🔒" if r.get("private") else "🌐"
                lines.append(f"{vis} [{r['name']}]({r['html_url']})")
            text = "\n".join(lines)
        await query.edit_message_text(
            text,
            parse_mode="Markdown",
            disable_web_page_preview=True,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="back_home")]]),
        )

    elif data == "deploy_start":
        if not connected:
            await query.edit_message_text(
                "⚠️ **Setup Required**\nPlease add both your **GitHub Token** and **Email** before deploying.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ Setup GitHub", callback_data="setup_menu")]]),
            )
            return
        context.user_data["state"] = "AWAITING_REPO_NAME"
        await query.edit_message_text(
            "🚀 **DEPLOY NEW PROJECT**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Step 1/3: Send the **Repository Name**.\n\n"
            "Example: `my-awesome-bot`\n"
            "_(If the repo already exists, it will be updated.)_",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="back_home")]]),
        )

    elif data in ("vis_public", "vis_private"):
        context.user_data["is_private"] = (data == "vis_private")
        context.user_data["state"] = "AWAITING_ZIP"
        vis_label = "Private 🔒" if context.user_data["is_private"] else "Public 🌐"
        await query.edit_message_text(
            f"📦 **Repository:** `{context.user_data['repo_name']}`\n"
            f"👁️ **Visibility:** {vis_label}\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Step 3/3: Now upload your project as a **`.zip` file**.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="back_home")]]),
        )

    elif data == "help_menu":
        await query.edit_message_text(
            "❓ **HOW TO USE**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "1. Go to **GitHub → Settings → Developer Settings → Personal Access Tokens (Classic)**.\n"
            "2. Generate a token with **`repo`** and **`workflow`** permissions.\n"
            "3. Tap **⚙️ Setup GitHub** and enter your Token + Email.\n"
            "4. Tap **🚀 Deploy Project**, choose a repo name, visibility, and upload your `.zip` file.\n\n"
            "Your code will be extracted and pushed to the `main` branch automatically.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="back_home")]]),
        )

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = context.user_data.get("state")
    if not state:
        return

    user_id = update.effective_user.id
    text = update.message.text.strip()

    if state == "AWAITING_TOKEN":
        try:
            await update.message.delete()
        except Exception:
            pass
        msg = await update.message.reply_text("⏳ Verifying GitHub token...")
        username = verify_github_token(text)
        if not username:
            await msg.edit_text(
                "❌ **Invalid Token**\nPlease check your token and try again.",
                parse_mode="Markdown",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Try Again", callback_data="set_token")]]),
            )
            return
        save_user(user_id, token=text, username=username)
        context.user_data.clear()
        await msg.edit_text(
            f"✅ **Token Verified!**\nLinked to GitHub user: `{username}`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📧 Set Email Next", callback_data="set_email")],
                [InlineKeyboardButton("🏠 Home", callback_data="back_home")],
            ]),
        )

    elif state == "AWAITING_EMAIL":
        if "@" not in text or "." not in text:
            await update.message.reply_text("❌ Please enter a valid email address.")
            return
        save_user(user_id, email=text)
        context.user_data.clear()
        user_data = get_user(user_id)
        connected = bool(user_data and user_data[0] and user_data[1])
        await update.message.reply_text(
            f"✅ **Email Saved:** `{text}`",
            parse_mode="Markdown",
            reply_markup=main_menu_keyboard(connected),
        )

    elif state == "AWAITING_REPO_NAME":
        repo_name = text.replace(" ", "-")
        context.user_data["repo_name"] = repo_name
        context.user_data["state"] = "AWAITING_VISIBILITY"
        kb = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🌐 Public", callback_data="vis_public"),
                InlineKeyboardButton("🔒 Private", callback_data="vis_private"),
            ],
            [InlineKeyboardButton("❌ Cancel", callback_data="back_home")],
        ])
        await update.message.reply_text(
            f"📦 **Repository:** `{repo_name}`\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Step 2/3: Choose repository visibility:",
            parse_mode="Markdown",
            reply_markup=kb,
        )

async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("state") != "AWAITING_ZIP":
        return

    doc = update.message.document
    if not doc.file_name.lower().endswith(".zip"):
        await update.message.reply_text("❌ Please upload a valid **`.zip`** file.", parse_mode="Markdown")
        return

    user_id = update.effective_user.id
    token, email, username = get_user(user_id)
    repo_name = context.user_data["repo_name"]
    is_private = context.user_data["is_private"]

    status_msg = await update.message.reply_text("⏳ **Step 1/4:** Downloading project archive...", parse_mode="Markdown")
    tmp_dir = tempfile.mkdtemp(prefix="gitpush_")

    try:
        zip_path = os.path.join(tmp_dir, "project.zip")
        extract_dir = os.path.join(tmp_dir, "extracted")
        os.makedirs(extract_dir, exist_ok=True)

        tg_file = await doc.get_file()
        await tg_file.download_to_drive(zip_path)

        await status_msg.edit_text("⏳ **Step 2/4:** Extracting files...", parse_mode="Markdown")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        # If zip contains a single root folder, move into it so repo stays clean
        items = [i for i in os.listdir(extract_dir) if i != "__MACOSX"]
        work_dir = extract_dir
        if len(items) == 1 and os.path.isdir(os.path.join(extract_dir, items[0])):
            work_dir = os.path.join(extract_dir, items[0])

        # Remove existing .git folder if present inside the zip
        old_git = os.path.join(work_dir, ".git")
        if os.path.exists(old_git):
            shutil.rmtree(old_git)

        await status_msg.edit_text("⏳ **Step 3/4:** Preparing GitHub repository...", parse_mode="Markdown")
        ok, repo_url, info = create_or_get_repo(token, username, repo_name, is_private)
        if not ok:
            await status_msg.edit_text(f"❌ **GitHub Error:** `{info}`", parse_mode="Markdown")
            return

        await status_msg.edit_text("⏳ **Step 4/4:** Pushing code to GitHub...", parse_mode="Markdown")
        remote_url = f"https://{username}:{token}@github.com/{username}/{repo_name}.git"

        cmds = [
            ["git", "init"],
            ["git", "config", "user.name", username],
            ["git", "config", "user.email", email],
            ["git", "add", "."],
            ["git", "commit", "-m", "Deploy project via GitPush Bot"],
            ["git", "branch", "-M", "main"],
            ["git", "remote", "add", "origin", remote_url],
            ["git", "push", "-f", "-u", "origin", "main"],
        ]

        for cmd in cmds:
            res = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True)
            if res.returncode != 0:
                err = res.stderr.replace(token, "***")
                await status_msg.edit_text(f"❌ **Git Push Failed:**\n`{err[:800]}`", parse_mode="Markdown")
                return

        context.user_data.clear()
        await status_msg.edit_text(
            "🎉 **DEPLOYMENT SUCCESSFUL!**\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"📦 **Repo:** `{username}/{repo_name}`\n"
            f"🌿 **Branch:** `main`\n"
            "━━━━━━━━━━━━━━━━━━",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🌐 Open on GitHub", url=repo_url)],
                [InlineKeyboardButton("🏠 Back to Home", callback_data="back_home")],
            ]),
        )

    except Exception as e:
        await status_msg.edit_text(f"❌ **Unexpected Error:** `{str(e)}`", parse_mode="Markdown")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

# ================= MAIN =================
if __name__ == "__main__":
    init_db()
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    print("GitPush Bot is running...")
    app.run_polling()