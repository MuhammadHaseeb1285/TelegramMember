# pip install telethon
from __future__ import annotations

import sys
import asyncio
import csv
import os
import random
import time
from typing import Tuple, Optional
from collections import Counter

from telethon import TelegramClient, errors, types
from telethon.tl.functions.channels import InviteToChannelRequest, GetParticipantRequest
from telethon.tl.functions.messages import ExportChatInviteRequest

# Windows loop policy
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

# ── CONFIG ──────────────────────────────────────────────────────────────
api_id = 23638445
api_hash = '525333c16bfa3868e984e3dae44cabcb'
phone = '+923468767647'
session_name = 'session_add'

group_username = 'member032'          # supergroup @username (without @) or t.me link
members_csv = 'usernames_map.csv'     # expects columns: username, user_id, first_name, last_name, full_name
log_file = 'added_users.txt'          # successes & failures → avoid retrying
error_log_file = 'adder_errors.log'

# Target/limits — tune cautiously
TARGET_SUCCESSES_PER_RUN = 10
SUCCESS_BATCH_SIZE = 5
COOLDOWN_SECONDS = 15 * 60
SLEEP_BETWEEN_ADDS = (60, 120)
MAX_RETRIES = 1
MAX_CONSECUTIVE_PEERFLOOD = 2

reason_counts = Counter()

# ── LOGGING / STATE ─────────────────────────────────────────────────────
def parse_added_users() -> Tuple[set[str], set[str]]:
    ids, unames = set(), set()
    if not os.path.exists(log_file):
        return ids, unames
    with open(log_file, 'r', encoding='utf-8') as f:
        for line in f:
            s = (line or '').strip()
            if not s:
                continue
            if s.lower().startswith('username:'):
                unames.add(s.split(':', 1)[1].strip().lstrip('@').lower())
            else:
                ids.add(s)
    return ids, unames

def log_user(user_id: Optional[str] = None, username: Optional[str] = None) -> None:
    if not user_id and not username:
        return
    with open(log_file, 'a', encoding='utf-8') as f:
        if user_id:
            f.write(f"{user_id}\n")
        else:
            f.write(f"username:{(username or '').lstrip('@').lower()}\n")

def log_error(msg: str) -> None:
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    with open(error_log_file, 'a', encoding='utf-8') as f:
        f.write(f"[{ts}] {msg}\n")

# ── RIGHTS CHECK ────────────────────────────────────────────────────────
async def verify_target_and_rights(client: TelegramClient, entity) -> None:
    print(f"🎯 Target group: title={getattr(entity, 'title', None)}, username={getattr(entity, 'username', None)}")
    print(f"ℹ️ megagroup={getattr(entity, 'megagroup', None)} broadcast={getattr(entity, 'broadcast', None)}")

    if not getattr(entity, 'megagroup', False) or getattr(entity, 'broadcast', False):
        raise RuntimeError("Target is not a supergroup (must be megagroup=True and broadcast=False).")

    me = await client.get_me()
    try:
        part = await client(GetParticipantRequest(entity, me.id))
        p = part.participant
        from telethon.tl.types import ChannelParticipantCreator, ChannelParticipantAdmin
        if isinstance(p, ChannelParticipantCreator):
            print("👑 You are the group owner. All rights granted.")
            return
        if isinstance(p, ChannelParticipantAdmin):
            rights = p.admin_rights
            if not getattr(rights, 'invite_users', False):
                raise RuntimeError("Your admin role lacks 'Add Users/Members'.")
            print("🔧 Admin rights OK (invite_users=True).")
            return
        raise RuntimeError("This logged-in account is NOT an admin of the group.")
    except errors.UserNotParticipantError:
        raise RuntimeError("You are not a participant in this group.")

