# Run the Cygnus sweep on a small cloud VM

Use Ubuntu 24.04 with 4 GB RAM, 1 vCPU, an 8 GB disk, and a writable route to Google Drive’s `Cygnus/` folder. The small recipe processes up to five targets per batch through T2. It allows 1 GiB of scratch, requires 512 MiB free during supervised work, and reserves two hours per batch. Setup preflight requires 1 GiB free before starting. Keep progress and worker telemetry on the VM disk.

## Cloud Agent Setup Prompt

Copy the following prompt to the cloud agent.

~~~~text
Set up the Cygnus TESS sweep on this Ubuntu 24.04 VM with 4 GB RAM, 1 vCPU, and 8 GB disk. Use the service account cygnus and /home/cygnus/ad_astra. Work only within the Cygnus/ folder on Drive. Keep credentials and the live signing seed out of the checkout and logs.

As an administrator, prepare the VM:

    sudo apt-get update
    sudo apt-get install -y --no-install-recommends git ca-certificates curl python3.12-venv rclone systemd-zram-generator
    id cygnus >/dev/null 2>&1 || sudo adduser --disabled-password --gecos '' cygnus
    sudo install -d /etc/systemd/zram-generator.conf.d
    printf '[zram0]\nzram-size = min(ram / 2, 2048)\nswap-priority = 100\n' | sudo tee /etc/systemd/zram-generator.conf.d/90-cygnus.conf >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl start dev-zram0.swap
    swapon --show
    sudo apt-get clean
    sudo -iu cygnus

As cygnus, clone the sprint branch with deferred blob downloads and set the sparse paths:

    cd /home/cygnus
    git clone --depth 1 --single-branch --filter=blob:none --sparse --branch feat/cygnus-live-v7-cupola https://github.com/mariyaholic/ad_astra.git
    cd /home/cygnus/ad_astra
    git sparse-checkout set --no-cone '/*' '!/*/' '/cloud/' '/src/' '/tools/' '/storage/' '/notebooks/higher_tiers/' '/campaigns/tess-sweep-1000/target_queue.csv' '/docs/CLOUD_24X7_SETUP.md'
    test -s campaigns/tess-sweep-1000/target_queue.csv
    git fetch --unshallow --filter=blob:none --no-tags
    export PIP_NO_CACHE_DIR=1 CYGNUS_CLOUD=1
    export CYGNUS_SCRATCH=/home/cygnus/scratch
    export CYGNUS_LIVE_WORKERS_PATH=/home/cygnus/ad_astra/state/live_workers.json
    mkdir -p "$CYGNUS_SCRATCH" state
    python3.12 tools/setup_cloud.py --ensure
    .venv/bin/python -m pip install --only-binary=:all: cryptography
    .venv/bin/python -m pip check
    df -h "$CYGNUS_SCRATCH"

The initial clone is shallow. The filtered fetch supplies commit history for tier preflight while the sparse checkout keeps design-system/ and old campaign files off disk.

For rclone, use the existing remote in this account or run rclone config. Complete headless authorization with a browser when prompted. Supply a writable route to Cygnus/.

    rclone listremotes
    read -r -p 'Drive remote name: ' cygnus_remote
    export CYGNUS_DRIVE="${cygnus_remote%:}:Cygnus"
    rclone lsf "$CYGNUS_DRIVE" --max-depth 1

For an existing Drive mount, use the mountpoint and Cygnus/ path provided by the operator:

    findmnt --mountpoint /mnt/drive
    test -d /mnt/drive/Cygnus && test -w /mnt/drive/Cygnus
    export CYGNUS_DRIVE=/mnt/drive/Cygnus

Confirm the selected route and save it for the service:

    .venv/bin/python -m cygnus.storage where
    .venv/bin/python -m cygnus.storage ls
    install -d -m 700 /home/cygnus/.config/cygnus
    (umask 077; printf 'CYGNUS_DRIVE="%s"\n' "$CYGNUS_DRIVE" > /home/cygnus/.config/cygnus/sweep.env)

Install the service units from docs/CLOUD_24X7_SETUP.md. Start one instance of the sweep. To run it in the foreground instead, use this command from /home/cygnus/ad_astra:

    .venv/bin/python tools/run_sweep_1000.py --recipe cloud/sweep_24x7_small.yaml --prefix sweep-1000-v7-b --max-batches 400 --workers 1 --deliver drive --purge-handbacks

Check sweep progress, free disk space, and the new entries in storage/locations.jsonl. A successful batch records its verified Drive location before the local capsule and imported report are removed. Keep failed batches for retry. Report the batch and storage evidence you actually observed.
~~~~

