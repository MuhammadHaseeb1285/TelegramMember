import sys
import asyncio
import os
import re
from typing import Tuple, Optional

from telethon import TelegramClient, errors, types
from telethon.tl.types import Channel, Chat
from telethon.tl.functions.channels import InviteToChannelRequest, GetParticipantRequest
from telethon.tl.functions.messages import ImportChatInviteRequest, AddChatUserRequest

# Windows policy
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

API_ID = int(os.getenv("TG_API_ID", "23638445"))
API_HASH = os.getenv("TG_API_HASH", "525333c16bfa3868e984e3dae44cabcb")
SESSION_NAME = os.getenv("TG_ADD_SESSION", "session_add")

STEP_TIMEOUT_SEC = 30
MAX_RETRIES_ON_TIMEOUT = 1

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
    join_match = re.search(r"t\.me/(?:\+|joinchat/)([A-Za-z0-9_\-]+)", norm)
    if join_match:
        invite_hash = join_match.group(1)
        try:
            await asyncio.wait_for(client(ImportChatInviteRequest(invite_hash)), timeout=STEP_TIMEOUT_SEC)
        except errors.UserAlreadyParticipantError:
            pass
        except Exception:
            pass
        return await asyncio.wait_for(client.get_entity(norm), timeout=STEP_TIMEOUT_SEC)
    return await asyncio.wait_for(client.get_entity(norm), timeout=STEP_TIMEOUT_SEC)

async def _verify_can_invite(client: TelegramClient, entity) -> None:
    if isinstance(entity, Chat):
        return
    if isinstance(entity, Channel):
        me = await client.get_me()
        try:
            part = await client(GetParticipantRequest(entity, me.id))
        except errors.UserNotParticipantError:
            raise errors.ChatAdminRequiredError(request=None)
        from telethon.tl.types import ChannelParticipantCreator, ChannelParticipantAdmin
        p = part.participant
        if isinstance(p, ChannelParticipantCreator):
            return
        if isinstance(p, ChannelParticipantAdmin):
            rights = getattr(p, "admin_rights", None)
            if rights and getattr(rights, "invite_users", False):
                return
        raise errors.ChatAdminRequiredError(request=None)

async def _add_to_entity(client: TelegramClient, entity, user_id: int, access_hash: int) -> None:
    input_user = types.InputUser(user_id=int(user_id), access_hash=int(access_hash))

    if isinstance(entity, Channel):
        input_channel = await client.get_input_entity(entity)
        await asyncio.wait_for(client(InviteToChannelRequest(input_channel, [input_user])), timeout=STEP_TIMEOUT_SEC)
        return

    if isinstance(entity, Chat):
        await asyncio.wait_for(
            client(AddChatUserRequest(chat_id=entity.id, user_id=input_user, fwd_limit=0)),
            timeout=STEP_TIMEOUT_SEC,
        )
        return

    input_channel = await client.get_input_entity(entity)
    await asyncio.wait_for(client(InviteToChannelRequest(input_channel, [input_user])), timeout=STEP_TIMEOUT_SEC)

async def add_member_async(target: str, user_id: int, access_hash: int) -> Tuple[str, str]:
    async with TelegramClient(SESSION_NAME, API_ID, API_HASH) as client:
        await client.connect()
        if not await client.is_user_authorized():
            return "not_logged_in", "session_add is not authorized; open /auth and log in for the ADD session"
        retries = 0
        while True:
            try:
                entity = await _ensure_join_and_get(client, target)
                break
            except asyncio.TimeoutError:
                if retries < MAX_RETRIES_ON_TIMEOUT:
                    retries += 1
                    continue
                return "timeout", "destination_resolution_timeout"
            except errors.ChannelPrivateError:
                return "not_found", "channel is private or not accessible"
            except Exception as e:
                return "failed", f"resolve_error:{e}"

        try:
            await _verify_can_invite(client, entity)
        except errors.ChatAdminRequiredError:
            return "admin_required", "admin rights (invite_users) required"
        except Exception as e:
            return "failed", f"rights_check_error:{e}"

        try:
            await _add_to_entity(client, entity, user_id, access_hash)
            return "added", "added_ok"
        except asyncio.TimeoutError:
            return "timeout", "invite_timeout"
        except errors.UserAlreadyParticipantError:
            return "already", "user_already_in_group"
        except errors.UserPrivacyRestrictedError:
            return "privacy", "user_privacy_restricted"
        except errors.FloodWaitError as e:
            return "flood_wait", f"wait_{getattr(e, 'seconds', 60)}s"
        except errors.PeerFloodError:
            return "peer_flood", "peer_flood_protection"
        except errors.ChannelPrivateError:
            return "not_found", "channel is private or not accessible"
        except errors.ChatAdminRequiredError:
            return "admin_required", "admin rights (invite_users) required"
        except Exception as e:
            return "failed", f"invite_error:{e.__class__.__name__}:{e}"