# ── CSV ─────────────────────────────────────────────────────────────────
def read_members_csv_with_usernames(path: str) -> list[dict]:
    rows: list[dict] = []
    with open(path, newline='', encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row:
                continue
            rows.append({
                'user_id'   : (row.get('user_id', '') or '').strip(),
                'username'  : (row.get('username', '') or '').strip(),
                'first_name': (row.get('first_name', '') or '').strip(),
                'last_name' : (row.get('last_name', '') or '').strip(),
                'full_name' : (row.get('full_name', '') or '').strip()
            })
    return rows

def preflight(rows: list[dict], added_ids: set[str], added_unames: set[str]) -> int:
    total = len(rows)
    already = 0
    usable = 0
    invalid = 0

    for r in rows:
        uid = (r['user_id'] or '').strip()
        uname = (r['username'] or '').strip().lstrip('@').lower()
        if (uid and uid in added_ids) or (uname and uname in added_unames):
            already += 1
            continue
        if uname or uid:
            usable += 1
        else:
            invalid += 1

    print("──── Pre-flight ─────────────────────────────")
    print(f"   Total rows:           {total}")
    print(f"   Already in log:       {already}")
    print(f"   Usable now:           {usable}")
    print(f"   Invalid (no keys):    {invalid}")
    print("────────────────────────────────────────────")
    return usable

# ── RESOLUTION ──────────────────────────────────────────────────────────
async def resolve_input_user(client: TelegramClient, user_id: str, username: str) -> tuple[Optional[types.InputUser], str]:
    uname = (username or '').strip().lstrip('@')
    uid_s = (user_id or '').strip()

    if uname:
        try:
            ent = await client.get_entity(uname)
            if not isinstance(ent, types.User):
                return None, f"@{uname} is not a user"
            return types.InputUser(ent.id, ent.access_hash), f"@{uname}"
        except (errors.UsernameNotOccupiedError, ValueError):
            pass
        except Exception as e:
            log_error(f"Username resolve @{uname}: {e!r}")

    if uid_s and uid_s.isdigit():
        try:
            ent = await client.get_entity(int(uid_s))
            if not isinstance(ent, types.User):
                return None, f"id {uid_s} is not a user"
            return types.InputUser(ent.id, ent.access_hash), f"user_id:{uid_s}"
        except Exception as e:
            log_error(f"ID resolve {uid_s}: {e!r}")

    return None, "unresolvable"

# ── INVITE LINK (fallback) ──────────────────────────────────────────────
async def export_invite_link(client: TelegramClient, group_entity) -> Optional[str]:
    try:
        invite = await client(ExportChatInviteRequest(peer=group_entity))
        return getattr(invite, "link", None)
    except Exception:
        return None

# ── MAIN ADD LOOP ───────────────────────────────────────────────────────
async def add_members():
    async with TelegramClient(session_name, api_id, api_hash) as client:
        await client.start(phone=phone)
        print("🔑 Logged in.")

        try:
            group_entity = await client.get_entity(group_username)
            await verify_target_and_rights(client, group_entity)
            input_channel = await client.get_input_entity(group_entity)
        except Exception as e:
            print(f"❌ Failed to resolve/verify group: {e}")
            log_error(f"resolve/verify group: {e!r}")
            return

        try:
            all_rows = read_members_csv_with_usernames(members_csv)
        except Exception as e:
            print(f"❌ Failed to read CSV: {e}")
            return

        added_ids, added_unames = parse_added_users()
        usable = preflight(all_rows, added_ids, added_unames)
        if usable == 0:
            print("⛔ No usable rows to add.")
            return

        print(f"👥 Total rows in file: {len(all_rows)}")

        total_added = 0
        batch_added = 0
        consecutive_peerflood = 0

        for row in all_rows:
            if total_added >= TARGET_SUCCESSES_PER_RUN:
                print(f"⛔ Reached target {TARGET_SUCCESSES_PER_RUN}. Stopping this run.")
                break

            uid = (row['user_id'] or '').strip()
            uname_raw = (row['username'] or '').strip()
            uname_key = uname_raw.lstrip('@').lower()

            if uid and uid in added_ids:
                print(f"🔁 already in the group: user_id:{uid} (skipped via log)")
                reason_counts["already"] += 1
                continue
            if uname_key and uname_key in added_unames:
                print(f"🔁 already in the group: @{uname_key} (skipped via log)")
                reason_counts["already"] += 1
                continue

            inp_user, label = await resolve_input_user(client, uid, uname_raw)
            if inp_user is None:
                print(f"❌ unable to add (unresolvable): {uname_raw or uid or 'unknown'}")
                reason_counts["unresolvable"] += 1
                if uid:
                    log_user(user_id=uid); added_ids.add(uid)
                elif uname_key:
                    log_user(username=uname_key); added_unames.add(uname_key)
                continue

            retry = 0
            success_or_final = False

            while retry <= MAX_RETRIES:
                try:
                    print(f"\n➕ Adding {label} (attempt {retry + 1})…")
                    await client(InviteToChannelRequest(input_channel, [inp_user]))
                    print(f"✅ Added {label}")
                    reason_counts["added"] += 1

                    if uid:
                        log_user(user_id=uid); added_ids.add(uid)
                    else:
                        try:
                            log_user(user_id=str(int(getattr(inp_user, 'user_id', 0))))
                            added_ids.add(str(int(getattr(inp_user, 'user_id', 0))))
                        except Exception:
                            if uname_key:
                                log_user(username=uname_key); added_unames.add(uname_key)

                    total_added += 1
                    batch_added += 1
                    consecutive_peerflood = 0
                    success_or_final = True

                    if batch_added >= SUCCESS_BATCH_SIZE:
                        print(f"⏸️ Batch of {batch_added} done. Cooling {COOLDOWN_SECONDS//60} min…")
                        await asyncio.sleep(COOLDOWN_SECONDS)
                        batch_added = 0
                    else:
                        await asyncio.sleep(random.uniform(*SLEEP_BETWEEN_ADDS))
                    break

                except errors.UserAlreadyParticipantError:
                    print(f"🔁 already in the group: {label}")
                    reason_counts["already"] += 1
                    if uid:
                        log_user(user_id=uid); added_ids.add(uid)
                    elif uname_key:
                        log_user(username=uname_key); added_unames.add(uname_key)
                    await asyncio.sleep(2)
                    success_or_final = True
                    break

                except errors.UserPrivacyRestrictedError:
                    print(f"🔒 unable to add (privacy): {label}")
                    reason_counts["privacy"] += 1
                    if uid:
                        log_user(user_id=uid); added_ids.add(uid)
                    elif uname_key:
                        log_user(username=uname_key); added_unames.add(uname_key)
                    await asyncio.sleep(2)
                    success_or_final = True
                    break

                except errors.FloodWaitError as e:
                    wait_time = int(getattr(e, 'seconds', 60)) + 5
                    print(f"⏱️ FloodWait: waiting {wait_time}s…")
                    reason_counts["flood_wait"] += 1
                    await asyncio.sleep(wait_time)
                    retry += 1

                except errors.PeerFloodError:
                    consecutive_peerflood += 1
                    reason_counts["peer_flood"] += 1

                    if total_added == 0 and consecutive_peerflood == 1:
                        print("🚨 PeerFlood on first attempt → account is rate-limited. Stop now.")
                        link = await export_invite_link(client, group_entity=group_entity)
                        if link:
                            print(f"🔗 Invite link (use while cooling down): {link}")
                        return

                    if consecutive_peerflood >= MAX_CONSECUTIVE_PEERFLOOD:
                        print("🚨 Repeated PeerFlood. Stopping to protect the account.")
                        link = await export_invite_link(client, group_entity=group_entity)
                        if link:
                            print(f"🔗 Invite link (use while cooling down): {link}")
                        return

                    cool_time = max(COOLDOWN_SECONDS * 2, 30 * 60)
                    print(f"🚨 PeerFlood detected. Cooling down for {cool_time//60} min…")
                    await asyncio.sleep(cool_time)
                    batch_added = 0
                    retry += 1

                except Exception as e:
                    print(f"⚠️ {label} -> {e.__class__.__name__}")
                    reason_counts["other_error"] += 1
                    log_error(f"add {label}: {e!r}")
                    await asyncio.sleep(5)
                    retry += 1

            if not success_or_final and retry > MAX_RETRIES:
                print(f"❌ unable to add after retries: {label}")
                reason_counts["retries_exhausted"] += 1
                if uid:
                    log_user(user_id=uid); added_ids.add(uid)
                elif uname_key:
                    log_user(username=uname_key); added_unames.add(uname_key)
                await asyncio.sleep(COOLDOWN_SECONDS // 2)

        print(f"\n✅ Finished. Total added: {total_added}")
        print("\n──── Summary ─────────────────────────────")
        for k, v in reason_counts.items():
            print(f"{k:20s} {v}")

if __name__ == "__main__":
    asyncio.run(add_members())

# ── SIMPLE WRAPPER FOR EXTERNAL CALLERS (Flask) ──────────────────────────
def run_add_members(destination: Optional[str] = None, members_path: Optional[str] = None) -> None:
    global group_username, members_csv
    if destination:
        group_username = destination
    if members_path:
        members_csv = members_path
    asyncio.run(add_members())
