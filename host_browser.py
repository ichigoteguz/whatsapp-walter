"""Local, allowlisted mailbox between Walter and its dedicated Windows browser.
Only the bridge container and the desktop user's helper may access this directory.
No listening socket, browser debugging port, profile copy, or agent-facing API.
"""
import json
import hashlib
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from browser import UIError, EXTENSIONS, FILE_LIMIT

AUDIO_EXTS = {'.ogg', '.opus', '.mp3', '.m4a', '.wav', '.webm', '.aac'}
MAX_AUDIO = 25 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024
OPS = {'status': 0, 'has_unread': 1, 'select_chat': 1, 'require_chat': 1,
       'rows': 1, 'inspect_voice': 1, 'pilot_window': 1, 'voice_probe': 2, 'latest_voice_id': 1, 'voice': 2, 'latest_incoming_voice': 1, 'voice_pair': 3, 'latest_voice_target': 2, 'latest_text_messages': 2, 'latest_voice_batch': 3, 'sidebar_diagnostic': 1, 'sidebar_layout': 0, 'dismiss_sidebar_intro': 0, 'sidebar_intro_state': 0, 'catalog': 2, 'recent': 2, 'media': 3, 'send': 3, 'probe_reply_preview': 2}
PUBLIC_ERRORS = {
    'WhatsApp search could not open the verified pilot chat',
    *('Selected chat header could not be verified:'+reason for reason in (
        'expected_header_present','other_header_visible','body_without_header','empty_main','main_missing','inspection_unavailable')),
    'No incoming voice notes loaded', 'Only one incoming voice note loaded',
    'WhatsApp did not offer Download for this message', 'WhatsApp did not start the download',
    'Unsupported media type', 'Unsupported downloaded file type',
    'Downloaded file is empty or exceeds 25 MiB', 'Original message is not visible',
    'Chat not uniquely visible in sidebar', 'Ambiguous chat header', 'Chrome is not linked',
    'WhatsApp chat list is unavailable', 'More than one WhatsApp chat has that name',
    'Could not verify a unique WhatsApp chat within the current search limit',
    'Chat not found in the WhatsApp sidebar', 'WhatsApp chat list changed; try again',
    'WhatsApp did not open the selected sidebar row', 'Selected chat header could not be verified',
    'WhatsApp sidebar target could not be evaluated', 'WhatsApp sidebar target was obstructed', 'WhatsApp sidebar target was obstructed by a page overlay',
    'No incoming voice note is visible', 'Voice message identity could not be verified',
    'Verified voice note could not be downloaded',
    'Previous voice note is not uniquely visible', 'Exactly two new incoming voice notes were not verified',
}
STATES = {'offline', 'linked', 'relink_required', 'browser_unsupported', 'loading', 'idle'}


def atomic_json(path, obj):
    tmp = path.with_name(path.name + '.tmp')
    data = json.dumps(obj, ensure_ascii=True).encode()
    if len(data) > MAX_JSON:
        raise UIError('Local browser response exceeds limit')
    with tmp.open('xb') as f:
        f.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def get_json(path):
    if path.is_symlink() or not path.is_file():
        raise UIError('Unexpected local browser file')
    with path.open('rb') as f:
        data = f.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise UIError('Local browser response exceeds limit')
    return json.loads(data)


