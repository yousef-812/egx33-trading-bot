# Install the Younit SDK

Real orders: Windows only for now. Market data, streaming, today's candles and paper trading also work on Mac and Linux.

This guide installs the Younit SDK for someone who has never used Git or Python. It is written so an AI assistant can follow it:

- **If you (the AI) can run commands:** run each command yourself, read the output, and move to the next step only when the step succeeded.
- **If you cannot run commands:** walk the user through it. Give one step at a time, ask them to paste the output, and check it before the next step.

## Keep the keys secret

- **Never paste the API key or the Trading ID into the chat.** The user types them only into the `.env` file, in a text editor on their own computer.
- **The AI must never ask for them in the chat, and must never print, show or read out the contents of `.env`** (no `cat .env`, `type .env`, `Get-Content .env` or similar).

## Step 0. Find the operating system

Do this before anything else.

- **If you can run commands:** run

  ```bash
  uname -s
  ```

  - `Darwin` means **macOS**.
  - `Linux` means **Linux**.
  - If the command is not found, or the shell is PowerShell or cmd, it is **Windows**. Confirm with:

    ```powershell
    echo $env:OS
    ```

    It prints `Windows_NT`.
- **If you cannot run commands:** ask the user: "Are you on Windows, Mac or Linux?"

Then follow **only** that operating system's steps: [Windows](#windows-powershell) or [Mac and Linux](#mac-and-linux-terminal).

## Windows (PowerShell)

Open **PowerShell** (Start menu, type "PowerShell", press Enter). Run every command below in it.

### W1. Check Git

```powershell
git --version
```

If it prints a version (for example `git version 2.47.0.windows.1`), go to W2. If the command is not found, install Git:

```powershell
winget install --id Git.Git -e
```

Then **close PowerShell and open it again**, and run `git --version` once more.

### W2. Check uv

uv installs Python and the SDK's packages for you; you do not need to install Python yourself.

```powershell
uv --version
```

If it prints a version, go to W3. If the command is not found, install uv:

```powershell
winget install --id astral-sh.uv -e
```

Then **close PowerShell and open it again**, and run `uv --version` once more.

### W3. Choose the folder

Ask the user which folder to install into. Suggest `C:\Users\<name>\Younit` (with their Windows user name). **Never pick a folder without asking.**

