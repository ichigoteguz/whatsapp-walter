"""
title: Walter in-chat approval
description: Show an owner-only confirmation dialog for an existing immutable Walter draft.
version: 0.1.0
"""

import asyncio
import json
import re
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from pydantic import BaseModel, Field


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Tools:
    class Valves(BaseModel):
        OWNER_USER_ID: str = Field(default='', description='The exact Open WebUI owner user ID.')
        AGENT_BEARER: str = Field(default='', description='Managed Open WebUI agent key. Private server setting.')
        UI_APPROVAL_KEY: str = Field(default='', description='Separate native approval credential. Private server setting.')

    def __init__(self):
        self.valves = self.Valves()

    def _request(self, draft_id, data=None):
        headers={'Authorization':'Bearer '+self.valves.AGENT_BEARER,
                 'X-Walter-UI-Approval':self.valves.UI_APPROVAL_KEY}
        payload=None
        if data is not None:
            payload=json.dumps(data).encode('utf-8')
            headers['Content-Type']='application/json'
        req=Request('http://127.0.0.1:8790/v1/ui-review/'+draft_id,data=payload,headers=headers)
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=8) as res:
            return json.loads(res.read(32768))

    async def confirm_walter_draft(self, draft_id: str, __user__: dict = None, __event_call__=None) -> str:
        """Ask the signed-in owner to approve one exact existing Walter draft. Never create or retry a draft here.
        :param draft_id: The existing draft ID returned by Walter.
        """
        user=__user__ or {}
        if not self.valves.OWNER_USER_ID or user.get('id')!=self.valves.OWNER_USER_ID or __event_call__ is None:
            return 'Owner confirmation is unavailable; nothing was sent.'
        if not re.fullmatch(r'[0-9a-f]{32}',draft_id or ''):
            return 'Invalid draft ID; nothing was sent.'
        try:
            preview=await asyncio.to_thread(self._request,draft_id)
        except Exception:
            return 'Draft is unavailable; nothing was sent.'
        quote=preview.get('quote')
        label='Quoted reply' if preview.get('op')=='reply' else 'New message'
        quote_line=('\nQuotes: '+(quote.get('excerpt') or quote.get('kind','message'))) if quote else ''
        text='To: '+preview['chat']+'\n'+label+quote_line+'\n\nMessage:\n'+preview['text']
        try:
            answer=await asyncio.wait_for(__event_call__({'type':'confirmation','data':{
                'title':'Approve exact WhatsApp '+label.lower()+'?', 'message':text}}),timeout=120)
        except Exception:
            return 'The approval dialog did not complete; nothing was sent.'
        if answer is not True:
            return 'Not approved; nothing was sent.'
        try:
            result=await asyncio.to_thread(self._request,draft_id,{'decision':'approve','digest':preview['digest']})
        except HTTPError as e:
            if e.code in (400,401,403,404,409):
                return 'Walter did not accept this approval. Check the existing draft; do not recreate it.'
            return 'Approval response is uncertain. Check the existing draft; do not retry.'
        except Exception:
            return 'Approval response is uncertain. Check the existing draft; do not retry.'
        return json.dumps(result)
