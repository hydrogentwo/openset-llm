# Running openset-llm in WSL2, with systemd (Linux) or with launchd (macOS)

## Windows (WSL2): make sure WSL2 has at least 8 GB of RAM

By default, Windows allocates half of host RAM to WSL2. On a 16 GB laptop, setting an explicit `10GB` limit gives `openset-llm` full 8 GB headroom right from the first launch.

Create or edit `C:\Users\<YourUser>\.wslconfig` on Windows:

```ini
[wsl2]
memory=10GB
swap=4GB
```

Then restart WSL2 from PowerShell before running `./start`:

```powershell
wsl --shutdown
```

Inside WSL2, verify available memory and AVX-512 support:

```sh
free -h
./install.sh --check
```

---

## Linux: run `./serve` in the background with a `systemd` user service

After running `./install.sh` once, you can keep the OpenAI-compatible API running on `http://127.0.0.1:8080/v1` without leaving a terminal open.

Create `~/.config/systemd/user/openset-llm.service` (replace `/path/to/openset-llm` with your clone path):

```ini
[Unit]
Description=openset-llm local OpenAI-compatible server
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/openset-llm
ExecStart=/path/to/openset-llm/serve --no-webui --host 127.0.0.1 --port 8080
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

Enable and start it:

```sh
systemctl --user daemon-reload
systemctl --user enable --now openset-llm
systemctl --user status openset-llm
```

---

## macOS: keep it running with `launchd`

After one `./install.sh` on an Apple Silicon Mac, this starts the server at login and restarts it if it exits. Replace
`/path/to/openset-llm` with your clone path; the log goes to `~/Library/Logs/openset-llm.log`.

```sh
mkdir -p ~/Library/LaunchAgents
cat > ~/Library/LaunchAgents/dev.openset.llm.plist <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>dev.openset.llm</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>/path/to/openset-llm/serve</string>
    <string>--no-webui</string>
    <string>--port</string><string>8080</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/Users/YOURNAME/Library/Logs/openset-llm.log</string>
  <key>StandardErrorPath</key><string>/Users/YOURNAME/Library/Logs/openset-llm.log</string>
</dict>
</plist>
PLIST
launchctl load ~/Library/LaunchAgents/dev.openset.llm.plist
```

Check health and logs:

```sh
curl -fsS http://127.0.0.1:8080/health
journalctl --user -u openset-llm -f
```
