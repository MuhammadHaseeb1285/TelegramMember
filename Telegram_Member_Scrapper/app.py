from flask import Flask, render_template, request, redirect, url_for, flash, jsonify
import csv
import os
import threading
import time
from datetime import datetime

from scrape_service import scrape_members_by_input_sync
from add_service import add_member_sync, add_member_resolve_sync, _normalize_dest
from auth_service import start_login, complete_login, SCRAPE_SESSION, ADD_SESSION

app = Flask(__name__)
app.secret_key = 'dev-key'

MEMBERS_CSV_PATH = 'members.csv'
_members_cache = []
_members_cache_mtime = None
_cache_lock = threading.Lock()

# scrape context
_scrape_members_cache = []             # last scraped/imported members from /scrape
_scrape_target_title = ''              # pretty name (NEVER used as destination)
_scrape_target_identifier = ''         # ORIGINAL username/link used for scraping (OK for destination)
_add_destination_identifier = ''       # explicit destination set via UI (recommended)
_scrape_add_status = {}                # user_id -> {status, message}

_add_all_thread = None
_add_all_lock = threading.Lock()

# auth context
_last_login_session = None
_last_login_phone = None

def _load_members_from_csv():
    members = []
    if not os.path.exists(MEMBERS_CSV_PATH):
        return members
    with open(MEMBERS_CSV_PATH, 'r', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            members.append({
                'username': (row.get('username', '') or '').strip(),
                'user_id': (row.get('user_id', '') or '').strip(),
                'access_hash': (row.get('access_hash', '') or '').strip(),
                'name': (row.get('name', '') or '').strip(),
            })
    return members

def _ensure_cache(force_reload: bool = False):
    global _members_cache, _members_cache_mtime
    with _cache_lock:
        mtime = os.path.getmtime(MEMBERS_CSV_PATH) if os.path.exists(MEMBERS_CSV_PATH) else None
        if force_reload or (_members_cache_mtime != mtime):
            _members_cache = _load_members_from_csv()
            _members_cache_mtime = mtime

def _filter_members(members, query: str):
    if not query:
        return members
    q = query.lower().strip()
    result = []
    for m in members:
        if (
            (m.get('username') and q in m['username'].lower()) or
            (m.get('name') and q in m['name'].lower()) or
            (m.get('user_id') and q in m['user_id'].lower())
        ):
            result.append(m)
    return result

@app.route('/')
def index():
    _ensure_cache()
    query = request.args.get('q', '').strip()
    page = max(int(request.args.get('page', '1') or 1), 1)
    per_page = min(max(int(request.args.get('per_page', '50') or 50), 10), 200)

    filtered = _filter_members(_members_cache, query)
    total = len(filtered)
    start = (page - 1) * per_page
    end = start + per_page
    page_items = filtered[start:end]

    return render_template(
        'index.html',
        members=page_items,
        total=total,
        page=page,
        per_page=per_page,
        query=query,
        last_updated=_members_cache_mtime and datetime.fromtimestamp(_members_cache_mtime).strftime('%Y-%m-%d %H:%M:%S')
    )

@app.route('/refresh', methods=['POST'])
def refresh():
    _ensure_cache(force_reload=True)
    return redirect(url_for('index'))

# On-demand scraper dashboard
@app.route('/scrape', methods=['GET', 'POST'])
def scrape_dashboard():
    global _scrape_members_cache, _scrape_target_title, _scrape_add_status, _scrape_target_identifier
    members = _scrape_members_cache
    target = _scrape_target_title
    note = ''
    if request.method == 'POST':
        target_input = (request.form.get('target') or '').strip()
        if target_input:
            members, resolved_title, note = scrape_members_by_input_sync(target_input)
            _scrape_members_cache = members
            _scrape_target_title = resolved_title or target_input
            _scrape_target_identifier = target_input  # keep original identifier for adding
            target = _scrape_target_title
            _scrape_add_status = {m['user_id']: {'status': 'ready', 'message': 'ready to add'} for m in members}
    return render_template(
        'scrape.html',
        members=members,
        target=target,
        note=note,
        add_status=_scrape_add_status,
        dest_identifier=_add_destination_identifier
    )

@app.route('/scrape/set_dest', methods=['POST'])
def set_destination():
    global _add_destination_identifier
    dest = (request.form.get('dest') or '').strip()
    if dest:
        _add_destination_identifier = dest
        flash('Destination saved: ' + dest, 'info')
    return redirect(url_for('scrape_dashboard'))

def _safe_add_one(target_identifier: str, uid: str, hashv: str, uname: str):
    try:
        # Prefer resolving by username/id (works without access_hash and tolerates bad ids)
        status, message = add_member_resolve_sync(target_identifier, uid, uname)
        if status == 'unresolvable' and uid and hashv:
            # Fallback to direct add if we do have numeric keys
            try:
                status, message = add_member_sync(target_identifier, int(uid), int(hashv))
            except Exception as _:
                pass
        return status, message
    except Exception as e:
        return 'failed', str(e)

def _background_add_all(target_identifier: str):
    global _scrape_members_cache, _scrape_add_status
    if not target_identifier:
        for m in list(_scrape_members_cache):
            uid = m.get('user_id')
            if uid:
                _scrape_add_status[uid] = {'status': 'failed', 'message': 'empty_destination'}
        return

    for m in list(_scrape_members_cache):
        uid = m.get('user_id')
        hashv = m.get('access_hash')
        uname = m.get('username') or ''

        if not uid or not hashv:
            if uid:
                _scrape_add_status[uid] = {'status': 'failed', 'message': 'missing user_id/access_hash'}
            continue

        _scrape_add_status[uid] = {'status': 'adding', 'message': 'inviting...'}

        status, message = _safe_add_one(target_identifier, uid, hashv, uname)

        _scrape_add_status[uid] = {'status': status, 'message': message}

        # Correct success bucket: 'added', not 'ok'
        if status in ('flood_wait', 'peer_flood'):
            time.sleep(30)
        elif status in ('added', 'already', 'privacy'):
            time.sleep(6)
        else:
            time.sleep(10)

@app.route('/scrape/add_all', methods=['POST'])
def add_all_route():
    global _add_all_thread, _add_destination_identifier, _scrape_members_cache
    if not _scrape_members_cache:
        # No scraped cache; try usernames_map.csv import on the fly
        try:
            import csv as _csv
            rows = []
            with open('usernames_map.csv', 'r', encoding='utf-8', newline='') as f:
                r = _csv.DictReader(f)
                for row in r:
                    rows.append({
                        'username': (row.get('username', '') or '').strip(),
                        'user_id': (row.get('user_id', '') or '').strip(),
                        'access_hash': '',
                        'name': (row.get('full_name') or (' '.join(filter(None, [row.get('first_name',''), row.get('last_name','')])))).strip(),
                    })
            if rows:
                _scrape_members_cache = rows
        except Exception:
            pass
    if not _scrape_members_cache:
        if request.is_json:
            return jsonify({'ok': False, 'error': 'no_members_cached'}), 400
        return redirect(url_for('scrape_dashboard'))

    incoming_dest = (
        (request.form.get('dest') if request.form else None) or
        ((request.get_json(silent=True) or {}).get('dest') if request.is_json else None)
    )
    if incoming_dest:
        _add_destination_identifier = incoming_dest.strip()

    target_identifier = _add_destination_identifier or _scrape_target_identifier

    # quick preflight: ensure ADD session is authorized
    try:
        import asyncio as _a
        from telethon import TelegramClient as _TC
        async def _auth_ok():
            async with _TC(ADD_SESSION, int(os.getenv("TG_API_ID","23638445")), os.getenv("TG_API_HASH","525333c16bfa3868e984e3dae44cabcb")) as c:
                return await c.is_user_authorized()
        authorized = _a.run(_auth_ok())
    except Exception:
        authorized = False

    if not authorized:
        if request.is_json:
            return jsonify({'ok': False, 'error': 'add_session_not_logged_in'}), 400
        flash('ADD session not logged in. Open Login and authenticate the add session.', 'error')
        return redirect(url_for('scrape_dashboard'))

    with _add_all_lock:
        if _add_all_thread is None or not _add_all_thread.is_alive():
            _add_all_thread = threading.Thread(
                target=_background_add_all,
                args=(target_identifier,),
                daemon=True
            )
            _add_all_thread.start()

    if request.is_json:
        return jsonify({'ok': True, 'started': True, 'target': target_identifier})
    return redirect(url_for('scrape_dashboard'))

@app.route('/scrape/status')
def scrape_status():
    return jsonify(_scrape_add_status)

@app.route('/auth', methods=['GET', 'POST'])
def auth_dashboard():
    global _last_login_session, _last_login_phone
    if request.method == 'POST':
        action = request.form.get('action')
        session = request.form.get('session')  # 'scrape' or 'add' (only for start)
        phone = (request.form.get('phone') or '').strip()
        code = (request.form.get('code') or '').strip()
        if action == 'start' and phone and session in ('scrape', 'add'):
            start_login(SCRAPE_SESSION if session == 'scrape' else ADD_SESSION, phone)
            _last_login_session = session
            _last_login_phone = phone
            flash('Code sent. Check Telegram and enter the code below.', 'info')
        elif action == 'complete' and _last_login_phone and code:
            password = (request.form.get('password') or '').strip() or None
            complete_login(
                SCRAPE_SESSION if _last_login_session == 'scrape' else ADD_SESSION,
                _last_login_phone,
                code,
                password
            )
            flash('Login successful.', 'success')
            _last_login_session = None
            _last_login_phone = None
    return render_template('auth.html')

# Quick diagnostic: verify ADD session + destination rights
@app.route('/debug/check_dest')
def debug_check_dest():
    import asyncio
    from telethon import TelegramClient, errors

    dest = (_add_destination_identifier or _scrape_target_identifier or '').strip()
    if not dest:
        return jsonify({"ok": False, "error": "no_destination_set"}), 400

    async def run():
        out = {"dest": dest}
        async with TelegramClient(ADD_SESSION, int(os.getenv("TG_API_ID","23638445")), os.getenv("TG_API_HASH","525333c16bfa3868e984e3dae44cabcb")) as c:
            if not await c.is_user_authorized():
                out["authorized"] = False
                return out
            out["authorized"] = True
            try:
                ent = await c.get_entity(_normalize_dest(dest))
                out["entity_type"] = ent.__class__.__name__
                out["megagroup"] = getattr(ent, "megagroup", None)
                out["broadcast"] = getattr(ent, "broadcast", None)
                from telethon.tl.functions.channels import GetParticipantRequest
                me = await c.get_me()
                part = await c(GetParticipantRequest(ent, me.id))
                out["role"] = part.participant.__class__.__name__
                rights = getattr(part.participant, "admin_rights", None)
                out["invite_users"] = bool(getattr(rights, "invite_users", False)) if rights else (out["role"]=="ChannelParticipantCreator")
            except errors.ChannelPrivateError:
                out["error"] = "channel_private_or_inaccessible"
            except Exception as e:
                out["error"] = f"{type(e).__name__}: {e}"
        return out

    return jsonify(asyncio.run(run()))

if __name__ == '__main__':
    app.run(host='127.0.0.1', port=5000, debug=True, threaded=True)
