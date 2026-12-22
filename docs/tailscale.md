# Enable private HTTPS with Tailscale Serve

1. Install Tailscale on the Windows host and each authorized phone or PC. Sign in to the intended tailnet. Enable MagicDNS and HTTPS certificates in the tailnet DNS settings. [Tailscale HTTPS setup](https://tailscale.com/docs/how-to/set-up-https-certificates)
2. Use the tailnet policy editor to scope HTTPS access to your approved devices or users. If you tag the host `tag:codex-dashboard`, set a tag owner and add a grant such as the following, adapted to your own policy and approved user group.

   ```json
   {
     "src": ["group:codex-operators"],
     "dst": ["tag:codex-dashboard"],
     "ip": ["tcp:443"]
   }
   ```

   Review any existing broad grants that also permit access to the host. Grants are additive. Use the tailnet's access tests to confirm authorization before saving policy changes. [Tailscale grants](https://tailscale.com/docs/features/access-control/grants/grants-explained)
3. Confirm the dashboard works on `http://127.0.0.1:8765`. On the Windows host, run the Serve commands below. If HTTPS setup prompts for approval, complete it in the Tailscale admin console. [Tailscale Serve CLI](https://tailscale.com/docs/reference/tailscale-cli/serve)

   ```powershell
   tailscale serve --bg http://127.0.0.1:8765
   tailscale serve status
   ```

4. Copy the HTTPS origin printed by Serve into `.env` as `DASHBOARD_URL=https://your-host.your-tailnet.ts.net` and restart the app. This controls the accepted remote host, secure session cookie and dashboard links in alerts. Keep Uvicorn on loopback. Use Serve for private access and leave Funnel disabled.
5. On Windows, open **Tailscale → Preferences → Run unattended**. Confirm the Tailscale Windows service starts automatically and set up Windows Task Scheduler for the app. The computer must remain powered on, awake and connected. [Tailscale unattended mode](https://tailscale.com/docs/how-to/run-unattended)
6. Verify from an authorized device on another network. Open the HTTPS dashboard, sign in and open an execution to check its event stream. Check access from an unauthorized device and again after reboot. Receiving an ntfy or Telegram alert works independently of the phone's tailnet connection. Opening its dashboard link requires tailnet access.

To turn off only this HTTPS listener, check `tailscale serve status` and use the matching `tailscale serve --https=443 off` command.
