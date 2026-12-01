# Running SPARKZ 24/7 on a Windows VPS

A VPS is a Windows computer you rent in a data centre. It is always on and always online, so MT5 and SPARKZ keep
trading when your laptop is off. You control it from your laptop or phone with **Remote Desktop**, as if you were
sitting in front of it. Telegram keeps telling you about every trade, as now.

> **Only one SPARKZ per MT5 account.** When SPARKZ runs on the VPS, stop it on your laptop (STOP_SPARKZ.bat) and
> do not start it there again. Two copies would both trade the same account.

---

## 1. Rent a Windows VPS

Choose:

| | Recommended |
|---|---|
| System | **Windows Server 2022** (or 2019), with a normal desktop |
| Processor / memory | **2 vCPU, 4 GB RAM** (MT5 + SPARKZ use about 1–2 GB) |
| Disk | **40 GB SSD** or more |
| Location | **Europe (London, Amsterdam or Frankfurt)**, close to most broker servers |
| Price | usually **$10–30 a month** |

Any Windows VPS provider works. Some brokers, Exness among them, give a free VPS to accounts that meet their
conditions: look in your Exness Personal Area. It must be a **full Windows desktop** where you can install
programs; a VPS that only runs MT5 cannot run SPARKZ.

The provider sends you three things: an **IP address**, a **user name** (often `Administrator`) and a **password**.

## 2. Connect to it

On your Windows laptop: Start menu, type **Remote Desktop Connection**, open it, type the IP address, click
**Connect**, then enter the user name and password. (On a phone: the free **Windows App** / Microsoft Remote Desktop
app.)

A window opens with the VPS's desktop. Everything below is done **inside that window**.

## 3. Install the programs (once)

1. **MT5**: download it from your Exness Personal Area, install, and log in to your **demo** account. Tick
   **Save password**. Press **Algo Trading** so it turns green. In Market Watch, right-click → **Show All**.
2. **Python 3.11**: from python.org (Downloads → Windows). In the installer, **tick "Add python.exe to PATH"**
   before clicking Install.
3. **Node.js LTS**: from nodejs.org, install with the default options.
4. Open **Command Prompt** and run:
   ```
   pip install MetaTrader5
   ```

## 4. Put SPARKZ on the VPS

1. In the VPS's browser, download the ZIP from GitHub (`main`) and unzip it to a short folder, e.g. `C:\SPARKZ`.
2. From your laptop, copy your **`.env`** file and your **`data`** folder into `C:\SPARKZ\SPARKZ-TRADER-V2`
   (Remote Desktop lets you copy a file on the laptop and paste it in the VPS window). They hold your settings,
   Telegram details and trade history. Never share the `.env` file.
3. In Command Prompt:
   ```
   cd C:\SPARKZ\sparkz-trader-main\SPARKZ-TRADER-V2\backend
   pip install -r requirements.txt
   ```
   (adjust the path to where you unzipped it).

## 5. First start

1. Find MT5's program file: right-click the MT5 icon on the VPS desktop → **Open file location**. Note the folder;
   the file is `terminal64.exe`, e.g. `C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe`.
2. Double-click **SETUP_SPARKZ.bat**. Press Enter to keep your answers, and at **"Full path of MT5's
   terminal64.exe"** paste that full path. SPARKZ can then open MT5 by itself.
3. Double-click **START_SPARKZ.bat**. The first time it builds the dashboard (a minute or two). Window 1, window 2
   and the dashboard open, and Telegram says the robot started.
4. **Stop SPARKZ on your laptop now** (STOP_SPARKZ.bat there).

## 6. Make it start by itself after a restart

VPS providers and Windows Update restart the VPS from time to time. To come back up on its own:

1. Double-click **AUTOSTART_SPARKZ.bat** once. It says "Auto-start is now ON".
2. Make Windows log you in automatically after a restart: download **Autologon** from Microsoft
   (learn.microsoft.com → Sysinternals → Autologon), run it, enter your VPS user name and password, click
   **Enable**. (Without this, Windows waits at the login screen and nothing starts.)
3. Windows Update: Settings → Windows Update → Advanced options → **Active hours**, or schedule restarts for the
   weekend. After a restart, SPARKZ and MT5 start by themselves; Telegram tells you.

## 7. Leaving the VPS

**Close the Remote Desktop window with its X** (this only disconnects; everything keeps running).
**Do not** click Start → **Sign out**: that closes MT5 and SPARKZ.

## 8. Checking on it

- **Telegram**: every trade, the daily loss stop, the robot starting or data stopping, and the Sunday report.
- **Dashboard**: connect with Remote Desktop and open http://127.0.0.1:8010 in the VPS's browser.

## 9. Problems

| You see | Do this |
|---|---|
| Window 2: `IPC timeout` / `Authorization failed` | Open MT5 on the VPS, log in with Save password, Algo Trading green |
| Nothing started after a restart | Autologon not enabled (step 6.2), or AUTOSTART_SPARKZ.bat was not run |
| Telegram silent | Check window 1 is running; run SETUP_SPARKZ.bat and re-enter the token and chat id |
| Trades on both laptop and VPS | SPARKZ is running twice: STOP_SPARKZ.bat on the laptop |

Keep the VPS password private and strong. Anyone with it controls the machine that trades your account.
