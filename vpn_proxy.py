"""Narrow TLS relay for one OpenVPN client; never reads or records HTTP contents."""
import argparse
import asyncio
import ipaddress
import ssl

def private_v4(value):
    addr = ipaddress.IPv4Address(value)
    if not any(addr in ipaddress.ip_network(block) for block in
               ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise argparse.ArgumentTypeError("Use a private IPv4 address")
    return str(addr)

async def copy(src, dst):
    while data := await asyncio.wait_for(src.read(65536), timeout=90):
        dst.write(data)
        await asyncio.wait_for(dst.drain(), timeout=10)

async def main(args):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(args.cert, args.key)
    cap = asyncio.Semaphore(8)

    async def client(reader, writer):
        upstream = None
        try:
            peer = writer.get_extra_info("peername")
            if not peer or peer[0] != args.client or cap.locked():
                return
            async with cap:
                # Match the original TCP source first, never X-Forwarded-For.
                await writer.start_tls(ctx, ssl_handshake_timeout=5)
                incoming, upstream = await asyncio.wait_for(
                    asyncio.open_connection("127.0.0.1", 8790), timeout=5)
                tasks = [asyncio.create_task(copy(reader, upstream)),
                         asyncio.create_task(copy(incoming, writer))]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in pending:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (TimeoutError, ConnectionError, OSError):
            pass
        finally:
            for w in (upstream, writer):
                if w is not None:
                    w.close()

    server = await asyncio.start_server(client, args.bind, 8448, backlog=16)
    async with server:
        await server.serve_forever()

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bind", type=private_v4, required=True)
    p.add_argument("--client", type=private_v4, required=True)
    p.add_argument("--cert", required=True)
    p.add_argument("--key", required=True)
    asyncio.run(main(p.parse_args()))
