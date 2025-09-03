from telethon import TelegramClient
from telethon.tl.functions.messages import GetDialogsRequest
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.types import InputPeerEmpty
import asyncio

api_id = 23638445
api_hash = '525333c16bfa3868e984e3dae44cabcb'
phone = '+923135575276'

async def find_public_groups():
    async with TelegramClient('session_scrape', api_id, api_hash) as client:
        await client.start(phone=phone)
        print("🔑 Logged in successfully!")

        print("📋 Analyzing all groups and channels...")
        result = await client(GetDialogsRequest(
            offset_date=None,
            offset_id=0,
            offset_peer=InputPeerEmpty(),
            limit=200,
            hash=0
        ))

        public_groups = []
        public_channels = []
        private_groups = []
        private_channels = []

        for chat in result.chats:
            username = getattr(chat, 'username', None)
            megagroup = getattr(chat, 'megagroup', False)
            broadcast = getattr(chat, 'broadcast', False)
            participants_count = getattr(chat, 'participants_count', 0) or 0
            
            chat_info = {
                'title': getattr(chat, 'title', str(chat)),
                'username': username,
                'participants_count': participants_count,
                'megagroup': megagroup,
                'broadcast': broadcast
            }
            
            if username:  # Public
                if megagroup:
                    public_groups.append(chat_info)
                elif broadcast:
                    public_channels.append(chat_info)
            else:  # Private
                if megagroup:
                    private_groups.append(chat_info)
                elif broadcast:
                    private_channels.append(chat_info)

        print("\n" + "="*60)
        print("📊 ANALYSIS RESULTS")
        print("="*60)
        
        print(f"\n🌐 PUBLIC GROUPS (Best for scraping): {len(public_groups)}")
        if public_groups:
            for i, group in enumerate(public_groups):
                print(f"  {i+1}. {group['title']}")
                print(f"     Username: @{group['username']}")
                print(f"     Members: {group['participants_count']:,}")
                print(f"     Type: {'Mega Group' if group['megagroup'] else 'Regular Group'}")
                print()
        else:
            print("  ❌ No public groups found")
        
        print(f"\n🌐 PUBLIC CHANNELS: {len(public_channels)}")
        if public_channels:
            for i, channel in enumerate(public_channels):
                print(f"  {i+1}. {channel['title']}")
                print(f"     Username: @{channel['username']}")
                print(f"     Members: {channel['participants_count']:,}")
                print()
        else:
            print("  ❌ No public channels found")
        
        print(f"\n🔒 PRIVATE GROUPS: {len(private_groups)}")
        if private_groups:
            for i, group in enumerate(private_groups):
                print(f"  {i+1}. {group['title']}")
                print(f"     Members: {group['participants_count']:,}")
                print(f"     Type: {'Mega Group' if group['megagroup'] else 'Regular Group'}")
                print()
        else:
            print("  ❌ No private groups found")
        
        print(f"\n🔒 PRIVATE CHANNELS: {len(private_channels)}")
        if private_channels:
            for i, channel in enumerate(private_channels):
                print(f"  {i+1}. {channel['title']}")
                print(f"     Members: {channel['participants_count']:,}")
                print()
        else:
            print("  ❌ No private channels found")

        print("\n" + "="*60)
        print("💡 RECOMMENDATIONS")
        print("="*60)
        
        if public_groups:
            print("✅ BEST OPTIONS for member scraping:")
            for group in public_groups[:3]:  # Top 3
                print(f"   • @{group['username']} - {group['title']}")
                print(f"     ({group['participants_count']:,} members)")
            
            print("\n🔍 To scrape from these groups, use:")
            print("   python scrape_members_advanced.py")
            print("   Then select a public group from the list")
        
        if not public_groups and public_channels:
            print("⚠️ No public groups found, but you can try public channels:")
            print("   Note: Channels may have restricted member access")
        
        if not public_groups and not public_channels:
            print("❌ No public groups or channels found.")
            print("   You may need to:")
            print("   • Join some public groups first")
            print("   • Ask admins to make groups public")
            print("   • Use private group methods (limited success)")

if __name__ == "__main__":
    asyncio.run(find_public_groups())
