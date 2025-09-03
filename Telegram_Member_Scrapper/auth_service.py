from telethon import TelegramClient
import asyncio

api_id = 23638445
api_hash = '525333c16bfa3868e984e3dae44cabcb'

# Two sessions: one for scraping, one for adding
SCRAPE_SESSION = 'session_scrape'
ADD_SESSION = 'session_add'


async def start_login_async(session_name: str, phone_number: str):
	async with TelegramClient(session_name, api_id, api_hash) as client:
		# send code request
		return await client.send_code_request(phone_number)


async def complete_login_async(session_name: str, phone_number: str, code: str, password: str | None = None):
	async with TelegramClient(session_name, api_id, api_hash) as client:
		try:
			await client.sign_in(phone=phone_number, code=code)
			return True
		except Exception as e:
			from telethon.errors import SessionPasswordNeededError
			if isinstance(e, SessionPasswordNeededError):
				if password:
					await client.sign_in(password=password)
					return True
				raise
			raise


def start_login(session_name: str, phone_number: str):
	return asyncio.run(start_login_async(session_name, phone_number))


def complete_login(session_name: str, phone_number: str, code: str, password: str | None = None):
	return asyncio.run(complete_login_async(session_name, phone_number, code, password))
