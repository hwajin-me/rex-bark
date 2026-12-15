# rex-bark

A macOS LaunchAgent that forwards Rex terminal notifications and [OSC 7501 status reports](https://www.superlogical.com/rex/docs/build/program-status) to Bark. Requires Python 3.9+, a logged-in user and Rex 1.0.1 or compatible. No third-party Python packages.

## Install or upgrade

Download **rex_bark.py** and **SHA256SUMS** from [Releases](https://github.com/hwajin-me/rex-bark/releases). In the download directory:

```sh
shasum -a 256 -c SHA256SUMS
python3 rex_bark.py install https://bark.example.org
python3 rex_bark.py test --event question --message 'Review the build?'
```

Replace the example with your HTTPS Bark origin. Enter the device key at the hidden prompt. The test sends a real push. To upgrade an existing installation or update options, use the downloaded script:

```sh
python3 rex_bark.py install --reuse-key --tap store \
  --sound question=minuet --sound done=chime --sound stop=alarm
```

Options persist across upgrades. Use `--tap none` to remove the tap action. Use `--no-icons` to disable remote icons, `--bell` for terminal bells, or `--no-bell` to turn them back off. Sound names are [Bark sounds](https://github.com/Finb/Bark/tree/master/Sounds) without the extension, including `silence`.

## Agent events

| Rex input | Bark event | Default sound |
|---|---|---|
| blocked, including questions and approvals | question | minuet |
| done | done | chime |
| error or Stop in a desktop notification | stop | alarm |
| other desktop notification | notification | bell |
| optional bell | bell | bell |

Idle, working, record removal and ordinary process exit do not imply Stop. Desktop notifications use English and Korean keyword matching. A CLI sending neither status nor desktop notifications needs a hook. For example, invoke this command from a trusted agent hook running in a Rex pane:

```sh
python3 "$HOME/Library/Application Support/local.rex-bark/rex_bark.py" notify \
  --event done --app 'Claude Code' --title 'Login fixes' --message 'All 12 tests passed.'
```

Use `--app codex`, `--app agy` or `--app omp` as appropriate. Choose the event explicitly. Do not interpolate untrusted terminal content into shell commands. No agent configuration is changed. Enabling both a hook and native reporting may produce two alerts.

Titles combine the reporting app, Korean event label and task title. The subtitle identifies the session and pane. When the event lacks a useful title, the bridge asks Rex for the terminal title, then falls back to the session. The body uses the reported status message or desktop notification text. A bare completion gets a service-specific Korean message. The bridge cannot infer results from a status alone. Use `notify --title ... --message ...` for a precise result. Terminal titles may contain sensitive data and are included in pushes when used. Closed panes may only have IDs. Bark groups by session label. Eight terminal icons are selected by hashing the session and pane IDs. Colors may repeat.

## Tap actions and privacy

To use Rex without Apple Shortcuts, run `python3 rex_bark.py install --reuse-key --tap store`. Tap a **new** notification, then tap **Open** on the [Rex App Store page](https://apps.apple.com/app/id6813649254). This takes two taps and opens the app without selecting a session. Old notifications retain their original links. The store link contains no session or pane data.

A fresh install has no tap URL. Upgrades preserve saved URLs unless you explicitly replace them. Try `python3 rex_bark.py test --tap store` to send a one-off preview. Choose one of `--tap store`, `--tap none`, or `--url` with a trusted app link. For an app that supports routing, `--url 'example://open/{session}?pane={pane}'` inserts percent-encoded Rex IDs. This is a template example, not a Rex route. Never put secrets in URLs.

All sessions on the local Rex server are monitored. Session and pane labels, program names and notification text may be sensitive. No scrollback is read. Use a trusted Bark server. The device key stays in the login Keychain and is sent to the configured origin via HTTPS POST. Icon downloads from GitHub expose the chosen icon number to GitHub, without labels or IDs.

## Operation and removal

The agent starts at GUI login, reconnects with a 1–60 second backoff and does not start Rex. Delivery is best effort. The queue holds 64 messages. A full queue drops new events. Identical events are suppressed for three seconds. Some network failures and server errors get one retry, which may duplicate a push. No offline replay. Logs rotate at 128 KiB with one backup.

```sh
launchctl print "gui/$(id -u)/local.rex-bark"
tail "$HOME/Library/Application Support/local.rex-bark/errors.log"
python3 "$HOME/Library/Application Support/local.rex-bark/rex_bark.py" uninstall
```

Uninstall stops the agent and removes its plist, installed script, settings, logs and current key. Append `--keep-key` to retain the key. Downloaded files and unrelated files are left alone. Uninstall before switching servers. If Python or Rex moves, reinstall from the download using a working Python and `--reuse-key`.

## Development

Run `python3 -B -m unittest -v` for offline tests. Releases use semantic version tags and a SHA-256 checksum.