class HostBrowser:
    def __init__(self, root):
        self.root = Path(root)

    def close(self):
        # The independently supervised Windows profile must stay open.
        pass

    def _ask(self, ident, op, args, timeout):
        request = self.root / f'req-{ident}.json'
        result = self.root / f'res-{ident}.json'
        end = time.monotonic() + timeout
        try:
            atomic_json(request, {'op': op, 'args': args, 'deadline': time.time()+timeout})
            while time.monotonic() < end:
                if result.is_file():
                    data = get_json(result)
                    if not isinstance(data, dict) or data.get('ok') is not True:
                        raise UIError(data['error'] if isinstance(data,dict) and data.get('error') in PUBLIC_ERRORS else 'Dedicated Chrome could not complete the request')
                    return data.get('value')
                time.sleep(.10)
            raise UIError('Dedicated Chrome helper did not respond')
        finally:
            request.unlink(missing_ok=True)
            result.unlink(missing_ok=True)

    def _call(self, op, *args):
        return self._ask(uuid.uuid4().hex, op, args, 3 if op == 'status' else 30)

    def pilot_window(self, name):
        return self._call('pilot_window', name)

    def status(self):
        s = self._call('status')
        return s if isinstance(s, str) and s in STATES else 'offline'

    def qr(self):
        raise UIError('Use the QR on the dedicated Chrome window on CLX.')

    def has_unread(self, name):
        return self._call('has_unread', name)

    def select_chat(self, name):
        self._call('select_chat', name)

    def require_chat(self, name):
        self._call('require_chat', name)

    def rows(self, name):
        return self._call('rows', name)

    def send(self, name, body, reply):
        self._call('send', name, body, reply)

    def catalog(self, limit, query):
        return self._call('catalog', str(limit), query)

    def recent(self, name, limit):
        return self._call('recent', name, str(limit))

    def media(self, name, source, kind, where):
        ident = uuid.uuid4().hex
        ext = self._ask(ident, 'media', (name, source, kind), 30)
        if ext not in EXTENSIONS.get(kind, set()):
            raise UIError('Invalid media type from dedicated Chrome')
        src = self.root / ('media-'+ident+ext)
        dst = where.with_suffix(ext)
        try:
            if src.is_symlink() or not src.is_file() or not 0 < src.stat().st_size <= FILE_LIMIT:
                raise UIError('Invalid media file from dedicated Chrome')
            with src.open('rb') as data, dst.open('xb') as out:
                shutil.copyfileobj(data, out)
            return dst
        finally:
            src.unlink(missing_ok=True)

    def latest_incoming_voice(self, name, where):
        ident=uuid.uuid4().hex
        info=self._ask(ident,'latest_incoming_voice',(name,),30)
        if not isinstance(info,dict) or info.get('ext') not in AUDIO_EXTS:
            raise UIError('Invalid local audio response')
        src=self.root / ('media-'+ident+info['ext'])
        out=where.with_suffix(info['ext'])
        try:
            source=info.get('source')
            if not isinstance(source,str) or not re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII):
                raise UIError('Voice message identity could not be verified')
            if src.is_symlink() or not src.is_file() or not 0 < src.stat().st_size <= MAX_AUDIO:
                raise UIError('Invalid local audio response')
            with src.open('rb') as data,out.open('xb') as dst:
                shutil.copyfileobj(data,dst)
            return source,out
        finally:
            src.unlink(missing_ok=True)

    def latest_text_messages(self,name,count):
        if type(count) is not int or not 1<=count<=50:
            raise UIError('Invalid message count')
        out=self._call('latest_text_messages',name,str(count))
        if (not isinstance(out,dict) or type(out.get('truncated')) is not bool or
                not isinstance(out.get('messages'),list) or len(out['messages'])>count):
            raise UIError('Invalid local text response')
        msgs=[]
        for m in out['messages']:
            if (not isinstance(m,dict) or m.get('direction') not in ('incoming','outgoing','unknown') or
                    not isinstance(m.get('text'),str) or not m['text'].strip() or len(m['text'])>4000):
                raise UIError('Invalid local text response')
            msgs.append({'text':m['text'],'direction':m['direction']}|self._sent_at(m))
        return {'messages':msgs,'truncated':out['truncated']}

    def latest_voice_target(self,name,canonical):
        x=self._call('latest_voice_target',name,canonical)
        if not isinstance(x,dict) or not self._voice_identity(x,canonical):
            raise UIError('Voice message identity could not be verified')
        return {k:x[k] for k in ('message_id','source_id')}|self._sent_at(x)

    @staticmethod
    def _sent_at(x):
        stamp=x.get('sent_at')
        if not isinstance(stamp,str) or not 0<len(stamp)<=120 or not stamp.isprintable():
            return {}
        fields={'sent_at':stamp}
        date=x.get('sent_date')
        zone=x.get('sent_timezone')
        if isinstance(date,str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',date):
            from datetime import date as calendar_date
            try:
                fields['sent_date']=calendar_date.fromisoformat(date).isoformat()
            except ValueError:
                pass
        if isinstance(zone,str) and len(zone)<=80 and re.fullmatch(r'[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)*',zone):
            fields['sent_timezone']=zone
        return fields

    @staticmethod
    def _voice_identity(x,canonical):
        source=x.get('source_id')
        return (isinstance(source,str) and re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII) and
                x.get('message_id')=='walter-msg:'+hashlib.sha256((canonical+'\0'+source).encode()).hexdigest())

    def voice_pair(self, name, anchor, where, canonical):
        ident=uuid.uuid4().hex
        slots=self._ask(ident,'voice_pair',(name,anchor,canonical),48)
        return self._voice_slots(ident,slots,where,2,2)

    def latest_voice_batch(self,name,count,where,canonical):
        if type(count) is not int or not 1<=count<=20:
            raise UIError('Invalid message count')
        ident=uuid.uuid4().hex
        x=self._ask(ident,'latest_voice_batch',(name,str(count),canonical),112)
        if (not isinstance(x,dict) or not isinstance(x.get('slots'),list) or
                any(not isinstance(slot,dict) or not self._voice_identity(slot,canonical) for slot in x['slots']) or
                not isinstance(x.get('context'),list) or len(x['context'])>200 or
                type(x.get('context_truncated')) is not bool):
            raise UIError('Invalid local audio response')
        context=[]
        last=1
        for entry in x['context']:
            if (not isinstance(entry,dict) or type(entry.get('after_note_position')) is not int or
                    not last<=entry['after_note_position']<len(x['slots']) or
                    entry.get('direction') not in ('incoming','outgoing','unknown') or
                    not isinstance(entry.get('text'),str) or not entry['text'].strip() or len(entry['text'])>4000):
                raise UIError('Invalid local audio response')
            last=entry['after_note_position']
            context.append({k:entry[k] for k in ('after_note_position','direction','text')}|self._sent_at(entry))
        slots=self._voice_slots(ident,x['slots'],where,1,count)
        return {'slots':slots,'context':context,'context_truncated':x['context_truncated']}

    def _voice_slots(self,ident,slots,where,minimum,maximum):
        if (not isinstance(slots,list) or not minimum<=len(slots)<=maximum or any(
                not isinstance(x,dict) or not re.fullmatch(r'walter-msg:[a-f0-9]{64}',str(x.get('message_id',''))) or
                (x.get('ext') is not None and x.get('ext') not in AUDIO_EXTS) for x in slots)
                or len({x['message_id'] for x in slots})!=len(slots)):
            raise UIError('Invalid local audio response')
        result=[]
        for i,x in enumerate(slots):
            ext=x.get('ext')
            item={'message_id':x['message_id'],'path':None}|self._sent_at(x)
            source=x.get('source_id')
            if isinstance(source,str) and re.fullmatch(r'[\w@.:+\-]{1,300}',source,re.ASCII):
                item['source_id']=source
            result.append(item)
            if ext is None:
                known={'message_not_visible','readiness_control','menu_open_failed',
                       'download_not_offered','download_not_started','download_type',
                       'download_save_failed','download_size','download_unknown','menu_stale','menu_ambiguous'}
                reason=x.get('failure_reason')
                item['failure_reason']=reason if isinstance(reason,str) and reason in known else 'download_unknown'
                continue
            src=self.root / f'pair-{ident}-{i}{ext}'
            dst=where / f'note-{i}{ext}'
            try:
                if src.is_symlink() or not src.is_file() or not 0 < src.stat().st_size <= MAX_AUDIO:
                    continue
                with src.open('rb') as data, dst.open('xb') as out:
                    shutil.copyfileobj(data,out)
                item['path']=dst
            finally:
                src.unlink(missing_ok=True)
        return result

    def voice(self, name, source, where):
        ident = uuid.uuid4().hex
        ext = self._ask(ident, 'voice', (name, source), 18)
        if ext not in AUDIO_EXTS:
            raise UIError('Invalid audio type from dedicated Chrome')
        src = self.root / ('voice-'+ident+ext)
        dst = where.with_suffix(ext)
        try:
            if src.is_symlink() or not src.is_file() or src.stat().st_size > MAX_AUDIO:
                raise UIError('Invalid voice file from dedicated Chrome')
            with src.open('rb') as audio, dst.open('wb') as out:
                shutil.copyfileobj(audio, out)
            return dst
        finally:
            src.unlink(missing_ok=True)


