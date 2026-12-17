"""Synthetic text-read regression. Run: python -m scripts.test_text_tail"""
from pathlib import Path
from playwright.sync_api import sync_playwright
from browser import Browser

def main():
    with sync_playwright() as p:
        c=p.chromium.launch(headless=True,args=['--no-sandbox'])
        page=c.new_page()
        b=Browser(Path('/tmp')); b.page=page; b.open_voice_chat=lambda name:b.require_chat(name)
        html='<main id="main"><header>Fixture Chat</header><section id="stack"><div data-id="true_fixture_3"><span class="selectable-text">outgoing</span></div></section></main>'
        incoming='<div data-id="false_fixture_1"><span class="selectable-text">incoming A</span></div><div data-id="false_fixture_2"><span class="selectable-text">incoming B</span></div>'
        page.set_content(html)
        page.evaluate('(incoming)=>setTimeout(()=>document.querySelector("#stack").insertAdjacentHTML("afterbegin",incoming),850)',incoming)
        result=b.latest_text_messages('Fixture Chat',20)
        assert [m['text'] for m in result['messages']]==['incoming A','incoming B','outgoing'],result
        assert [m['direction'] for m in result['messages']]==['incoming','incoming','outgoing']
        page.set_content(html.replace('id="stack"','id="stack" style="display:flex;flex-direction:column-reverse"'))
        page.locator('#stack').evaluate("(el,incoming)=>el.insertAdjacentHTML('beforeend',incoming)",incoming)
        result=b.latest_text_messages('Fixture Chat',2)
        assert [m['text'] for m in result['messages']]==['incoming A','outgoing'],result
        page.set_content(html)
        page.evaluate("setInterval(()=>document.querySelector('.selectable-text').textContent=String(performance.now()),90)")
        assert b.latest_text_messages('Fixture Chat',1)['truncated']
        page.goto('about:blank')
        page.set_content(html)
        page.locator('#stack').evaluate("(el,incoming)=>el.insertAdjacentHTML('afterbegin',incoming)",incoming)
        def load_older(_name):
            page.evaluate("""()=>{
                const el=document.querySelector('#stack');
                el.insertAdjacentHTML('afterbegin','<div data-id="true_fixture_0"><span class="selectable-text">older</span></div>');
                el.querySelector('[data-id="false_fixture_1"] .selectable-text').style.display='none';
                el.querySelector('[data-id="false_fixture_2"] .selectable-text').style.display='none';
            }""")
            return True
        b.load_older_pilot_rows=load_older
        result=b.latest_text_messages('Fixture Chat',4)
        assert [m['text'] for m in result['messages']]==['older','incoming A','incoming B','outgoing'],result
        page.set_content('<main id="main"><header>Fixture Chat</header><div class="message-in"><div data-id="fixture_5"><span class="selectable-text">incoming wrapper</span></div></div></main>')
        assert b.latest_text_messages('Fixture Chat',1)['messages'][0]['direction']=='incoming'
        def geometry(address):
            page.set_content(f"""<main id="main" style="width:600px"><header>Fixture Chat</header>
            <div data-id="true_{address}_anchor"><span class="selectable-text">anchor</span></div>
            <div data-id="fixture_1" style="display:flex;justify-content:flex-start;padding-inline:40px">
              <div style="width:260px"><span class="selectable-text">left bubble</span></div></div>
            <div data-id="fixture_2" style="display:flex;justify-content:flex-end;padding-inline:40px">
              <div style="width:260px"><span class="selectable-text">right bubble</span></div></div>
            <div data-id="fixture_3" style="display:flex;justify-content:center">
              <div style="width:160px"><span class="selectable-text">center bubble</span></div></div>
            <div data-id="true_{address}_conflict" class="message-in" style="display:flex;justify-content:flex-start">
              <div style="width:160px"><span class="selectable-text">conflicting markers</span></div></div></main>""")
            return [x['direction'] for x in b.voice_selection_details('Fixture Chat',[],text_count=5)['messages']]
        assert geometry('10000001@lid')==['outgoing','incoming','outgoing','unknown','unknown']
        assert geometry('10000001@g.us')==['outgoing','unknown','unknown','unknown','unknown']
        def calibrated(outgoing=True):
            page.set_content("""<main id="main" style="width:600px"><header>Fixture Chat</header>
            <div data-id="false_known" style="display:flex;justify-content:flex-start;padding-inline:40px">
              <div style="width:160px"><span class="selectable-text">known incoming</span></div></div>
            <div data-id="true_known" style="display:flex;justify-content:flex-end;padding-inline:40px">
              <div style="width:160px"><span class="selectable-text">known outgoing</span></div></div>
            <div data-id="fixture_unknown" style="display:flex;justify-content:flex-start;padding-inline:40px">
              <div style="width:260px"><span class="selectable-text">unknown before fallback</span></div></div></main>""")
            if not outgoing:
                page.locator('[data-id="true_known"]').evaluate('e=>e.remove()')
            return b.voice_selection_details('Fixture Chat',[],text_count=3)['messages'][-1]['direction']
        assert calibrated()=='incoming'
        assert calibrated(False)=='unknown'
        c.close()
    print('PASS: delayed incoming texts, reverse DOM order, unstable history warning, and paged rows losing rendered text')

if __name__ == "__main__":
    main()
