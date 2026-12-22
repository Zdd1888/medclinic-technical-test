# Networking questions

Answers by SADUN ALRASHDI.

## 1. Subnetting (VLSM) for 192.168.20.0/24

**Method.** With VLSM I give each department a block that fits it, starting from the biggest one,
so the blocks stay aligned and do not overlap. For each department I need `hosts + 2` addresses
(one for the network address and one for the broadcast), rounded up to a power of two:

- Reception: 50 + 2 = 52, the next power of two is 64 = 2^6, so 6 host bits and a **/26**
- Clinics: 25 + 2 = 27, the next power of two is 32 = 2^5, so 5 host bits and a **/27**
- Laboratory: 25 + 2 = 27, so also 32 addresses and a **/27**
- IT: 10 + 2 = 12, the next power of two is 16 = 2^4, so 4 host bits and a **/28**

| Subnet | Hosts needed | Network address | Prefix / mask | Usable host range | Broadcast | Usable hosts |
|--------|-------------:|-----------------|---------------|-------------------|-----------|-------------:|
| Reception  | 50 | 192.168.20.0   | /26 = 255.255.255.192 | 192.168.20.1 - 192.168.20.62   | 192.168.20.63  | 62 |
| Clinics    | 25 | 192.168.20.64  | /27 = 255.255.255.224 | 192.168.20.65 - 192.168.20.94  | 192.168.20.95  | 30 |
| Laboratory | 25 | 192.168.20.96  | /27 = 255.255.255.224 | 192.168.20.97 - 192.168.20.126 | 192.168.20.127 | 30 |
| IT         | 10 | 192.168.20.128 | /28 = 255.255.255.240 | 192.168.20.129 - 192.168.20.142 | 192.168.20.143 | 14 |

Each block starts right after the broadcast address of the previous one. The addresses from
192.168.20.144 to 192.168.20.255 (112 addresses) are still free for growth, for example a new
/27 at 192.168.20.160 or a /26 at 192.168.20.192. I checked the table with Python's `ipaddress`
module: no subnet overlaps another and all of them are inside the /24.

## 2. Request flow: `https://api.medclinic.sa/api/health`

1. **Browser cache and URL.** The browser splits the URL into scheme `https`, host
   `api.medclinic.sa`, port 443 (the default for https) and path `/api/health`.
2. **DNS resolution.** The browser looks in its own cache, then the operating system cache and the
   `hosts` file. If nothing is found, the OS asks the configured recursive resolver (from DHCP or
   settings, for example the ISP or 8.8.8.8) for the **A** record (or AAAA for IPv6). The resolver
   asks a root server, which points to the `.sa` servers, which point to the authoritative name
   server of `medclinic.sa`, which answers with the IP address. The resolver caches it for the TTL
   and returns it to the computer.
3. **Routing.** The computer checks whether the IP is in its own subnet. It is not, so the packets
   go to the default gateway (its MAC address is found with ARP) and then hop from router to
   router over the internet.
4. **TCP handshake.** The browser opens a TCP connection to port 443: `SYN`, then `SYN-ACK` from the
   server, then `ACK`. Now both sides have agreed on sequence numbers and the connection is open.
5. **TLS handshake.** The browser sends *ClientHello* with the TLS versions and ciphers it supports
   and the server name (SNI) `api.medclinic.sa`. The server answers with its choice and its
   **certificate**. The browser checks that the certificate chain leads to a trusted CA, that the
   name matches, and that it has not expired. Both sides do a key exchange (ECDHE in TLS 1.3) and
   derive the same session keys. After the *Finished* messages everything is encrypted.
6. **HTTP request.** Inside the encrypted channel the browser sends
   `GET /api/health` with the header `Host: api.medclinic.sa`.
7. **nginx.** The request arrives at the server (in a real deployment, TLS is ended here, by nginx
   or by a load balancer in front of it). The `location /api/` block matches. nginx removes the
   `/api` prefix, so the path becomes `/health`, adds the headers `Host`, `X-Real-IP` and
   `X-Forwarded-For`, and forwards it to `http://api:8000` over the *frontend* Docker network.
   The name `api` is resolved by Docker's internal DNS.
