import requests
import time
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import defaultdict
from datetime import datetime, timedelta
import json
import os
from dotenv import load_dotenv

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters, CallbackQueryHandler
from telegram.constants import ChatAction

load_dotenv()

TELEGRAM_TOKEN = "7773715841:AAFZCv1hAF629Jycz-ukG6_jWJSPn7TpSD4"
ADMIN_ID = 7532031796
SUPABASE_URL = os.getenv("VITE_SUPABASE_URL")
SUPABASE_KEY = os.getenv("VITE_SUPABASE_ANON_KEY")

class SupabaseDB:
    def __init__(self, url, key):
        self.url = url
        self.key = key
        self.headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        }

    def is_admin(self, telegram_id):
        try:
            response = requests.get(
                f"{self.url}/rest/v1/bot_admins?telegram_id=eq.{telegram_id}",
                headers=self.headers
            )
            return len(response.json()) > 0
        except:
            return telegram_id == ADMIN_ID

    def is_user_allowed(self, telegram_id):
        try:
            response = requests.get(
                f"{self.url}/rest/v1/bot_users?telegram_id=eq.{telegram_id}&select=access_until",
                headers=self.headers
            )
            data = response.json()
            if not data:
                return False
            access_until = datetime.fromisoformat(data[0]['access_until'].replace('Z', '+00:00'))
            return datetime.now(access_until.tzinfo) <= access_until
        except:
            return False

    def get_user_max_duration(self, telegram_id):
        try:
            response = requests.get(
                f"{self.url}/rest/v1/bot_users?telegram_id=eq.{telegram_id}&select=max_duration",
                headers=self.headers
            )
            data = response.json()
            return data[0]['max_duration'] if data else 600
        except:
            return 600

    def add_user(self, telegram_id, days=30, max_duration=600):
        try:
            access_until = datetime.utcnow() + timedelta(days=days)
            response = requests.post(
                f"{self.url}/rest/v1/bot_users",
                headers=self.headers,
                json={
                    "telegram_id": str(telegram_id),
                    "access_until": access_until.isoformat() + "Z",
                    "max_duration": max_duration
                }
            )
            return response.status_code in [200, 201]
        except:
            return False

    def remove_user(self, telegram_id):
        try:
            response = requests.delete(
                f"{self.url}/rest/v1/bot_users?telegram_id=eq.{telegram_id}",
                headers=self.headers
            )
            return response.status_code in [200, 204]
        except:
            return False

    def update_user_access(self, telegram_id, days=30):
        try:
            access_until = datetime.utcnow() + timedelta(days=days)
            response = requests.patch(
                f"{self.url}/rest/v1/bot_users?telegram_id=eq.{telegram_id}",
                headers=self.headers,
                json={"access_until": access_until.isoformat() + "Z"}
            )
            return response.status_code in [200, 204]
        except:
            return False

    def log_stress_test(self, telegram_id, ip, port, duration, status="completed"):
        try:
            response = requests.post(
                f"{self.url}/rest/v1/stress_test_logs",
                headers=self.headers,
                json={
                    "telegram_id": str(telegram_id),
                    "target_ip": ip,
                    "target_port": port,
                    "duration": duration,
                    "status": status
                }
            )
            return response.status_code in [200, 201]
        except:
            return False

