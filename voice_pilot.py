"""Bounded, no-backfill, one-note voice pilot."""
import time
import uuid


def after_anchor(window, anchor):
    offsets = [n for n,r in enumerate(window) if r.get('id') == anchor]
    if len(offsets) != 1:
        return None
    return window[offsets[0]+1:]


def poll_voice_pilot(ctx, browser):
    with ctx.db() as c:
        until=ctx.get(c,'pilot_until',0)
        chat=ctx.get(c,'pilot_chat','')
        anchor=ctx.get(c,'pilot_anchor','')
        ident=ctx.get(c,'pilot_item','')
    if not chat or not anchor or time.time()>=until:
        return
    if ident:
        with ctx.db() as c:
            r=c.execute("SELECT source FROM items WHERE id=? AND chat=? AND state='audio_pending' AND next<=?",
                        (ident,chat,int(time.time()))).fetchone()
        if r:
            try:
                audio=browser.voice(chat,r['source'],ctx.P/'audio'/ident)
                with ctx.db() as c:
                    c.execute("UPDATE items SET audio=?,state='transcript_pending',tries=0,next=0 WHERE id=? AND state='audio_pending'",
                              (audio.name,ident))
                    ctx.event(c,'item.audio',ident,chat)
            except Exception:
                ctx.retry({'id':ident,'tries':_tries(ctx,ident),'chat':chat},'audio_pending','audio_failed')
        return
    window=browser.pilot_window(chat)
    new=after_anchor(window,anchor)
    if new is None:
        # Do not guess if WhatsApp virtualizes or replaces the baseline.
        ctx.STATE['pilot_anchor_missing']=True
        return
    ctx.STATE.pop('pilot_anchor_missing',None)
    if not new:
        return
    chosen=next((r for r in new if r['voice']),None)
    with ctx.db() as c:
        if (ctx.get(c,'pilot_item') or ctx.get(c,'pilot_anchor') != anchor
                or time.time()>=ctx.get(c,'pilot_until',0)):
            return
        ctx.put(c,'pilot_anchor',new[-1]['id'])
        if chosen:
            ident=uuid.uuid4().hex
            c.execute("INSERT INTO items(id,chat,source,kind,state,created) VALUES(?,?,?,'voice','audio_pending',?)",
                      (ident,chat,chosen['id'],int(time.time())))
            ctx.put(c,'pilot_item',ident)
            ctx.event(c,'item.new',ident,chat)


def _tries(ctx, ident):
    with ctx.db() as c:
        row=c.execute('SELECT tries FROM items WHERE id=?',(ident,)).fetchone()
        return int(row[0]) if row else 8