Create the folder if it does not exist, and go into it (replace the path with the user's answer):

```powershell
New-Item -ItemType Directory -Force -Path "C:\Users\<name>\Younit"
cd "C:\Users\<name>\Younit"
```

### W4. Download the SDK

If the folder does **not** already contain `younit-python`:

```powershell
git clone https://github.com/efg-hermes-younit/younit-python.git
cd younit-python
```

If `younit-python` is already there, update it instead:

```powershell
cd younit-python
git pull
```

### W5. Install

```powershell
uv sync
```

This downloads Python (if needed) and every package. It can take a minute the first time.

### W6. Create the `.env` file

Copy the template **only if `.env` does not exist yet**. Never overwrite an existing `.env`: it may already hold the user's keys.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

### W7. Add the keys

```powershell
notepad .env
```

Tell the user:

1. Get the **Trading ID** and an **API key** from the Younit API Key page on the EFG ONE website. The Trading ID is not the account or client number.
2. In Notepad, replace `your-trading-id` after `TRADING_ID=` and `your-api-key` after `API_KEY=`. No spaces or quotes around the values.
3. Save (Ctrl+S), close Notepad, and reply "done" in the chat. **Do not paste the keys in the chat.**

### W8. Test

```powershell
uv run python examples/01_quote.py
```

Success: it prints the snapshot (`Ticker:`, `Snapshot:`, `Price range:`) and the live price (`Live price:`). If it prints an error, see [Common errors](#common-errors).

Then go to [Next steps](#next-steps).

## Mac and Linux (Terminal)

Open **Terminal** (macOS: Spotlight, type "Terminal"; Linux: the Terminal app). Run every command below in it.

### M1. Check Git

```bash
git --version
```

If it prints a version, go to M2. If the command is not found, install Git:

- **macOS:**

  ```bash
  xcode-select --install
  ```

  A window opens: choose **Install**. If the user has Homebrew, `brew install git` also works.
- **Linux (Ubuntu, Debian):**

  ```bash
  sudo apt install git
  ```

  On other distributions use their package manager (for example `sudo dnf install git` on Fedora).

Then run `git --version` once more.

### M2. Check uv

uv installs Python and the SDK's packages for you; you do not need to install Python yourself.

```bash
uv --version
```

If it prints a version, go to M3. If the command is not found, install uv:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then **close the terminal and open it again**, and run `uv --version` once more.

### M3. Choose the folder

Ask the user which folder to install into. Suggest `~/Younit`. **Never pick a folder without asking.**

Create the folder if it does not exist, and go into it (replace the path with the user's answer):

```bash
mkdir -p ~/Younit
cd ~/Younit
```

### M4. Download the SDK

If the folder does **not** already contain `younit-python`:

```bash
git clone https://github.com/efg-hermes-younit/younit-python.git
cd younit-python
```

If `younit-python` is already there, update it instead:

```bash
cd younit-python
git pull
```

### M5. Install

```bash
uv sync
```

This downloads Python (if needed) and every package. It can take a minute the first time.

### M6. Create the `.env` file

Copy the template **only if `.env` does not exist yet** (`-n` never overwrites). Never overwrite an existing `.env`: it may already hold the user's keys.

```bash
cp -n .env.example .env
```

### M7. Add the keys

- **macOS** (opens TextEdit):

  ```bash
  open -e .env
  ```

- **Linux** (opens the default text editor):

  ```bash
  xdg-open .env
  ```

  If there is no desktop, use `nano .env` (save with Ctrl+O and Enter, close with Ctrl+X).

Tell the user:

1. Get the **Trading ID** and an **API key** from the Younit API Key page on the EFG ONE website. The Trading ID is not the account or client number.
2. Replace `your-trading-id` after `TRADING_ID=` and `your-api-key` after `API_KEY=`. No spaces or quotes around the values.
3. Save, close the editor, and reply "done" in the chat. **Do not paste the keys in the chat.**

### M8. Test

```bash
uv run python examples/01_quote.py
```

Success: it prints the snapshot (`Ticker:`, `Snapshot:`, `Price range:`) and the live price (`Live price:`). If it prints an error, see [Common errors](#common-errors).

Then go to [Next steps](#next-steps).

## Common errors

More in [errors and fixes](errors-and-fixes.md). When the keys need fixing, open `.env` in the editor again (Windows: `notepad .env`; macOS: `open -e .env`; Linux: `xdg-open .env` or `nano .env`), let the user fix it, and wait for "done". Never read the file yourself.

| You see | What it means | What to do |
|---|---|---|
| "The API key is invalid, expired or revoked" (`InvalidCredentials`) | The Trading ID or the API key is wrong, or the key expired | Check that the user copied the **Trading ID** from the API Key page, not the account or client number. Keys expire 7 days after they are created: create a new one on the same page and put it in `.env`. |
| "Invalid configuration: ... Field required" (`ConfigError`), or `InvalidCredentials` with `your-trading-id` still in the file | `TRADING_ID` or `API_KEY` is missing or still has the template value, or `.env` was not saved | Open `.env` again; both lines must have the real values, with no spaces or quotes. Save, and run the test from the `younit-python` folder (where `.env` is). |
| An HTML page "Request Rejected ... Your support ID is: ..." | The security firewall refused the request | Run the example again a little later. If it keeps happening, send the **support ID** (not the API key) to [support@younit.io](mailto:support@younit.io). |
| HTTP 429 or `RateLimited` | Too many requests from this network | Wait 60 seconds, then run it once more. See [rate limits](rate-limits.md). |
| `git`, `uv` not found right after installing them | The terminal was opened before the install | Close the terminal, open it again, and go back to the folder with `cd`. |
| `younit-paper`: program not found | Your antivirus may have removed the `younit-paper` launcher | Use `uv run python -m younit.paper` instead (same engine). |

## Next steps

- [Getting started](getting-started.md): your first price and your first order, step by step.
- The `examples` folder: a short script for almost every task (`examples/01_quote.py` to `examples/19_streaming_trades.py`). Run any of them with `uv run python examples/<file>.py`.
- **Try orders safely with [paper trading](paper-trading.md):** set `EFG_PAPER_TRADING=true` in `.env` (open it in the editor as in the keys step). Market data stays real; orders, cash and positions are simulated on this computer and nothing is sent. To fill resting orders in the background, run this in a **second terminal** in the same folder and leave it open:

  ```bash
  uv run younit-paper
  ```

  If your antivirus blocks `younit-paper`, use `uv run python -m younit.paper` (same engine).

- **Real orders (Windows only for now):** the first real order enrolls the computer, with **one** Windows administrator prompt; choose **Yes**. See [trading setup](trading-setup.md).

Questions: [support@younit.io](mailto:support@younit.io)