def add_member_sync(target: str, user_id: int, access_hash: int) -> Tuple[str, str]:
    status, msg = asyncio.run(add_member_async(target, user_id, access_hash))
    print(f"[add_service] target={target} uid={user_id} -> {status} ({msg})")
    return status, msg

# ── RESOLUTION-BASED ADD (no access_hash required) ───────────────────────
async def _resolve_input_user(client: TelegramClient, user_id_str: Optional[str], username: Optional[str]) -> Optional[types.InputUser]:
    uname = (username or "").strip().lstrip("@")
    uid_s = (user_id_str or "").strip()

    # Try by username first
    if uname:
        try:
            ent = await client.get_entity(uname)
            if isinstance(ent, types.User):
                return types.InputUser(ent.id, ent.access_hash)
        except Exception:
            pass

    # Fallback by numeric id
    if uid_s and uid_s.isdigit():
        try:
            ent = await client.get_entity(int(uid_s))
            if isinstance(ent, types.User):
                return types.InputUser(ent.id, ent.access_hash)
        except Exception:
            pass

    return None

async def add_member_resolve_async(target: str, user_id_str: Optional[str], username: Optional[str]) -> Tuple[str, str]:
    async with TelegramClient(SESSION_NAME, API_ID, API_HASH) as client:
        await client.connect()
        if not await client.is_user_authorized():
            return "not_logged_in", "session_add is not authorized; open /auth and log in for the ADD session"

        # Resolve destination
        retries = 0
        while True:
            try:
                entity = await _ensure_join_and_get(client, target)
                break
            except asyncio.TimeoutError:
                if retries < MAX_RETRIES_ON_TIMEOUT:
                    retries += 1
                    continue
                return "timeout", "destination_resolution_timeout"
            except errors.ChannelPrivateError:
                return "not_found", "channel is private or not accessible"
            except Exception as e:
                return "failed", f"resolve_error:{e}"

        # Rights check
        try:
            await _verify_can_invite(client, entity)
        except errors.ChatAdminRequiredError:
            return "admin_required", "admin rights (invite_users) required"
        except Exception as e:
            return "failed", f"rights_check_error:{e}"

        # Resolve user
        input_user = await _resolve_input_user(client, user_id_str, username)
        if input_user is None:
            return "unresolvable", "cannot resolve user by id/username"

        # Invite
        try:
            if isinstance(entity, Channel):
                input_channel = await client.get_input_entity(entity)
                await asyncio.wait_for(client(InviteToChannelRequest(input_channel, [input_user])), timeout=STEP_TIMEOUT_SEC)
                return "added", "added_ok"
            if isinstance(entity, Chat):
                await asyncio.wait_for(
                    client(AddChatUserRequest(chat_id=entity.id, user_id=input_user, fwd_limit=0)),
                    timeout=STEP_TIMEOUT_SEC,
                )
                return "added", "added_ok"
            input_channel = await client.get_input_entity(entity)
            await asyncio.wait_for(client(InviteToChannelRequest(input_channel, [input_user])), timeout=STEP_TIMEOUT_SEC)
            return "added", "added_ok"
        except asyncio.TimeoutError:
            return "timeout", "invite_timeout"
        except errors.UserAlreadyParticipantError:
            return "already", "user_already_in_group"
        except errors.UserPrivacyRestrictedError:
            return "privacy", "user_privacy_restricted"
        except errors.FloodWaitError as e:
            return "flood_wait", f"wait_{getattr(e, 'seconds', 60)}s"
        except errors.PeerFloodError:
            return "peer_flood", "peer_flood_protection"
        except errors.ChannelPrivateError:
            return "not_found", "channel is private or not accessible"
        except errors.ChatAdminRequiredError:
            return "admin_required", "admin rights (invite_users) required"
        except Exception as e:
            return "failed", f"invite_error:{e.__class__.__name__}:{e}"

def add_member_resolve_sync(target: str, user_id_str: Optional[str], username: Optional[str]) -> Tuple[str, str]:
    status, msg = asyncio.run(add_member_resolve_async(target, user_id_str, username))
    print(f"[add_service] target={target} uid={user_id_str} uname={username} -> {status} ({msg})")
    return status, msg
