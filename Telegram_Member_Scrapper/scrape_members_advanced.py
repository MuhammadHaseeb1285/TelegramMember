from telethon import TelegramClient, errors
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.tl.functions.channels import GetParticipantsRequest, JoinChannelRequest, GetFullChannelRequest
from telethon.tl.types import InputPeerEmpty, ChannelParticipantsSearch, ChannelParticipantsRecent
from telethon.tl.functions.users import GetFullUserRequest
import asyncio
import csv
import time
import re

api_id = 23638445
api_hash = '525333c16bfa3868e984e3dae44cabcb'
phone = '+923135575276'

async def scrape_members_advanced():
    async with TelegramClient('session_scrape', api_id, api_hash) as client:
        await client.start(phone=phone)
        print("🔑 Logged in successfully!")

        # Get all dialogs
        print("📋 Getting group/channel list...")
        result = await client(GetDialogsRequest(
            offset_date=None,
            offset_id=0,
            offset_peer=InputPeerEmpty(),
            limit=200,
            hash=0
        ))

        # Collect chats with public/private info; don't rely on participants_count
        chats = []
        for chat in result.chats:
            username = getattr(chat, 'username', None)
            is_public = bool(username)
            chats.append((chat, username, is_public))

        if not chats:
            print("❌ No groups or channels found.")
            return

        print("Select a group/channel to scrape:")
        for i, (chat, username, is_public) in enumerate(chats):
            chat_type = "[Group]" if getattr(chat, 'megagroup', False) else "[Channel]"
            participants_count = (getattr(chat, 'participants_count', 0) or 0)
            public_status = "🌐" if is_public else "🔒"
            print(f"{i}: {public_status} {getattr(chat, 'title', str(chat))} {chat_type} ({participants_count} members)")

        try:
            g_index = int(input("Enter number: "))
            if g_index < 0 or g_index >= len(chats):
                print("❌ Invalid selection.")
                return
        except ValueError:
            print("❌ Please enter a valid number.")
            return

        target_chat, username, is_public = chats[g_index]
        print(f"📌 Target: {getattr(target_chat, 'title', str(target_chat))}")
        
        # Analyze chat properties
        megagroup = getattr(target_chat, 'megagroup', False)
        broadcast = getattr(target_chat, 'broadcast', False)
        participants_count = (getattr(target_chat, 'participants_count', 0) or 0)
        
        print(f"ℹ️ Type: {'Mega Group' if megagroup else 'Regular Group' if not broadcast else 'Broadcast Channel'}")
        print(f"ℹ️ Public: {'Yes' if is_public else 'No'}")
        print(f"ℹ️ Members: {participants_count}")
        
        all_users = []
        
        # Try different scraping methods based on chat type
        if megagroup:
            print("✅ Mega group detected. Attempting to scrape members...")
            await scrape_mega_group_members(client, target_chat, all_users)
        elif broadcast and is_public:
            print("🌐 Public broadcast channel detected. Trying to join and scrape...")
            await scrape_public_broadcast_channel(client, target_chat, username, all_users)
        elif not broadcast and is_public:
            print("🌐 Public group detected. Trying to join and scrape...")
            await scrape_public_group(client, target_chat, username, all_users)
        else:
            print("🔒 Private group/channel detected. Trying limited methods...")
            await scrape_private_chat(client, target_chat, all_users)
        
        # Save results
        if all_users:
            save_members_to_csv(all_users)
            print(f"✅ Done. Total members saved: {len(all_users)} → members.csv")
        else:
            print("❌ No members could be scraped.")
            print("💡 Tips:")
            print("   - Try selecting a public mega group for best results")
            print("   - Some channels restrict member visibility to admins only")
            print("   - Consider asking an admin for member list access")

async def scrape_mega_group_members(client, chat, all_users):
    """Scrape members from mega groups"""
    print("🔍 Method 1: Direct participant enumeration...")
    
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
            
            await asyncio.sleep(1)  # Rate limiting
            
        except Exception as e:
            print(f"⚠️ Error getting participants: {e}")
            break

