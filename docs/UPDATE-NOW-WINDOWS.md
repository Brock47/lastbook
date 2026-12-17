# Update now on Windows (draft)

About shows **Update now** on Windows only when `app/update_windows.py` says the button is ready. In this draft it is not:
`ENABLED` is false, and `PUBLISHER` is an empty placeholder. Windows keeps **Open download page**. The check, the opt-in daily
notice, and library and model downloads are unchanged.

## What the draft does

A press would do this, and nothing before the press. `app/shell_windows.py` registers the updater before the window is shown.
`POST /api/update/now` still refuses while the button is off.

| Step | Where | What happens |
|---|---|---|
| Feed | `verified_installer` | One GET of `https://downloads.lastbook.org/app-v1.json` through `engine/setup/download.py`. |
| File | the `windows` object | `url`, `size` and `sha256` for exactly `https://downloads.lastbook.org/Lastbook-<version>-Setup.exe`. No other host, port, or name. |
| Download | `%LOCALAPPDATA%\Lastbook\updates\` | Not the install folder (`%LOCALAPPDATA%\Programs\Lastbook`) and not Downloads. |
| File check | size and SHA-256 | Both must equal the feed. A mismatch deletes the file. |
| Signature | `windows_signature` | `WinVerifyTrust` with no window, revocation left unchecked, and URL retrieval cache-only (no network). A timestamp countersignature must be present (`1.2.840.113549.1.9.6` or `1.3.6.1.4.1.311.3.3.1`). The signer's certificate subject, or its CN, must match `PUBLISHER`. A thumbprint is refused. |
| Handoff | `launch_installer` | Starts that Setup.exe with no arguments, then closes Lastbook. No `/S`. The installer's own window is the confirmation, and **Open Lastbook** is the relaunch. |

Cancel, a bad hash, a bad or missing timestamp, or another signer deletes the download and does not start Setup. The running app is left as it is.

`PUBLISHER` stays empty until maintainers write the release signer's subject or CN. It is not a certificate thumbprint, and it is not a person's name in this tree. `WinVerifyTrust` does not contact a timestamp or revocation server. Turning `ENABLED` on without `PUBLISHER` still leaves the button off.

Tests: `python3 -B app/tests/test_update_windows.py`. Authenticode is a stand-in there. A signed installer is not opened.

## Installer recovery (not in this draft)

`packaging/lastbook_setup.py` `install()` still removes the previous program before it writes the new one. If that copy is interrupted, the `except` path removes whatever is left and unregisters the app. In a fixture that was the current installer: the old program was gone, and the library was not. A download that already passed the checks above can still fail here. This draft does not change that function.

Keep the previous app until the new copy is in place and checked, then put it back if the swap fails.

1. Keep the check that refuses while `Lastbook.exe` is running (exit 2). Nothing has been replaced yet.
2. Unpack the payload into a sibling folder, `%LOCALAPPDATA%\Programs\Lastbook.new`, not into the live folder. The live folder, its shortcuts, and the uninstall key stay as they are. `LastbookData` and `%APPDATA%\Lastbook` stay untouched, as they do now.
3. Check the staged copy before any rename: `Lastbook.exe` is there, every payload name is present, and each size matches the zip. If this fails, delete only `Lastbook.new`.
4. On the same volume, rename `Lastbook` to `Lastbook.prev`, then rename `Lastbook.new` to `Lastbook`. Shortcuts and the registry key already point at the `Lastbook` path, so they follow the new folder once that second rename has succeeded.
5. If the second rename fails, rename `Lastbook.prev` back to `Lastbook` and delete the staging folder. The previous `Lastbook.exe` is what a person opens.
6. Delete `Lastbook.prev` only after the new `Lastbook.exe` is in the live path. Library, model, and chats are not in either folder, so the swap does not move them.

The failure the acceptance check injects sits between the two renames: the old folder has been moved aside, and the new one is not the live path yet. The `except` path does step 5.

Do not ship `ENABLED = True` on the strength of this outline. The button stays off until the check below passes on a signed build.

## Acceptance check

Run this on Windows, in a disposable directory, never against a real profile, once the recovery change is in the installer. It is not in this draft: `LASTBOOK_SETUP_FAIL` does nothing today. The installer under test should be `packaging/lastbook_setup.py` (not a frozen Setup.exe), so the fixture can ask it to fail. A published installer must ignore the hook.

1. Build a previous app folder: `Lastbook.exe` is a stand-in that prints three lines and exits: the library path it was given, the SHA-256 of `models/<the model file>`, and the saved chat id.
2. Beside it, a `LastbookData` with `library-data/catalog.json`, a model file under `models/`, and a chat record under `derived/webview` (the WebView2 profile `app/shell_windows.py` uses; chats are `sg.chats` in `web/chat.js`). `%APPDATA%\Lastbook\settings.json` points `library` at that `LastbookData`. Note the three values.
3. Set `LASTBOOK_SETUP_FAIL=after-replace` for this process only. After `install()` has renamed the live folder aside, and before the staged folder takes its place, raise. The recovery path must rename the previous folder back.
4. Run the install. It must not exit 0. `Lastbook.exe` is back in the install folder. `Lastbook.new` is gone. `LastbookData` and `settings.json` are byte for byte what they were.
5. Run the restored `Lastbook.exe`. It prints the same library path, the same model SHA-256, and the same chat id.

A second run, without the hook, installs the new payload, and **Open Lastbook** starts the new exe against that same library, model, and chat. That is the success path the existing buttons already provide. The hook must not be set in a published installer.