class StressTest:
    def __init__(self, url, num_requests=100, num_workers=10, max_duration=600):
        self.url = url
        self.num_requests = num_requests
        self.num_workers = num_workers
        self.max_duration = max_duration
        self.results = {
            'success': 0,
            'failed': 0,
            'response_times': [],
            'errors': defaultdict(int)
        }
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.start_time = time.time()

    def make_request(self):
        if time.time() - self.start_time > self.max_duration:
            self.stop_event.set()
            return

        try:
            start_time = time.time()
            response = requests.get(self.url, timeout=10)
            elapsed_time = time.time() - start_time

            with self.lock:
                self.results['response_times'].append(elapsed_time)
                if response.status_code == 200:
                    self.results['success'] += 1
                else:
                    self.results['failed'] += 1
                    self.results['errors'][f"Status {response.status_code}"] += 1
        except requests.exceptions.Timeout:
            with self.lock:
                self.results['failed'] += 1
                self.results['errors']['Timeout'] += 1
        except requests.exceptions.ConnectionError:
            with self.lock:
                self.results['failed'] += 1
                self.results['errors']['Connection Error'] += 1
        except Exception as e:
            with self.lock:
                self.results['failed'] += 1
                self.results['errors'][str(type(e).__name__)] += 1

    def run(self):
        with ThreadPoolExecutor(max_workers=self.num_workers) as executor:
            futures = []
            for _ in range(self.num_requests):
                if time.time() - self.start_time > self.max_duration:
                    break
                futures.append(executor.submit(self.make_request))

            for future in as_completed(futures):
                if time.time() - self.start_time > self.max_duration:
                    self.stop_event.set()
                    break

        total_time = time.time() - self.start_time
        return self.get_results(total_time)

    def get_results(self, total_time):
        success = self.results['success']
        failed = self.results['failed']
        total = success + failed
        success_rate = (success / total * 100) if total > 0 else 0

        result_text = f"<b>Stress Test Results</b>\n\n"
        result_text += f"Total Requests: {total}\n"
        result_text += f"Successful: {success} ({success_rate:.2f}%)\n"
        result_text += f"Failed: {failed}\n"
        result_text += f"Total Time: {total_time:.2f}s\n"
        result_text += f"Requests/sec: {total / total_time:.2f}\n"

        if self.results['response_times']:
            times = sorted(self.results['response_times'])
            result_text += f"\n<b>Response Times</b>\n"
            result_text += f"Min: {min(times):.3f}s\n"
            result_text += f"Max: {max(times):.3f}s\n"
            result_text += f"Avg: {sum(times) / len(times):.3f}s\n"
            result_text += f"P95: {times[int(len(times) * 0.95)]:.3f}s\n"
            result_text += f"P99: {times[int(len(times) * 0.99)]:.3f}s\n"

        if self.results['errors']:
            result_text += f"\n<b>Errors</b>\n"
            for error_type, count in self.results['errors'].items():
                result_text += f"{error_type}: {count}\n"

        return result_text

db = SupabaseDB(SUPABASE_URL, SUPABASE_KEY)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    is_admin = db.is_admin(user_id)

    welcome_text = "Welcome to Stress Test Bot!\n\n"

    if is_admin:
        welcome_text += "<b>Admin Commands:</b>\n"
        welcome_text += "/add_user <telegram_id> [days] - Add user (default 30 days)\n"
        welcome_text += "/remove_user <telegram_id> - Remove user\n"
        welcome_text += "/update_user <telegram_id> <days> - Extend user access\n"
        welcome_text += "/list_users - View all users\n"
        welcome_text += "/admin_help - Admin commands help\n\n"

    if is_admin or db.is_user_allowed(user_id):
        welcome_text += "<b>User Commands:</b>\n"
        welcome_text += "Send: <code><ip> <port> <seconds></code>\n"
        welcome_text += "Example: <code>192.168.1.1 8080 60</code>\n"
        welcome_text += "Max duration: 600 seconds\n"
    else:
        welcome_text += "You don't have access. Contact admin.\n"

    await update.message.reply_text(welcome_text, parse_mode="HTML")

