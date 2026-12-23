"""Pure-Python DarkPlaces 7 (DP7) master-list query + read-only server maplist probe.

No game engine binary or QuakeC VM is ever executed: we only perform connectionless UDP
queries (getservers/getinfo/getstatus) and a minimal DP7 signon to read sv_curl_defaulturl
and run `cmd lsmaps` / `lsmaps`, then cleanly disconnect.
"""
from __future__ import annotations

import ipaddress
import re
import select
import socket
import struct
import time
from typing import Any

OOB = b"\xff\xff\xff\xff"
MAX_PACKET = 16384
MAX_SERVERS = 4096

NETFLAG_LENGTH_MASK = 0x0000FFFF
NETFLAG_DATA = 0x00010000
NETFLAG_ACK = 0x00020000
NETFLAG_EOM = 0x00080000
NETFLAG_UNRELIABLE = 0x00100000
NETFLAG_CTL = 0x80000000

SVC_NOP = 1
SVC_DISCONNECT = 2
SVC_UPDATESTAT = 3
SVC_VERSION = 4
SVC_SETVIEW = 5
SVC_SOUND = 6
SVC_TIME = 7
SVC_PRINT = 8
SVC_STUFFTEXT = 9
SVC_SETANGLE = 10
SVC_SERVERINFO = 11
SVC_LIGHTSTYLE = 12
SVC_UPDATENAME = 13
SVC_UPDATEFRAGS = 14
SVC_CLIENTDATA = 15
SVC_STOPSOUND = 16
SVC_UPDATECOLORS = 17
SVC_SIGNONNUM = 25
SVC_CENTERPRINT = 26
SVC_CDTRACK = 32
SVC_SKYBOX = 37
SVC_UPDATESTATUBYTE = 51
SVC_PRECACHE = 54

CLC_DISCONNECT = 2
CLC_STRINGCMD = 4

COLOR_RE = re.compile(r"\^(?:x[0-9a-fA-F]{3}|[0-9])")
URL_RE = re.compile(r"https?://[^\s\"';<>]+", re.I)


def strip_dp_colors(s: str) -> str:
    return COLOR_RE.sub("", s or "").strip()