8. **API.** uvicorn passes the request to FastAPI, which calls the `/health` function.
9. **Database.** The function opens a connection to `db:5432` over the *backend* network (TCP, then
   PostgreSQL login with the user and password from the environment) and runs `SELECT 1`. If it
   works the function returns `{"status": "ok", "db": "ok"}`, and if the connection fails it
   returns `"db": "down"`.
10. **Response path.** The JSON goes back: FastAPI, then uvicorn, then nginx (status 200 and
    headers), then it is encrypted with the TLS session key and sent over the same TCP connection
    through the routers to the browser. The browser decrypts it and shows the JSON. The connection
    is kept open (keep-alive) for the next requests, or closed with `FIN` packets.

In this project's `docker compose` setup the same flow happens on one computer, but without
DNS and TLS: `http://localhost:8080/api/health`. TLS is not configured there (see the README,
"what I would improve").

## 3. Container networking

**Why can the API reach the database as `db`?** Both containers are attached to the user-defined
network `backend`. On a user-defined network Docker runs an embedded DNS server (at `127.0.0.11`
inside each container). It answers with the IP address of the container for every service name
(and alias) on that network. Compose names the DB container service `db`, so `db` resolves to
its address. The default `bridge` network does not do this. Containers on different networks
cannot see each other, which is why nginx (only on `frontend`) cannot resolve or reach `db`.

**If the API logs "connection refused" for the database, I would check in this order:**

1. **Is the database container running and healthy?** `docker compose ps`.
   If `db` is restarting or "unhealthy", the problem is there, not in the network.
2. **What does the database say?** `docker compose logs db`. Look for crashes, a wrong password or
   data directory error, or that it is still starting ("refused" is normal for a few seconds
   before PostgreSQL is ready; that is why the API waits for the health check).
3. **Are both containers on the same network?** `docker network inspect medclinic_backend`
   should list `api` and `db`.
4. **Does the name resolve inside the API container?**
   `docker compose exec api python -c "import socket; print(socket.gethostbyname('db'))"`.
   A name error means a DNS or network problem. An IP means DNS is fine.
5. **Can I open the TCP port?**
   `docker compose exec api python -c "import socket; socket.create_connection(('db', 5432), 3); print('open')"`.
   "Refused" means nothing is listening on that port; a timeout means something is blocking it.
6. **Is PostgreSQL really listening?** `docker compose exec db pg_isready -U "$POSTGRES_USER"`.
7. **Are the settings of the API right?** Check `POSTGRES_HOST=db` and `POSTGRES_PORT=5432` in
   `docker compose exec api env` (without printing the password) and `docker compose config`.
   A wrong host or port, or a different port than the one PostgreSQL uses, gives the same error.

The kind of error helps: *refused* means the host answered but nothing listens on the port,
*timeout* means packets are dropped, *name not known* is DNS, and *authentication failed* means the
network is fine and only the credentials are wrong.

## 4. Troubleshooting: "the site is unreachable"

| Command | What it tells me |
|---------|------------------|
| `ping api.medclinic.sa` | If the name resolves to an IP and the host replies (round-trip time, packet loss). Some servers block ICMP, so no reply alone does not prove the server is down. |
| `nslookup api.medclinic.sa` (or `dig api.medclinic.sa`) | Whether DNS works and which IP the name gives. A wrong or missing answer means a DNS problem, not a server problem. `dig` also shows the TTL and which server answered. |
| `traceroute api.medclinic.sa` (`tracert` on Windows) | The path of routers to the server and where it stops. It shows if the problem is in my network, at the ISP or near the server. |
| `curl -v https://api.medclinic.sa/api/health` | Step by step: DNS, TCP connect, TLS handshake and certificate errors, then the HTTP status code and headers. It shows which layer fails (for example timeout, certificate expired, 502 from nginx). |
| `ss -tulpn` (or `netstat -tulpn`) on the server | Which processes listen on which ports (80, 443, 8000, 5432). If nginx is not listening on 443, the site is unreachable even if the server is up. |
| `docker logs <container>` (or `docker compose logs nginx api`) | What the application says: nginx upstream errors such as `connect() failed`, API tracebacks, or database login errors. |

> Note: these answers were drafted with an AI assistant.