async def stress_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text.strip()

    if not (db.is_admin(user_id) or db.is_user_allowed(user_id)):
        await update.message.reply_text("Access denied. Contact admin.")
        return

    try:
        parts = text.split()
        if len(parts) != 3:
            await update.message.reply_text("Usage: <ip> <port> <seconds>\nExample: 192.168.1.1 8080 60")
            return

        ip, port, duration = parts
        port = int(port)
        duration = int(duration)

        max_duration = db.get_user_max_duration(user_id)
        if duration > max_duration:
            await update.message.reply_text(f"Duration exceeds limit. Max: {max_duration}s")
            return

        if duration > 600:
            await update.message.reply_text("Duration cannot exceed 600 seconds.")
            return

        url = f"http://{ip}:{port}"

        await update.message.chat.send_action(ChatAction.TYPING)
        await update.message.reply_text(f"Starting stress test on {url} for {duration}s...\nWorkers: 20")

        tester = StressTest(url, num_requests=1000, num_workers=20, max_duration=duration)
        results = tester.run()

        db.log_stress_test(user_id, ip, port, duration, "completed")

        await update.message.reply_text(results, parse_mode="HTML")

    except ValueError:
        await update.message.reply_text("Invalid format. Use: <ip> <port> <seconds>")
    except Exception as e:
        db.log_stress_test(user_id, parts[0] if len(parts) > 0 else "unknown",
                          int(parts[1]) if len(parts) > 1 else 0,
                          int(parts[2]) if len(parts) > 2 else 0,
                          f"error: {str(e)}")
        await update.message.reply_text(f"Error: {str(e)}")

async def add_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not db.is_admin(user_id):
        await update.message.reply_text("Admin only.")
        return

    if not context.args or len(context.args) < 1:
        await update.message.reply_text("Usage: /add_user <telegram_id> [days]")
        return

    try:
        telegram_id = int(context.args[0])
        days = int(context.args[1]) if len(context.args) > 1 else 30

        if db.add_user(telegram_id, days):
            await update.message.reply_text(f"User {telegram_id} added for {days} days.")
        else:
            await update.message.reply_text("User already exists or error occurred.")
    except ValueError:
        await update.message.reply_text("Invalid telegram ID or days.")

async def remove_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not db.is_admin(user_id):
        await update.message.reply_text("Admin only.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /remove_user <telegram_id>")
        return

    try:
        telegram_id = int(context.args[0])
        if db.remove_user(telegram_id):
            await update.message.reply_text(f"User {telegram_id} removed.")
        else:
            await update.message.reply_text("User not found or error occurred.")
    except ValueError:
        await update.message.reply_text("Invalid telegram ID.")

async def update_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not db.is_admin(user_id):
        await update.message.reply_text("Admin only.")
        return

    if not context.args or len(context.args) < 2:
        await update.message.reply_text("Usage: /update_user <telegram_id> <days>")
        return

    try:
        telegram_id = int(context.args[0])
        days = int(context.args[1])

        if db.update_user_access(telegram_id, days):
            await update.message.reply_text(f"User {telegram_id} access extended by {days} days.")
        else:
            await update.message.reply_text("User not found or error occurred.")
    except ValueError:
        await update.message.reply_text("Invalid parameters.")

async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not db.is_admin(user_id):
        await update.message.reply_text("Admin only.")
        return

    try:
        response = requests.get(
            f"{SUPABASE_URL}/rest/v1/bot_users",
            headers=db.headers
        )
        users = response.json()

        if not users:
            await update.message.reply_text("No users found.")
            return

        text = "<b>Authorized Users:</b>\n\n"
        for user in users:
            access_until = user['access_until']
            text += f"ID: {user['telegram_id']}\nAccess until: {access_until}\nMax duration: {user['max_duration']}s\n\n"

        await update.message.reply_text(text, parse_mode="HTML")
    except Exception as e:
        await update.message.reply_text(f"Error: {str(e)}")

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)

def main():
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add_user", add_user))
    app.add_handler(CommandHandler("remove_user", remove_user))
    app.add_handler(CommandHandler("update_user", update_user))
    app.add_handler(CommandHandler("list_users", list_users))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, stress_test))

    print("Bot started. Press Ctrl+C to stop.")
    app.run_polling()

if __name__ == "__main__":
    main()