def _is_public(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
        return addr.is_global and not addr.is_multicast
    except ValueError:
        return False


def _recv_all(sock: socket.socket, deadline: float):
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            return
        ready, _, _ = select.select([sock], [], [], rem)
        if not ready:
            return
        try:
            yield sock.recvfrom(MAX_PACKET)
        except OSError:
            return


def _send_each(sock: socket.socket, payload: bytes, servers: list[tuple[str, int]]):
    for n, addr in enumerate(servers):
        try:
            sock.sendto(payload, addr)
        except OSError:
            pass
        if n % 32 == 31:
            time.sleep(0.04)


def query_masters(masters: list[tuple[str, int]], gamename: str, protocol: int = 3, timeout: float = 4.0) -> list[tuple[str, int]]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    req = OOB + f"getservers {gamename} {protocol} empty full".encode("ascii")
    asked: set[tuple[str, int]] = set()
    for host, port in masters:
        try:
            addr = (socket.gethostbyname(host), int(port))
            asked.add(addr)
            sock.sendto(req, addr)
        except OSError:
            continue
    servers: set[tuple[str, int]] = set()
    hdr = OOB + b"getserversResponse"
    for pkt, sender in _recv_all(sock, time.monotonic() + timeout):
        if sender not in asked or not pkt.startswith(hdr):
            continue
        body = pkt[len(hdr):]
        pos = 0
        while pos + 7 <= len(body) and body[pos:pos + 1] == b"\\" and len(servers) < MAX_SERVERS:
            rec = body[pos + 1:pos + 7]
            if rec == b"EOT\0\0\0":
                break
            ip = ".".join(str(b) for b in rec[:4])
            port = struct.unpack(">H", rec[4:6])[0]
            if port and _is_public(ip):
                servers.add((ip, port))
            pos += 7
    sock.close()
    return sorted(servers)


def parse_infostring(text: str) -> dict[str, str]:
    parts = text.split("\\")
    if parts and parts[0] == "":
        parts = parts[1:]
    return {parts[i]: parts[i + 1] for i in range(0, len(parts) - 1, 2)}


def query_info(servers: list[tuple[str, int]], timeout: float = 3.5) -> dict[tuple[str, int], dict[str, str]]:
    if not servers:
        return {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    wanted = set(servers)
    _send_each(sock, OOB + b"getinfo vmapcat", servers)
    result: dict[tuple[str, int], dict[str, str]] = {}
    hdr = OOB + b"infoResponse\n"
    for pkt, sender in _recv_all(sock, time.monotonic() + timeout):
        if sender in wanted and pkt.startswith(hdr) and sender not in result:
            info = parse_infostring(pkt[len(hdr):].decode("latin-1", "replace"))
            if info.get("challenge") == "vmapcat":
                result[sender] = info
    sock.close()
    return result


def _read_cstring(buf: bytes, pos: int) -> tuple[str, int]:
    end = buf.find(b"\x00", pos)
    if end < 0:
        return buf[pos:].decode("latin-1", "replace"), len(buf)
    return buf[pos:end].decode("latin-1", "replace"), end + 1


def _extract_prints_and_stuff(msg: bytes, prints: list[str], stuffs: list[str], state: dict[str, Any]) -> None:
    """Best-effort DP7 server message scanner for svc_print, svc_stufftext, svc_signonnum, svc_disconnect, svc_serverinfo."""
    pos = 0
    n = len(msg)
    while pos < n:
        cmd = msg[pos]
        pos += 1
        if cmd == SVC_NOP:
            continue
        elif cmd == SVC_DISCONNECT:
            state["disconnected"] = True
            return
        elif cmd == SVC_PRINT:
            s, pos = _read_cstring(msg, pos)
            prints.append(s)
        elif cmd == SVC_STUFFTEXT:
            s, pos = _read_cstring(msg, pos)
            stuffs.append(s)
        elif cmd == SVC_CENTERPRINT:
            _, pos = _read_cstring(msg, pos)
        elif cmd == SVC_SIGNONNUM:
            if pos < n:
                state["signon"] = msg[pos]
                pos += 1
        elif cmd == SVC_VERSION:
            pos += 4
        elif cmd == SVC_SETVIEW:
            pos += 2
        elif cmd == SVC_TIME:
            pos += 4
        elif cmd == SVC_SETANGLE:
            pos += 6
        elif cmd == SVC_CDTRACK:
            pos += 2
        elif cmd == SVC_UPDATESTAT:
            pos += 5
        elif cmd == SVC_UPDATESTATUBYTE:
            pos += 2
        elif cmd == SVC_LIGHTSTYLE:
            pos += 1
            _, pos = _read_cstring(msg, pos)
        elif cmd == SVC_UPDATENAME:
            pos += 1
            _, pos = _read_cstring(msg, pos)
        elif cmd == SVC_UPDATEFRAGS:
            pos += 3
        elif cmd == SVC_UPDATECOLORS:
            pos += 2
        elif cmd == SVC_SKYBOX:
            _, pos = _read_cstring(msg, pos)
        elif cmd == SVC_PRECACHE:
            pos += 2
            _, pos = _read_cstring(msg, pos)
        elif cmd == SVC_SERVERINFO:
            if pos + 6 > n:
                return
            pos += 4  # protocol
            pos += 1  # maxclients
            pos += 1  # gametype
            _, pos = _read_cstring(msg, pos)  # worldmessage
            # models list (null-terminated list of cstrings)
            while pos < n:
                s, pos = _read_cstring(msg, pos)
                if not s:
                    break
            # sounds list
            while pos < n:
                s, pos = _read_cstring(msg, pos)
                if not s:
                    break
        else:
            # Unknown or variable-length game frame packet: scan remaining bytes for stufftext/print markers?
            # Stop cleanly so we never misalign; reliable signon & lsmaps replies arrive in their own reliable messages.
            return


def _parse_lsmaps_text(raw_prints: list[str]) -> list[str]:
    """Extract map names from Xonotic/Nexuiz/Rexuiz `cmd lsmaps` / `lsmaps` output."""
    joined = strip_dp_colors("".join(raw_prints))
    maps: list[str] = []
    seen: set[str] = set()
    in_list = False
    for line in joined.splitlines():
        l = line.strip()
        low = l.lower()
        if not l:
            continue
        if "maps available" in low or "maps on this server" in low or "available maps" in low or "maps:" in low:
            in_list = True
            # Some servers print maps on the same line after ':'
            if ":" in l:
                after = l.split(":", 1)[1].strip()
                if after:
                    for tok in re.split(r"[\s,]+", after):
                        t = tok.strip().lower()
                        if _looks_like_mapname(t) and t not in seen:
                            seen.add(t)
                            maps.append(t)
            continue
        if in_list:
            # Stop at unrelated chat/system markers
            if l.startswith("[") or l.startswith("<") or "entered the game" in low or "connected" in low or "end of" in low or "total" in low:
                if "total" in low or "end of" in low:
                    in_list = False
                continue
            # Strip parenthetical notes like "(not listed)" or "(18 maps hidden)"
            clean_l = re.sub(r"\([^)]*\)", " ", l)
            # Xonotic `cmd lsmaps` prints space-separated map names across lines (often 4-8 per line)
            tokens = re.split(r"[\s,]+", clean_l)
            # Filter out prose sentences (lines containing common English words)
            prose_words = {"the", "this", "that", "with", "from", "have", "welcome", "server", "player", "use", "type", "for", "your", "you", "are", "not", "can", "vote", "help", "info", "website", "discord", "some", "listed", "hidden", "maps"}
            low_toks = [t.lower().strip(".,;:!?()[]") for t in tokens if t]
            if len(low_toks) >= 2 and sum(1 for t in low_toks if t in prose_words) >= 2:
                continue
            for tok in tokens:
                t = tok.strip().lower()
                if _looks_like_mapname(t) and t not in seen:
                    seen.add(t)
                    maps.append(t)
    return maps


_MAPNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-+()']{1,63}$")
_BLACKLIST_WORDS = {
    "maps", "available", "server", "list", "total", "none", "error", "unknown",
    "command", "usage", "lsmaps", "maplist", "vcall", "help", "cmd", "client",
    "players", "spectator", "observer", "playing", "welcome", "hello", "xonotic",
    "rexuiz", "nexuiz", "connected", "disconnected", "downloading", "finished",
    "not", "listed", "listed)", "some", "more", "shown", "hidden", "only", "and",
}


def _looks_like_mapname(tok: str) -> bool:
    if not tok or len(tok) < 2 or len(tok) > 64:
        return False
    if tok in _BLACKLIST_WORDS:
        return False
    if tok.startswith("http") or "/" in tok or ":" in tok:
        return False
    if tok.count("(") != tok.count(")"):
        return False
    if tok.isdigit():
        return False
    return bool(_MAPNAME_RE.match(tok))


def probe_server_dp7(ip: str, port: int, timeout: float = 7.0, player_name: str = "VortexCatalog") -> dict[str, Any]:
    """Connect read-only via DP7, read sv_curl_defaulturl/curl commands, run `cmd lsmaps`, then disconnect."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(0.25)
    addr = (ip, port)

    res: dict[str, Any] = {
        "status": "timeout",
        "note": "",
        "curl_urls": [],
        "pak_urls": [],
        "maps": [],
        "raw_prints_len": 0,
    }

    send_seq = 0
    recv_seq = 0
    recv_buf = bytearray()
    prints: list[str] = []
    stuffs: list[str] = []
    state: dict[str, Any] = {"signon": 0, "disconnected": False}
    reliable_queue: list[bytes] = []
    inflight_pkt: bytes | None = None
    inflight_sent_at = 0.0

    def queue_stringcmd(cmd_text: str):
        payload = bytes([CLC_STRINGCMD]) + cmd_text.encode("utf-8") + b"\x00"
        reliable_queue.append(payload)

    def pump_reliable(now: float):
        nonlocal send_seq, inflight_pkt, inflight_sent_at
        if inflight_pkt is not None:
            if now - inflight_sent_at > 0.8:
                try:
                    sock.sendto(inflight_pkt, addr)
                except OSError:
                    pass
                inflight_sent_at = now
            return
        if reliable_queue:
            payload = reliable_queue.pop(0)
            hdr = struct.pack(">II", NETFLAG_DATA | NETFLAG_EOM | (8 + len(payload)), send_seq)
            inflight_pkt = hdr + payload
            send_seq += 1
            try:
                sock.sendto(inflight_pkt, addr)
            except OSError:
                pass
            inflight_sent_at = now

    try:
        deadline = time.monotonic() + timeout
        # Phase 1: getchallenge -> connect -> accept
        accepted = False
        challenge_sent_at = 0.0
        connect_sent_at = 0.0
        challenge = None

        while time.monotonic() < min(deadline, time.monotonic() + 3.0) and not accepted:
            now = time.monotonic()
            if challenge is None and now - challenge_sent_at > 0.8:
                sock.sendto(OOB + b"getchallenge", addr)
                challenge_sent_at = now
            elif challenge is not None and now - connect_sent_at > 0.8:
                conn_msg = f"connect\\protocol\\darkplaces 3\\protocols\\DP7\\challenge\\{challenge}".encode("ascii")
                sock.sendto(OOB + conn_msg, addr)
                connect_sent_at = now
            try:
                pkt, sender = sock.recvfrom(MAX_PACKET)
            except socket.timeout:
                continue
            except OSError:
                break
            if sender != addr:
                continue
            if pkt.startswith(OOB):
                body = pkt[4:]
                if body.startswith(b"challenge "):
                    tok = body[10:]
                    nul = tok.find(b"\x00")
                    if nul >= 0:
                        tok = tok[:nul]
                    challenge = tok.decode("ascii", "ignore")
                    conn_msg = f"connect\\protocol\\darkplaces 3\\protocols\\DP7\\challenge\\{challenge}".encode("ascii")
                    sock.sendto(OOB + conn_msg, addr)
                    connect_sent_at = time.monotonic()
                elif body == b"accept":
                    accepted = True
                    break
                elif body.startswith(b"reject "):
                    res["status"] = "rejected"
                    res["note"] = body[7:].decode("utf-8", "replace").strip("\x00\r\n ")
                    return res
                elif body.startswith(b"ping"):
                    sock.sendto(OOB + b"ack", addr)

        if not accepted:
            res["status"] = "timeout"
            res["note"] = "no handshake accept"
            return res

        # Phase 2: receive signon, respond to prespawn/spawn/begin, send `cmd lsmaps`
        queue_stringcmd(f'name "{player_name}"')
        lsmaps_sent = False
        lsmaps_sent_at = 0.0
        prespawn_sent = False
        spawn_sent = False
        begin_sent = False
        last_print_at = time.monotonic()

        while time.monotonic() < deadline and not state["disconnected"]:
            now = time.monotonic()
            pump_reliable(now)

            if lsmaps_sent and (now - lsmaps_sent_at > 1.8) and (now - last_print_at > 0.65):
                break
            if lsmaps_sent and (now - lsmaps_sent_at > 3.2):
                break

            try:
                pkt, sender = sock.recvfrom(MAX_PACKET)
            except socket.timeout:
                # If signon got stuck waiting for curl/download, still try sending cmd lsmaps
                if not lsmaps_sent and (now - (deadline - timeout)) > 2.2:
                    queue_stringcmd("cmd lsmaps")
                    queue_stringcmd("lsmaps")
                    lsmaps_sent = True
                    lsmaps_sent_at = now
                continue
            except OSError:
                break
            if sender != addr:
                continue
            if pkt.startswith(OOB):
                if pkt[4:].startswith(b"ping"):
                    sock.sendto(OOB + b"ack", addr)
                continue
            if len(pkt) < 8:
                continue

            word0, seq = struct.unpack(">II", pkt[:8])
            flags = word0 & ~NETFLAG_LENGTH_MASK
            length = word0 & NETFLAG_LENGTH_MASK
            if length != len(pkt):
                continue

            if flags & NETFLAG_ACK:
                if inflight_pkt is not None and seq == send_seq - 1:
                    inflight_pkt = None
                continue

            if flags & NETFLAG_DATA:
                # Always ACK DATA packets
                ack = struct.pack(">II", NETFLAG_ACK | 8, seq)
                try:
                    sock.sendto(ack, addr)
                except OSError:
                    pass
                if seq == recv_seq:
                    recv_seq += 1
                    recv_buf.extend(pkt[8:])
                    if flags & NETFLAG_EOM:
                        prev_prints = len(prints)
                        prev_stuffs = len(stuffs)
                        _extract_prints_and_stuff(bytes(recv_buf), prints, stuffs, state)
                        recv_buf.clear()
                        if len(prints) > prev_prints:
                            last_print_at = time.monotonic()
                        # Check newly arrived stufftexts for signon steps & curl URLs
                        for st in stuffs[prev_stuffs:]:
                            for line in st.replace("\r", "\n").split("\n"):
                                for sub in line.split(";"):
                                    sub_s = sub.strip()
                                    low = sub_s.lower()
                                    if low == "prespawn" and not prespawn_sent:
                                        queue_stringcmd("prespawn")
                                        prespawn_sent = True
                                    elif low.startswith("spawn") and not spawn_sent:
                                        queue_stringcmd(sub_s)
                                        spawn_sent = True
                                    elif low == "begin" and not begin_sent:
                                        queue_stringcmd("begin")
                                        begin_sent = True
                                    elif "cl_begindownloads" in low and not prespawn_sent:
                                        # Tell server we have all downloads so signon advances without fetching
                                        queue_stringcmd("prespawn")
                                        prespawn_sent = True
                        if (begin_sent or state.get("signon", 0) >= 3) and not lsmaps_sent:
                            queue_stringcmd("cmd lsmaps")
                            queue_stringcmd("lsmaps")
                            lsmaps_sent = True
                            lsmaps_sent_at = time.monotonic()

        # Send polite disconnect
        try:
            disc = struct.pack(">II", NETFLAG_UNRELIABLE | 9, 0) + bytes([CLC_DISCONNECT])
            sock.sendto(disc, addr)
        except OSError:
            pass

        # Parse curl URLs and maps
        all_stuff = "\n".join(stuffs)
        curl_urls: set[str] = set()
        pak_urls: set[str] = set()
        for m in URL_RE.finditer(all_stuff):
            u = m.group(0).rstrip(".,);'\"")
            if u.lower().endswith(".pk3"):
                pak_urls.add(u)
                base = u.rsplit("/", 1)[0] + "/"
                curl_urls.add(base)
            else:
                curl_urls.add(u)
        # Also parse `sv_curl_defaulturl` or `curl --pak` bases
        for m in re.finditer(r"curl\s+[^\n;]*(https?://[^\s\"';]+)", all_stuff, re.I):
            u = m.group(1).rstrip(".,);'\"")
            if u.lower().endswith(".pk3"):
                pak_urls.add(u)
                curl_urls.add(u.rsplit("/", 1)[0] + "/")
            else:
                curl_urls.add(u)

        parsed_maps = _parse_lsmaps_text(prints)
        res["status"] = "ok"
        res["curl_urls"] = sorted(curl_urls)
        res["pak_urls"] = sorted(pak_urls)
        res["maps"] = parsed_maps
        res["raw_prints_len"] = sum(len(p) for p in prints)
        if not parsed_maps and stuffs:
            res["note"] = f"connected, {len(stuffs)} stufftext(s), 0 lsmaps"
        return res
    except Exception as e:
        res["status"] = "error"
        res["note"] = str(e)[:160]
        return res
    finally:
        sock.close()


if __name__ == "__main__":
    # Quick self-test against 3 public Xonotic servers
    from .db import load_config
    cfg = load_config()
    masters = [tuple(x) for x in cfg["xonotic_masters"]]
    srvs = query_masters(masters, "Xonotic")
    infos = query_info(srvs[:20])
    print(f"Found {len(srvs)} endpoints, {len(infos)} replied")
    tested = 0
    for (ip, port), info in infos.items():
        clients = int(info.get("clients", 0) or 0)
        maxc = int(info.get("sv_maxclients", 0) or 0)
        if maxc - clients < 2:
            continue
        print(f"Probing {ip}:{port} ({strip_dp_colors(info.get('hostname', ''))[:45]})...")
        r = probe_server_dp7(ip, port, timeout=6.0)
        print(f"  status={r['status']} maps={len(r['maps'])} curl={r['curl_urls']} note={r['note']}")
        if r["maps"]:
            print(f"  sample maps: {r['maps'][:12]}")
        tested += 1
        if tested >= 3:
            break
