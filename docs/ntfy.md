# Set up ntfy

1. Create a private, authenticated topic on your approved ntfy server. With hosted ntfy.sh, use an account and a topic reservation that restricts read and write access. For self-hosted ntfy, configure a public TLS certificate for the server, set `auth-default-access: deny-all`, and grant topic-specific access. Use separate publisher and subscriber accounts where possible. [ntfy access control](https://docs.ntfy.sh/config/#access-control)
2. Subscribe to the topic on your phone using the authenticated subscriber account. Verify a client without credentials cannot subscribe or publish. [ntfy subscriptions](https://docs.ntfy.sh/subscribe/phone/)
3. Create an access token for the publisher account and put it in the local `.env` file as `NTFY_TOKEN=...`. For a self-hosted server, add its exact HTTPS origin under `approved_ntfy_origins` in `config.yaml`. Restart the app to load the token and approved origins. [ntfy access tokens](https://docs.ntfy.sh/config/#access-tokens)
4. In **Notifications**, set the approved server origin, enter the topic name, enable ntfy, and select **Save providers**, then **Test ntfy**. Check **Provider deliveries** and confirm the message arrives on your phone. The click link uses the private dashboard URL after Tailscale setup.

If you receive HTTP 401 or 403, check the token and publisher ACL. If the test says the origin is unapproved, compare the exact scheme, hostname and port in `config.yaml` and the dashboard. The app sends its token only to approved origins and disables HTTP redirects. [Publishing with ntfy](https://docs.ntfy.sh/publish/)

## Private Windows server with Tailscale

### Provision the server

1. Download the official Windows ntfy ZIP from the release page and compare its SHA-256 digest with the published digest before extracting it under `data/ntfy-bin/`. This deployment uses ntfy 2.38.4. [ntfy releases](https://github.com/binwiederhier/ntfy/releases)
2. Create `data/self-hosted-ntfy/`. Restrict access to your Windows account and SYSTEM before storing the authentication database or any passwords there. Keep this directory and the dashboard's live `.env` out of Git.
3. Set `listen-http: 127.0.0.1:8776`, `auth-default-access: deny-all`, `enable-login: true`, and `enable-signup: false` in `data/self-hosted-ntfy/server.yml`. Set `auth-file` and `cache-file` to files in the protected directory. This deployment retains cached notifications for 24 hours. Start ntfy once to create the database before provisioning users. [ntfy server configuration](https://docs.ntfy.sh/config/)
4. Create two regular users with unique generated passwords. Using the local ntfy CLI with `--config` on each command, give `codex-dashboard` write-only access (`wo`) and `codex-phone` read-only access (`ro`) on `codex-automation`. Create a token for the dashboard user with `ntfy token add`. Store the phone username/password in the protected `subscriber.env` file and place the publisher token in the dashboard's `.env` as `NTFY_TOKEN`. [Users and topic permissions](https://docs.ntfy.sh/config/#access-control) · [Tokens](https://docs.ntfy.sh/config/#access-tokens)
5. Connect Windows and the phone to the same tailnet. On Windows, run `tailscale serve --bg --https=8443 http://127.0.0.1:8776`. Confirm that `tailscale serve status` says **tailnet only**. Set ntfy's `base-url` to the HTTPS origin that Serve prints, including `:8443`. Start ntfy with the command below. [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\ntfy-local.ps1 Start
   ```

6. Add the exact HTTPS origin to `approved_ntfy_origins` in `config.yaml`. Restart the dashboard to load both the origin and the publisher token. In **Notifications**, select that HTTPS origin, set the topic to `codex-automation`, enable ntfy, save, then click **Test ntfy**. **Sent** confirms the server accepted the dashboard's message.

To start both services before signing in to Windows, follow the [startup registration and verification guide](windows.md) and use `-IncludeNtfy`. After a reboot, run the manual ntfy start command only if you haven't registered its startup task. Run it with `Status` to check the local listener.

### Connect the phone

1. Keep Tailscale connected. Open `subscriber.env` on the PC. Copy the value after each equals sign, keeping the password private.
2. In ntfy, add a subscription. Enter just `codex-automation` in the **Topic** field. Turn on **Use another server** (or set the custom server in your version of the app) and paste the `SERVER` value, including `https://` and `:8443`. Use the server origin without `/codex-automation` or `/app`.
3. At **Login required**, choose **New user** if a saved account is selected. Enter `codex-phone` and paste just the value after `PASSWORD=`. If ntfy reuses a failed login, edit the entry for that exact server in **Settings → Manage users** on Android, or re-enter the login for the custom server in your app. Keep existing working subscriptions and their message history.
4. Send a test from **Dashboard → Notifications → Test ntfy**. The phone account has read permission, so use the dashboard when you want to publish a test. [ntfy phone app](https://docs.ntfy.sh/subscribe/phone/)

### Diagnose invalid credentials or authorization errors

- On the phone, open the exact `SERVER` URL in a browser with Tailscale connected. If it cannot load, check the tailnet connection and port before changing the password. If it loads, open the self-hosted web app and sign in as `codex-phone`. A successful browser login helps distinguish a saved app login from a server-side problem.
- A request to `/codex-automation/auth` should return **403** anonymously and **200** with the correct phone credentials. The authenticated notification feed should return **200** and the live WebSocket should upgrade with **101**. These were verified against the private Tailscale URL during troubleshooting.
- If the app still reports a denial after you re-enter the credentials, open its connection error dialog and compare its server URL and HTTP status. App logs are available under **Settings → Advanced → Record logs** on Android. Share only the server URL, status and time of the failure, leaving passwords and authorization headers private. [ntfy connection troubleshooting](https://docs.ntfy.sh/subscribe/phone/#connection-error-dialog)
