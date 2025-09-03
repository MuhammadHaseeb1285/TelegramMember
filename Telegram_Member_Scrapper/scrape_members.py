from telethon import TelegramClient
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.tl.functions.channels import GetParticipantsRequest
from telethon.tl.types import InputPeerEmpty, ChannelParticipantsSearch, ChannelParticipantsRecent
from telethon.tl.functions.users import GetFullUserRequest
import asyncio
import csv
import time

api_id = 23638445
api_hash = '525333c16bfa3868e984e3dae44cabcb'
phone = '+923135575276'

async def scrape_members():
    async with TelegramClient('session_scrape', api_id, api_hash) as client:
        await client.start(phone=phone)

        print("Getting group/channel list...")
        result = await client(GetDialogsRequest(
            offset_date=None,
            offset_id=0,
            offset_peer=InputPeerEmpty(),
            limit=200,
            hash=0
        ))

        # Include all types of groups and channels, not just mega groups
        chats = [chat for chat in result.chats if hasattr(chat, 'participants_count') and chat.participants_count > 0]
        
        if not chats:
            print("❌ No groups or channels found.")
            return

        print("Select a group/channel:")
        for i, chat in enumerate(chats):
            chat_type = "[Group]" if getattr(chat, 'megagroup', False) else "[Channel]"
            participants_count = getattr(chat, 'participants_count', 'Unknown')
            print(f"{i}: {chat.title} {chat_type} ({participants_count} members)")
        
        try:
            g_index = int(input("Enter number: "))
            if g_index < 0 or g_index >= len(chats):
                print("❌ Invalid selection.")
                return
        except ValueError:
            print("❌ Please enter a valid number.")
            return

        target_chat = chats[g_index]
        print(f"📌 Target: {target_chat.title}")
        
        # Check chat properties
        megagroup = getattr(target_chat, 'megagroup', False)
        broadcast = getattr(target_chat, 'broadcast', False)
        participants_count = getattr(target_chat, 'participants_count', 0)
        
        print(f"ℹ️ megagroup={megagroup}, broadcast={broadcast}, participants_count={participants_count}")
        
        all_users = []
        
        # Try different methods to get members
        if megagroup:
            print("✅ This is a mega group. Members should be visible.")
            await scrape_mega_group_members(client, target_chat, all_users)
        elif broadcast:
            print("⚠️ This is a broadcast channel. Trying to get recent participants...")
            await scrape_broadcast_channel_members(client, target_chat, all_users)
        else:
            print("ℹ️ This is a regular group. Trying to get members...")
            await scrape_regular_group_members(client, target_chat, all_users)
        
        # Save results
        if all_users:
            save_members_to_csv(all_users)
            print(f"✅ Done. Total members saved: {len(all_users)} → members.csv")
        else:
            print("❌ No members could be scraped. The group/channel may have restricted access.")

async def scrape_mega_group_members(client, chat, all_users):
    """Scrape members from mega groups"""
    offset = 0
    limit = 200
    
    while True:
        try:
            participants = await client(GetParticipantsRequest(
                channel=chat,
                filter=ChannelParticipantsSearch(''),
                offset=offset,
                limit=limit,
                hash=0
            ))
            
            if not participants.users:
                break
                
            all_users.extend(participants.users)
            offset += len(participants.users)
            print(f"📊 Scraped {len(all_users)} members...")
            
            # Add small delay to avoid rate limiting
            await asyncio.sleep(1)
            
        except Exception as e:
            print(f"⚠️ Error getting participants: {e}")
            break

async def scrape_broadcast_channel_members(client, chat, all_users):
    """Try to get members from broadcast channels using different methods"""
    
    # Method 1: Try to get recent participants
    try:
        print("🔍 Trying to get recent participants...")
        participants = await client(GetParticipantsRequest(
            channel=chat,
            filter=ChannelParticipantsRecent(),
            offset=0,
            limit=200,
            hash=0
        ))
        
        if participants.users:
            all_users.extend(participants.users)
            print(f"✅ Found {len(participants.users)} recent participants")
        else:
            print("❌ No recent participants found")
            
    except Exception as e:
        print(f"⚠️ Could not get recent participants: {e}")
    
    # Method 2: Try A-Z search sweep
    if not all_users:
        print("🔎 Running A–Z/0–9 search sweep to discover more members...")
        await search_sweep_members(client, chat, all_users)
    
    # Method 3: Try to get from message history (if accessible)
    if not all_users:
        print("🔍 Trying to extract users from message history...")
        await extract_users_from_messages(client, chat, all_users)

async def scrape_regular_group_members(client, chat, all_users):
    """Scrape members from regular groups"""
    try:
        participants = await client(GetParticipantsRequest(
            channel=chat,
            filter=ChannelParticipantsSearch(''),
            offset=0,
            limit=200,
            hash=0
        ))
        
        if participants.users:
            all_users.extend(participants.users)
            print(f"✅ Found {len(participants.users)} members")
        else:
            print("❌ No members found")
            
    except Exception as e:
        print(f"⚠️ Error getting members: {e}")

async def search_sweep_members(client, chat, all_users):
    """Perform A-Z and 0-9 search sweep to find members"""
    search_chars = list('abcdefghijklmnopqrstuvwxyz0123456789')
    
    for char in search_chars:
        try:
            participants = await client(GetParticipantsRequest(
                channel=chat,
                filter=ChannelParticipantsSearch(char),
                offset=0,
                limit=200,
                hash=0
            ))
            
            if participants.users:
                # Filter out duplicates
                new_users = [u for u in participants.users if u.id not in [existing.id for existing in all_users]]
                all_users.extend(new_users)
                print(f"🔍 '{char}': Found {len(new_users)} new users (Total: {len(all_users)})")
            
            await asyncio.sleep(0.5)  # Small delay
            
        except Exception as e:
            print(f"⚠️ Search for '{char}' failed: {e}")
            continue

async def extract_users_from_messages(client, chat, all_users):
    """Try to extract users from message history"""
    try:
        messages = await client.get_messages(chat, limit=100)
        user_ids = set()
        
        for message in messages:
            if message.sender_id:
                user_ids.add(message.sender_id)
        
        if user_ids:
            print(f"📝 Found {len(user_ids)} unique users from message history")
            # Note: We can't get full user details without additional API calls
            # This is just for counting purposes
            
    except Exception as e:
        print(f"⚠️ Could not extract users from messages: {e}")

def save_members_to_csv(all_users):
    """Save members to CSV file"""
    with open("members.csv", "w", encoding="utf-8", newline='') as f:
        writer = csv.writer(f)
        writer.writerow(["username", "user_id", "access_hash", "name"])
        
        for user in all_users:
            username = user.username or ""
            name = f"{user.first_name or ''} {user.last_name or ''}".strip()
            writer.writerow([username, user.id, user.access_hash, name])

if __name__ == "__main__":
    asyncio.run(scrape_members())