async def scrape_public_broadcast_channel(client, chat, username, all_users):
    """Try to scrape members from public broadcast channels"""
    
    # Try to join the channel first
    try:
        print(f"🔗 Attempting to join @{username}...")
        await client(JoinChannelRequest(username))
        print("✅ Successfully joined the channel!")
        
        # Now try to get participants
        await scrape_channel_participants(client, chat, all_users)
        
    except errors.UserAlreadyParticipantError:
        print("✅ Already a member of this channel")
        await scrape_channel_participants(client, chat, all_users)
        
    except Exception as e:
        print(f"❌ Could not join channel: {e}")
        # Try without joining
        await scrape_channel_participants(client, chat, all_users)

async def scrape_public_group(client, chat, username, all_users):
    """Try to scrape members from public groups"""
    
    try:
        print(f"🔗 Attempting to join @{username}...")
        await client(JoinChannelRequest(username))
        print("✅ Successfully joined the group!")
        
        # Now try to get participants
        await scrape_group_participants(client, chat, all_users)
        
    except errors.UserAlreadyParticipantError:
        print("✅ Already a member of this group")
        await scrape_group_participants(client, chat, all_users)
        
    except Exception as e:
        print(f"❌ Could not join group: {e}")
        # Try without joining
        await scrape_group_participants(client, chat, all_users)

async def scrape_channel_participants(client, chat, all_users):
    """Try multiple methods to get channel participants"""
    
    # Method 1: Recent participants
    try:
        print("🔍 Method 1: Getting recent participants...")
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
        print(f"⚠️ Recent participants method failed: {e}")
    
    # Method 2: A-Z search sweep
    if not all_users:
        print("🔍 Method 2: Running A-Z search sweep...")
        await search_sweep_members(client, chat, all_users)
    
    # Method 3: Try to get from channel info
    if not all_users:
        print("🔍 Method 3: Checking channel info...")
        try:
            full_channel = await client(GetFullChannelRequest(chat))
            if hasattr(full_channel.full_chat, 'participants_count'):
                print(f"ℹ️ Channel has {full_channel.full_chat.participants_count} participants")
                print("⚠️ But member list is not accessible (admin-only)")
        except Exception as e:
            print(f"⚠️ Could not get channel info: {e}")

async def scrape_group_participants(client, chat, all_users):
    """Try to get group participants"""
    
    try:
        print("🔍 Getting group participants...")
        participants = await client(GetParticipantsRequest(
            channel=chat,
            filter=ChannelParticipantsSearch(''),
            offset=0,
            limit=200,
            hash=0
        ))
        
        if participants.users:
            all_users.extend(participants.users)
            print(f"✅ Found {len(participants.users)} participants")
        else:
            print("❌ No participants found")
            
    except Exception as e:
        print(f"⚠️ Error getting participants: {e}")

async def scrape_private_chat(client, chat, all_users):
    """Try limited methods for private chats"""
    
    print("🔍 Trying limited methods for private chat...")
    
    # Try recent participants
    try:
        participants = await client(GetParticipantsRequest(
            channel=chat,
            filter=ChannelParticipantsRecent(),
            offset=0,
            limit=50,
            hash=0
        ))
        
        if participants.users:
            all_users.extend(participants.users)
            print(f"✅ Found {len(participants.users)} recent participants")
            
    except Exception as e:
        print(f"⚠️ Recent participants method failed: {e}")
    
    # Try A-Z search with limited scope
    if not all_users:
        print("🔍 Trying limited A-Z search...")
        await search_sweep_members(client, chat, all_users, limit_chars=10)

async def search_sweep_members(client, chat, all_users, limit_chars=None):
    """Perform A-Z and 0-9 search sweep to find members"""
    search_chars = list('abcdefghijklmnopqrstuvwxyz0123456789')
    
    if limit_chars:
        search_chars = search_chars[:limit_chars]
        print(f"🔍 Limited search sweep (first {limit_chars} characters)")
    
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
    asyncio.run(scrape_members_advanced())