def serve_one(root, browser, *, allowed_ops=None):
    for path in sorted(root.glob('req-*.json'))[:16]:
        m = re.fullmatch(r'req-([0-9a-f]{32})\.json', path.name)
        if not m or path.is_symlink():
            continue
        ident = m[1]
        work = root / f'work-{ident}.json'
        # Claim and consume before dispatch. Never replay a claimed send.
        if work.exists():
            continue
        try:
            path.rename(work)
        except OSError:
            continue
        answer = root / f'res-{ident}.json'
        active = False
        try:
            req = get_json(work)
            op, args, deadline = req['op'], req['args'], req['deadline']
            if (op not in OPS or (allowed_ops is not None and op not in allowed_ops)
                    or not isinstance(args, list) or len(args) != OPS[op]
                    or type(deadline) not in (int, float)
                    or not 0 < deadline-time.time() <= (114 if op=='latest_voice_batch' else 50 if op=='voice_pair' else 34)
                    or any(x is not None and (type(x) is not str or not (0 if op=='catalog' else 1) <= len(x) <= 8000)
                           for x in args)):
                raise UIError('Invalid or expired local browser request')
            if op == 'probe_reply_preview' and (allowed_ops is None or op not in allowed_ops):
                raise UIError('Invalid or expired local browser request')
            active = op in ('probe_reply_preview','catalog','recent','media','send','latest_incoming_voice','voice_pair','latest_voice_target','latest_voice_batch','latest_text_messages','sidebar_diagnostic','sidebar_layout','dismiss_sidebar_intro','sidebar_intro_state')
            if active:
                browser.prepare_action()
            elif op != 'status' and browser.status() != 'linked':
                raise UIError('Chrome is not linked')
            if not time.time() < deadline:
                raise UIError('Expired local browser request')
            if op == 'catalog':
                limit,query=args
                if not isinstance(limit,str) or not re.fullmatch(r'[0-9]{1,3}',limit) or not 1<=int(limit)<=101 or not isinstance(query,str) or len(query)>120:
                    raise UIError('Invalid chat lookup')
                value=browser.catalog(int(limit),query)
            elif op == 'recent':
                name, limit = args
                if not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 25:
                    raise UIError('Invalid message count')
                value = browser.recent(name, int(limit))
            elif op == 'media':
                name, source, kind = args
                if kind not in EXTENSIONS:
                    raise UIError('Unsupported media type')
                value = browser.media(name, source, kind, root / f'media-{ident}').suffix
            elif op == 'latest_incoming_voice':
                source,dst = browser.latest_incoming_voice(args[0],root / f'media-{ident}')
                value={'source':source,'ext':dst.suffix}
            elif op == 'latest_text_messages':
                name,count=args
                if not isinstance(count,str) or not count.isascii() or not count.isdigit() or not 1<=int(count)<=50:
                    raise UIError('Invalid message count')
                value=browser.latest_text_messages(name,int(count))
            elif op == 'latest_voice_batch':
                name,count,canonical=args
                if not isinstance(count,str) or not count.isascii() or not count.isdigit() or not 1<=int(count)<=20:
                    raise UIError('Invalid message count')
                value=browser.latest_voice_batch(name,int(count),root / f'pair-{ident}',canonical)
            elif op == 'voice_pair':
                value=browser.voice_pair(args[0],args[1],root / f'pair-{ident}',args[2])
            elif op == 'voice':
                dst = browser.voice(*args, root / f'voice-{ident}')
                value = dst.suffix
                if value not in AUDIO_EXTS:
                    raise UIError('Invalid audio type')
            else:
                value = getattr(browser, op)(*args)
            atomic_json(answer, {'ok': True, 'value': value})
        except Exception as exc:
            # No WhatsApp contents, identifiers, or browser diagnostics go into logs.
            try:
                atomic_json(answer, {'ok': False, 'error': str(exc) if isinstance(exc,UIError) and str(exc) in PUBLIC_ERRORS else None})
            except (OSError, UIError):
                pass
        finally:
            if active:
                try: browser.park()
                except Exception: browser.close()
            work.unlink(missing_ok=True)
        return True
    return False


def prune(root):
    pattern = r'(?:req|res|work)-[0-9a-f]{32}\.json(?:\.tmp)?|(?:(?:voice|media)-[0-9a-f]{32}|pair-[0-9a-f]{32}-(?:[0-9]|1[0-9]))\.[a-z0-9]+'
    cutoff = time.time()-120
    for p in root.iterdir():
        try:
            if re.fullmatch(pattern, p.name) and p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass
