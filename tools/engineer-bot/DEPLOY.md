# Engineer bot deployment

This version uses a single outbound Telegram polling process under systemd. It does not expose a public webhook, alter nginx, delete a webhook, or change existing bots.

Run the root launcher from the Huawei Windows account, which already has access to the SSH key and trusted host entry. Enter the token at the hidden prompt. Do not send it through chat. The installer verifies the bot username and refuses to replace an active webhook. The token is sent to Telegram for verification and to the named RUVDS server over SSH. It is not added to source files or command arguments.

Server prerequisites: systemd, Python 3 and a system-accessible Node.js 18 or newer. The installer stops when Node is unavailable; it does not install or modify system runtimes automatically.

Server files: /etc/indikov/engineer.env (root-only 0600), /opt/indikov-engineer/release-<UTC timestamp>, /var/lib/indikov-engineer/state.enc (0700 directory and authenticated AES-256-GCM state), indikov-engineer.service with a dynamic service user. The existing session encryption key is preserved on redeploy. Do not delete it while retaining encrypted state. Do not place /etc/indikov or state files in public site archives.

Working scenarios: explicit storage consent, two wishes, a short adapted letting-go practice, experiment record, result review, export and deletion. No memberships or guest invitations are issued by this version. No reminders are sent. Optional AI analysis sends only the latest record to the configured endpoint after separate consent for that transmission. Gonka is the primary provider. On timeout, network failure, HTTP 429 or 5xx, a configured Rus-GPT reserve is offered. It receives data only after separate explicit consent. HTTP 401/403/402 do not trigger failover. Without credentials, the AI command states it is unavailable.

Limits: Telegram messages remain in Telegram; deletion removes the user's current working data and queued messages only. Server snapshot retention is not verified. File permissions and encryption do not hide data from a server administrator with the key. Global update offsets and an encrypted outbox make dialog transitions durable; a process crash after Telegram accepts a send but before checkpointing can still duplicate an outgoing message, since sendMessage has no client idempotency key.

Checks completed locally: seven dialog/store/provider tests, private chat restriction, no collection before consent, user separation, record/review flow, deletion including outbox, stopping on reported worsening, ciphertext confidentiality and tamper rejection. Telegram credentials, server runtime, live replies and optional AI endpoint are not verified before protected setup succeeds. After setup, send /start, complete one small fictional example, /review, /export, /delete and confirm no record remains.

If Telegram returns 409, another poller exists. The service exits with status 78 and does not restart automatically. Identify the old transport before reactivation. Do not solve this by deleting a webhook without review.
