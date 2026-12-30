# On a server with other projects

For a trial on a machine where a shared web server in Docker, here Caddy, has ports 80 and 443. **For real customers use [a server of its own](server.md)**: here every project shares CPU, memory and one
Docker, updates are built on the machine, there are no signed releases, and mails go to `.local/mail`.

Tried here with Caddy 2 and two other projects whose services were also called `web` and `api`. Not tried: a certificate from Let's Encrypt.

1. DNS: an `A` record for the address. No `AAAA` record, because Docker shows IPv6 visitors under one address.
2. `sudo bash scripts/use-shared-proxy.sh tradeintel.example.com web`, where `web` is the network of Caddy. Then `sudo make up`.
3. A block in the shared Caddyfile. Leave out the two lines with `@outside` to open it to everybody.
   ```
   tradeintel.example.com {
   	@outside not remote_ip 203.0.113.7
   	respond @outside "Not open yet" 403
   	header Strict-Transport-Security "max-age=31536000"
   	reverse_proxy tradeintel-web:8080
   }
   ```
4. Check, then load it without a break for the other projects:
   ```bash
   sudo docker exec shared_caddy caddy validate --config /etc/caddy/Caddyfile
   sudo docker exec shared_caddy caddy reload --config /etc/caddy/Caddyfile
   ```

**Why so careful:** Docker knows a service by its name on every network that it joins. A second `web` or `api` on the shared network would get requests of other projects, or send ours to them.
So only `tradeintel-web` joins, and it asks for `tradeintel-api`.

Other containers on the shared network could claim any visitor address. That matters only if one of them is taken over.
