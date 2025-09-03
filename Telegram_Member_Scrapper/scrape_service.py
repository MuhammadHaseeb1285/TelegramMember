import csv
import os
import re
import sys
import asyncio
from typing import List, Tuple, Dict

from telethon import TelegramClient, errors, types
from telethon.tl.functions.messages import ImportChatInviteRequest

from auth_service import SCRAPE_SESSION, api_id, api_hash

# Windows policy
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

MEMBERS_CSV_PATH = 'members.csv'
STEP_TIMEOUT_SEC = 30

def _normalize_dest(target: str) -> str:
    t = (target or "").strip()
    if not t:
        return t
    if re.search(r"t\.me/(?:\+|joinchat/)[A-Za-z0-9_\-]+", t):
        return t
    if t.startswith("https://t.me/"):
        t = t[len("https://t.me/"):]
    elif t.startswith("t.me/"):
        t = t[len("t.me/"):]
    return t.lstrip("@").strip("/")

async def _ensure_join_and_get(client: TelegramClient, target: str):
    norm = _normalize_dest(target)
    m = re.search(r"t\.me/(?:\+|joinchat/)([A-Za-z0-9_\-]+)", norm)
    if m:
        invite_hash = m.group(1)
        try:
            await asyncio.wait_for(client(ImportChatInviteRequest(invite_hash)), timeout=STEP_TIMEOUT_SEC)
        except errors.UserAlreadyParticipantError:
            pass
        except Exception:
            pass
        return await asyncio.wait_for(client.get_entity(norm), timeout=STEP_TIMEOUT_SEC)
    return await asyncio.wait_for(client.get_entity(norm), timeout=STEP_TIMEOUT_SEC)

async def _scrape_members_async(target: str) -> Tuple[List[Dict], str, str]:
    members: List[Dict] = []
    resolved_title = ''
    note = ''

    async with TelegramClient(SCRAPE_SESSION, api_id, api_hash) as client:
        if not await client.is_user_authorized():
            return [], '', "Scrape session is not authorized. Go to /auth and log in the SCRAPE session."

        try:
            entity = await _ensure_join_and_get(client, target)
        except errors.ChannelPrivateError:
            return [], '', "Target is private or not accessible with the scrape account."
        except Exception as e:
            return [], '', f"Failed to resolve target: {e}"

        resolved_title = getattr(entity, 'title', '') or getattr(entity, 'username', '') or str(entity)

        try:
            async for u in client.iter_participants(entity, aggressive=True):
                if not isinstance(u, types.User):
                    continue
                members.append({
                    'username': (u.username or ''),
                    'user_id': str(u.id),
                    'access_hash': str(u.access_hash or ''),
                    'name': ' '.join(filter(None, [u.first_name or '', u.last_name or ''])).strip(),
                })
        except errors.ChatAdminRequiredError:
            return [], resolved_title, "Cannot list members: admin rights required on source."
        except Exception as e:
            return [], resolved_title, f"Error while scraping members: {e}"

    try:
        with open(MEMBERS_CSV_PATH, 'w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['username', 'user_id', 'access_hash', 'name'])
            w.writeheader()
            for m in members:
                w.writerow(m)
        note = f"Scraped {len(members)} users. Saved to members.csv."
    except Exception as e:
        note = f"Scraped {len(members)} users, but failed to write members.csv: {e}"

    return members, resolved_title, note

def scrape_members_by_input_sync(target: str) -> Tuple[List[Dict], str, str]:
    return asyncio.run(_scrape_members_async(target))
