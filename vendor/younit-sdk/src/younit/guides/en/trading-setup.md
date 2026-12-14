# Trading setup: enrolling your computer

To place orders through Younit, your computer must be **enrolled** once. Enrollment links your account to the security chip inside your computer, so orders can only come from your own computer, even if someone gets your API key.

You do not need to enroll to read data. Login, quotes, positions, balances, price history and streaming all work on any computer without enrollment.

## What you need

- **Windows 10 or 11** on a physical computer with a **TPM 2.0 security chip**. Almost every Windows computer from the last several years has one.
- An **administrator account** on that computer, for one approval during enrollment.
- **Not supported:** virtual machines and cloud servers. Linux and Mac support is coming.

To check your chip, open PowerShell as administrator and run `Get-Tpm`. You want `TpmPresent : True` and `TpmReady : True`. If they are False, the chip is usually switched off in the BIOS or UEFI settings (look for "TPM", "Intel PTT", "AMD fTPM" or "Security Device").

## How enrollment happens

You do not have to do anything special. **The first order you place enrolls the computer automatically:**

1. You place your first order (buy, sell, amend or cancel).
2. The SDK prints "Enrolling now; Windows will ask for administrator permission once" and Windows shows **one administrator prompt**. Choose **Yes**.
3. Your computer is registered, and that same first order activates it.
4. Every later order is signed by the chip automatically. No more prompts.

If you prefer to enroll before trading, call it yourself:

```python
from younit import Client

with Client() as client:
    client.enroll_device()  # shows the administrator prompt once
    print(client.device_status())
```

`device_status()` never contacts the server. It shows `not_enrolled`, `pending_activation` (enrolled, waiting for the first order) or `enrolled`.

## Why there is an administrator prompt

The security chip only answers the enrollment challenge for a program running with administrator rights. It is needed once, to prove that this chip is real and belongs to this computer. Signing orders afterwards needs no administrator rights.

The person approving must be an administrator **on their own Windows account**. If someone else types their administrator password on your account, enrollment fails because the key belongs to a different Windows account.

## One computer per account

Each account trades from **one enrolled computer**, and each computer trades for **one account**. To trade from a different computer:

1. Remove the old computer: on the EFG ONE website, open the API Key page, find the **enrolled devices** section and revoke the old computer. You can revoke at most twice in 24 hours.
2. Place an order from the new computer. It enrolls automatically, with one administrator prompt.

If you cannot reach the old computer or the website, contact [support@younit.io](mailto:support@younit.io).

## Good to know

- **Enrollment limit:** 3 attempts per hour. A declined administrator prompt also counts as an attempt.
- **Reinstalling is fine.** The SDK keeps its enrollment state in `%LOCALAPPDATA%\younit\device.json`. If that file is deleted (a reinstall, a cleanup tool), the SDK checks with the server on the next order and carries on, with no new administrator prompt.
- **The chip key stays on the chip.** It cannot be copied to another computer, so copying your project folder or API key to another machine does not let that machine trade.
- **Antivirus:** the SDK uses a small signed program called `younit-signer`. If your antivirus blocks it, allow it.

## Messages you may see

| Message (start) | What it means | What to do |
|---|---|---|
| "Trading is not supported yet on this computer" | No signer for this system (for example Linux, Mac, or an Intel Mac) | Data still works. Contact support with the full message. |
| "The Younit signer is missing from this installation" | The signer program was removed or not installed | Reinstall the SDK, or contact support with the full message. |
| "The Younit signer could not be started" | Usually antivirus blocked it | Allow `younit-signer` in your antivirus, or contact support. |
| "No security chip (TPM) was found on this computer" | TPM switched off or missing | Switch it on in the BIOS (see "What you need"). |
| "The Windows administrator prompt was declined" | You chose No, or closed the prompt | Place the order again and choose Yes. |
| "Too many enrollment attempts in the last hour" | 3 attempts in the last hour | Wait until the hour passes. |
| The user already has a device enrolled | This account is enrolled on a different computer | Revoke the old computer on the website (see above). |
| The device is already enrolled | This computer is enrolled to a different account | One computer trades for one account. Contact support. |
| "The API key is invalid, expired or revoked" | Keys expire 7 days after creation | Create a new key on the Younit API Key page. |

When you contact support, copy the **full message**. Most messages include your system details (Windows version, processor, SDK version) to help us find the cause quickly. Never send your API key.

## Questions

Contact [support@younit.io](mailto:support@younit.io).