For a headless Drive login, follow the authorization command printed by `rclone config`. Rerun that flow if the existing OAuth client stops working. [Rclone remote setup](https://rclone.org/remote_setup/)

## Run the sweep and SSE with systemd

Save these units under `/etc/systemd/system/` using the indicated filenames. Set an absolute Drive mount dependency with `RequiresMountsFor=/mnt/drive` in the sweep’s `[Unit]` section if using a system-managed mount. Reserve the existing seed for the pinned Cygnus public key. Install it at `/etc/cygnus/live.seed` as root with mode 0600. The live service reads it through systemd credentials.

`cygnus-sweep.service`

```ini
[Unit]
Description=Cygnus TESS sweep
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=cygnus
WorkingDirectory=/home/cygnus/ad_astra
EnvironmentFile=/home/cygnus/.config/cygnus/sweep.env
Environment=CYGNUS_CLOUD=1
Environment=CYGNUS_SCRATCH=/home/cygnus/scratch
Environment=CYGNUS_LIVE_WORKERS_PATH=/home/cygnus/ad_astra/state/live_workers.json
Environment=PIP_NO_CACHE_DIR=1
ExecStart=/home/cygnus/ad_astra/.venv/bin/python /home/cygnus/ad_astra/tools/run_sweep_1000.py --recipe cloud/sweep_24x7_small.yaml --prefix sweep-1000-v7-b --max-batches 400 --workers 1 --deliver drive --purge-handbacks
Restart=on-failure
RestartSec=120

[Install]
WantedBy=multi-user.target
```

`cygnus-live-sse.service`

```ini
[Unit]
Description=Cygnus signed live telemetry

[Service]
Type=simple
User=cygnus
WorkingDirectory=/home/cygnus/ad_astra
LoadCredential=live.seed:/etc/cygnus/live.seed
Environment=CYGNUS_LIVE_WORKERS_PATH=/home/cygnus/ad_astra/state/live_workers.json
ExecStart=/home/cygnus/ad_astra/.venv/bin/python -m cygnus.live_stream serve --key-file %d/live.seed --bind 127.0.0.1 --port 8765 --run v7 --interval 2 --host "Cloud CPU (1 vCPU)"
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now cygnus-sweep.service cygnus-live-sse.service
curl -fsS http://127.0.0.1:8765/healthz
curl -fsSN --max-time 5 http://127.0.0.1:8765/events
```

The stream stays open, so the five-second `curl` check ends with a timeout after printing the frames. Worker stages appear while the jobs run. Delivery uses a single lane for the whole batch. The sweep service restarts after errors and exits successfully when it reaches the goal, exhausts its queue or reaches the batch limit.

## Publish the stream through Cloudflare Tunnel

Use a domain in your Cloudflare account and replace `example.com` in the commands. A named tunnel proxies HTTPS directly to loopback and uses zero Cloudflare Workers requests. Allow outbound port 7844 from the VM. [Create a locally managed tunnel](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/create-local-tunnel/), [Tunnel firewall configuration](https://developers.cloudflare.com/tunnel/configuration/#firewall-rules)

```sh
curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg | sudo tee /usr/share/keyrings/cloudflare-main.gpg >/dev/null
printf '%s\n' 'deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main' | sudo tee /etc/apt/sources.list.d/cloudflared.list >/dev/null
sudo apt-get update
sudo apt-get install -y --no-install-recommends cloudflared
sudo apt-get clean
sudo -iu cygnus
cloudflared tunnel login
cloudflared tunnel create cygnus-live
cloudflared tunnel route dns cygnus-live live.example.com
```

As `cygnus`, replace `TUNNEL_UUID` with the ID printed by `tunnel create`. [Tunnel configuration file](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/configuration-file/)

```sh
cat > /home/cygnus/.cloudflared/config.yml <<'EOF'
tunnel: TUNNEL_UUID
credentials-file: /home/cygnus/.cloudflared/TUNNEL_UUID.json
ingress:
  - hostname: live.example.com
    path: ^/(events|healthz)$
    service: http://127.0.0.1:8765
  - service: http_status:404
EOF
chmod 600 /home/cygnus/.cloudflared/TUNNEL_UUID.json
cloudflared tunnel --config /home/cygnus/.cloudflared/config.yml ingress validate
exit
```

`cloudflared.service`

```ini
[Unit]
Description=Cloudflare Tunnel for Cygnus live telemetry
Wants=network-online.target cygnus-live-sse.service
After=network-online.target cygnus-live-sse.service

[Service]
Type=simple
User=cygnus
ExecStart=/usr/bin/cloudflared --no-autoupdate tunnel --config /home/cygnus/.cloudflared/config.yml run
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now cloudflared.service
curl -fsS https://live.example.com/healthz
curl -fsSN --max-time 5 -H 'Origin: https://cygnus-sky.pages.dev' https://live.example.com/events
```

## Publish the stream through Caddy

For direct HTTPS, point the DNS record for `live.example.com` at the VM and open TCP ports 80 and 443. Keep port 8765 on loopback. Save the following as `/etc/caddy/Caddyfile`. Caddy provisions and renews the TLS certificate. [Caddy HTTPS quick-start](https://caddyserver.com/docs/quick-starts/https), [Reverse proxy streaming options](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#streaming)

```caddyfile
live.example.com {
    @live path /events /healthz
    handle @live {
        reverse_proxy 127.0.0.1:8765
    }
    handle {
        respond 404
    }
}
```

```sh
sudo apt-get install -y --no-install-recommends caddy
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl enable --now caddy.service
sudo systemctl reload caddy.service
curl -fsSN --max-time 5 https://live.example.com/events
```

## Connect the observatory

Give the observatory root `data-stream-url="https://live.example.com/events"` and include `https://live.example.com` in the site’s CSP `connect-src`. The engine defaults to ntfy when the attribute is absent. The SSE server allows the Pages and GitHub Pages origins by default. Add `--allow-origin https://other.example.com` to the live service for each additional site origin.
