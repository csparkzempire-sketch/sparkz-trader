# Your SPARKZ at a permanent address (and on sparkz-trader.vercel.app)

SPARKZ (the analysis desk, charts, economic news, SPARKZ Quant, the robot) runs on your PC or VPS, next to MetaTrader 5.
This guide gives it a permanent https address such as `https://sparkz.yourdomain.com`, and makes
`sparkz-trader.vercel.app` open it.

```
phone / any browser ──> sparkz-trader.vercel.app ──(is SPARKZ online?)──> https://sparkz.yourdomain.com
                                                                              │ Cloudflare tunnel
                                                                              ▼
                                                     your PC / VPS: START_SPARKZ.bat (SPARKZ + MT5 bridge)
```

- The dashboard always asks for your dashboard password. 5 wrong passwords lock that device for 15 minutes, and you
  get a Telegram alert.
- SPARKZ is reachable only while the PC/VPS is on and SPARKZ runs. When it isn't, the website says "Your SPARKZ is
  offline" and lists what to check.
- The MT5 bridge never goes through the internet: it stays on `127.0.0.1` on the same machine.

## What you need (once)

1. **A dashboard password.** If `SETUP_SPARKZ.bat` already asked you for one, you have it.
2. **A domain on a free Cloudflare account.**
   - Create an account at https://dash.cloudflare.com/sign-up.
   - Buy a domain: **Domain Registration → Register Domains**. Cloudflare sells at cost, usually about $10 a year
     for a `.com`. Or use a domain you already own by moving its nameservers to Cloudflare (**Add a site**).

## Step 1: give SPARKZ its address (on the PC or VPS that runs SPARKZ)

Command Prompt:

```
cd /d C:\Users\HomePC\Downloads\sparkz-trader\SPARKZ-TRADER-V2
git pull
SETUP_FIXED_ADDRESS.bat
```

1. It asks for your address. Type a name on your domain, for example `sparkz.yourdomain.com`.
2. Your browser opens Cloudflare: log in, click your domain, click **Authorize**, then go back to the window.
3. It creates the tunnel "sparkz", points your address to it, and saves `PUBLIC_HOSTNAME` and `PHONE_ACCESS=on`
   in `.env`.

Then restart SPARKZ:

```
call STOP_SPARKZ.bat
call START_SPARKZ.bat
```

The window **"SPARKZ 3 - phone access"** says when `https://sparkz.yourdomain.com` is online, and Telegram gets the
address. Open it on your phone: the dashboard asks for your password. Add `/app` to the address for the phone app.

## Step 2: connect sparkz-trader.vercel.app

1. https://vercel.com → your project **sparkz-trader** → **Settings → Environment Variables**.
2. Add **Key** `SPARKZ_SERVER_URL` with **Value** `https://sparkz.yourdomain.com` (your address, with no `/` at
   the end), for **Production** (and Preview, if you like). Save.
3. **Deployments** → the newest deployment → **⋯ → Redeploy**.

`sparkz-trader.vercel.app` now checks that your SPARKZ is online and opens it: the dashboard on a computer, the
phone app on a phone. Add `?stay=1` to the address to see the page without being sent on.

## On a Windows VPS later

Do the same on the VPS: install SPARKZ and MT5, run `SETUP_FIXED_ADDRESS.bat` with the same address (it reuses the
tunnel after the Cloudflare login), and switch on auto-start (`AUTOSTART_SPARKZ.bat`). Stop SPARKZ on your PC first,
so only one machine answers at that address.

## If something goes wrong

| What you see | What to do |
|---|---|
| The website says **Not connected yet** | `SPARKZ_SERVER_URL` isn't set in Vercel, or you didn't redeploy after setting it. |
| The website says **Your SPARKZ is offline** | Turn on the PC/VPS, run `START_SPARKZ.bat`, and check the "SPARKZ 3 - phone access" window. |
| "phone access" says the tunnel or its credentials were not found | Run `SETUP_FIXED_ADDRESS.bat` again. |
| `SETUP_FIXED_ADDRESS.bat`: Cloudflare refused the address | The address must end with a domain on the Cloudflare account you logged in with. |
| It refuses to start: password | Run `SETUP_SPARKZ.bat` and set a dashboard password (at least 10 characters). |

Without a domain, `PHONE_ACCESS=on` alone still works: you get a free `https://….trycloudflare.com` address that
changes at every start (Telegram `/link` gives the current one), but the Vercel website can't know it.
