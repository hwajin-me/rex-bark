# rex-bark

Forward Rex desktop notifications to Bark on macOS. Requires Rex 1.0.1 or compatible, Python 3.10+ and a logged-in GUI session. No Python dependencies.

Download `rex_bark.py` and `SHA256SUMS` from [Releases](https://github.com/hwajin-me/rex-bark/releases). In that directory run:

```sh
shasum -a 256 -c SHA256SUMS
python3 rex_bark.py install https://bark.example.org
python3 rex_bark.py test https://bark.example.org
```

Replace the example origin with your HTTPS Bark server. Enter the device key at the hidden prompt. Installation stores it in the login Keychain, copies the script to Application Support and starts a per-user LaunchAgent. Add `--bell` to install for terminal bells. Repeat installation to upgrade or change settings. The test sends a real push.

All local Rex sessions are monitored via `rex events --all --json`. Only terminal desktop notification titles and bodies (up to 150 and 700 characters respectively) and optional generic bells are forwarded. Programs can put sensitive information in notifications. Use a trusted server. Identical messages from one pane are suppressed for three seconds. Delivery is best effort. Events during downtime or failed requests are not replayed. launchd restarts the listener on disconnect without starting Rex.

## Remove

Replace the origin below with the one used at installation.

```sh
launchctl bootout "gui/$(id -u)/local.rex-bark"
rm "$HOME/Library/LaunchAgents/local.rex-bark.plist"
rm "$HOME/Library/Application Support/local.rex-bark/rex_bark.py"
security delete-generic-password -a https://bark.example.org -s local.rex-bark
```

## Development

Run `python3 -B -m unittest -v`. Tests use synthetic [Rex events](https://www.superlogical.com/rex/docs/reference/events) and mocked HTTP. CI tests pushes and pull requests on macOS. Push a semantic version tag such as `v1.0.0` to publish a GitHub release after tests pass.
