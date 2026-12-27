# Share the board behind a sign-in

`board share` puts the pages of every project on one permanent address of yours, reachable only after a Cloudflare sign-in. What the owner needs: a domain on Cloudflare.

## Steps, in this order

1. In **Zero Trust**, create a tunnel (cloudflared) and save its token into a file only you can read: `chmod 600 /home/you/board-token.txt`.
2. In **Access**, create an application for that address with one policy: allow only your own email, sign-in by one-time PIN.
3. **Only now** add the tunnel's public hostname; it points at `http://127.0.0.1:8089`. In its settings, turn on "Protect with Access" (Access: enforce), so the tunnel itself refuses requests without a valid sign-in.
4. Write `~/.config/project-board/share.json`:

        {"url": "https://board.example.com/", "tokenFile": "/home/you/board-token.txt", "port": 8089}

5. Run `board share`. `board where` shows the address; `board share --off` stops it again.

The order matters: the sign-in exists before the address is public, so the board is never readable by anybody else, not for a minute.

Doing it by API instead of the dashboard: a token with the account rights "Cloudflare Tunnel Edit", "Access: Apps and Policies Edit", "Access: Organizations, Identity Providers, and Groups Edit", and on the zone "DNS Edit" and "Zone Read". Never paste a token into a chat; the engine reads it from the file and shows nothing of it.

Inside your own Tailscale network, `board share --tailscale` works without any cloud setup. The `link` in `ring.json` should be the same address as `url`.
