# Moments: installation

Moments lets you jot a line, stamped with the time, into today's Trilium day note from your phone or any PC, without opening Trilium. Each line goes into a **Moments** list directly below the Task Manager's "Tasks due" block.

```
Tasks due        (Task Manager, unchanged)
Moments          (new: 09:12 - ..., 11:20 - ...)
your own notes
Task log         (Task Manager, unchanged)
```

It is one Python file (`moments.py`, standard library only) that runs on the apps server beside Trilium. It talks to Trilium through ETAPI, and your phone reaches it over Tailscale. The ETAPI token stays on the server. The web page can only **add a line** and **read today's list**.

**What you need:** Trilium running on the apps server (port 8080, as at present), Python 3.8 or newer (Ubuntu has it), and Tailscale on the server and the phone. The commands below assume the service user `dhollingworth`. Change it if yours differs.

---

## 1. Create an ETAPI token

In Trilium: **Options → ETAPI → Create new ETAPI token**. Name it "Moments", and copy the token shown (you only see it once).

## 2. Put the files on the server

```bash
sudo mkdir -p /opt/moments /etc/moments
sudo cp moments.py /opt/moments/moments.py
sudo chown -R <user name>:<user group> /opt/moments /etc/moments

# store the token in a file only you can read (paste it, then press Enter, Ctrl+D)
cat > /etc/moments/token
chmod 600 /etc/moments/token
```

## 3. Try it by hand first

```bash
TZ=Europe/Paris MOMENTS_TOKEN_FILE=/etc/moments/token python3 /opt/moments/moments.py
```

You should see `Moments listening on http://127.0.0.1:8787`. In a second terminal:

```bash
curl -s -H 'X-Moments: 1' http://127.0.0.1:8787/api/moments
```

That should answer with today's date and the (probably empty) list. Press Ctrl+C in the first terminal to stop it.

If it says **"Trilium refused the token"**, the token is wrong. If it says **"Could not reach Trilium"**, check that `TRILIUM_URL` (default `http://127.0.0.1:8080`) is right.

## 4. Run it as a service

Create `/etc/systemd/system/moments.service`:

```ini
[Unit]
Description=Moments quick capture for Trilium
After=network.target trilium.service

[Service]
User=<user name>
Group=<user group>
Environment=TZ=Europe/Paris
Environment=TRILIUM_URL=http://127.0.0.1:8080
Environment=MOMENTS_TOKEN_FILE=/etc/moments/token
ExecStart=/usr/bin/python3 /opt/moments/moments.py
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true

[Install]
WantedBy=multi-user.target
```

Then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now moments
sudo systemctl status moments
journalctl -u moments -f        # live log
```

`TZ` matters: it decides which day a moment belongs to and the HH:MM stamp, so set it to your own time zone.

## 5. Make it reachable from your phone (Tailscale, tailnet only)

```bash
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8787
tailscale serve status
```

This publishes it on your tailnet only, at `https://<server-name>.<your-tailnet>.ts.net:8443/`. It is not on the public internet. **Do not use `tailscale funnel`**, which would expose it publicly.

If Tailscale complains that HTTPS is not enabled, turn on **HTTPS Certificates** under DNS in the Tailscale admin console and run the command again. HTTPS is needed for the phone to treat it as an installable app.

To remove it later: `sudo tailscale serve --https=8443 off`.

## 6. Install it on your phone and PC

**Android:** with the Tailscale app connected, open the address from step 5 in Chrome, then use the menu (⋮) → **Install app** (or **Add to Home screen**). You get a "Moments" icon that opens the box straight away.

**PC:** open the same address in any browser. In Chrome or Edge, the install icon in the address bar makes it a standalone window. Alternatively just bookmark it.

Type a line and tap **Add** (Ctrl+Enter also adds). The list below the box shows today's moments, and the line appears in the Trilium day note.

---

## Notes and limits

- **Which day note:** it uses today's day note by the server's clock and the `TZ` you set. If the day note doesn't exist yet it is created through Trilium's calendar, as it would be by opening it.
- **No editing from the page.** To fix or delete a moment, edit the day note in Trilium. It is an ordinary list.
- **Time stamp** is when you press Add, not when the thing happened. If you want to backdate, add the line and correct the time in Trilium. (A time field on the page would be a small change.)
- **Simultaneous editing:** Moments writes to the note through Trilium's API. If you have **today's day note open and are typing in it** at the very moment a moment arrives, the two edits can collide and one may be lost. Normally Trilium refreshes an open, untouched note by itself, so this only matters if you are mid-edit. Wait until you stop typing, or add the moment afterwards.
- **The Task Manager** only rewrites its own "Tasks due" and "Task log" sections. Moments sits below the horizontal rule after "Tasks due", so the two don't overwrite each other.
- **Security:** the service listens only on `127.0.0.1`. Only devices on your tailnet can reach it through `tailscale serve`, and anyone who can reach it can add lines to your journal, so keep the tailnet to your own devices. A request must carry a custom header and may not come from another website's page, which stops a random web page from posting to it. The token is never sent to the browser.
- **Longest line:** 2000 characters. Line breaks are kept.

## Updating

```bash
sudo systemctl stop moments
sudo cp moments.py /opt/moments/moments.py
sudo systemctl start moments
```

## Uninstalling

```bash
sudo systemctl disable --now moments
sudo rm /etc/systemd/system/moments.service
sudo rm -r /opt/moments /etc/moments
sudo tailscale serve --https=8443 off
```

Delete the "Moments" ETAPI token in Trilium too. Your moments stay in the day notes.

## Settings

All optional, set as `Environment=` lines in the service:

| Setting | Default | Meaning |
| --- | --- | --- |
| `TRILIUM_URL` | `http://127.0.0.1:8080` | Where Trilium is |
| `MOMENTS_TOKEN_FILE` | none | File holding the ETAPI token (preferred) |
| `ETAPI_TOKEN` | none | The token itself, if you don't use a file |
| `MOMENTS_HOST` / `MOMENTS_PORT` | `127.0.0.1` / `8787` | Where it listens |
| `MOMENTS_HEADING` | `Moments` | Name of the section in the day note |
| `TASKS_HEADING` | `Tasks due` | The heading it sits below |
| `TZ` | server's | Time zone for the date and time stamp |

## Tests

`python3 test_moments.py` runs 16 tests against a mock Trilium. They cover where the section is placed, escaping, concurrent adds, the browser-origin guard and error handling.

## Licence

GNU Affero General Public License v3.0 or later.
